# -*- coding: utf-8 -*-
"""果壳碰碰 · 板子主动连接云端的同步器。

为什么需要它：云服务器在公网上，板子在演示现场的路由器后面，云端找不到板子。
但板子可以主动找云端。所以由板子长期保持连接，两条线各干各的、互不拖累：

  线程一「拉取」  不停地向云端拿新记录，拿到就入库、立刻重算规则层。
                   以前是「分析完再拉下一批」，现在不等分析，新记录几秒内就能进板子。
  线程二「回传」  规则层一算完就推一次（stage=rules，实时）；板载模型读完再推一次（stage=full，更完整）。
                   推失败了留在队列里，连上后自动补推，不丢。

云端需要提供的接口（见《云端对接接口约定》）：
  GET  /api/sync/pull?device_id=..&cursor=..&wait=20&limit=500
  POST /api/sync/analysis

启动方式：环境变量设置 GUOKE_CLOUD_URL（云端地址）和 GUOKE_CLOUD_TOKEN（设备令牌）。不设置就不启动。
"""
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PULL_WAIT = 20          # 云端没有新数据时，请它最多等这么多秒（长轮询）
PAGE = 500              # 一页最多拿多少批
IDLE_S = 1              # 云端不支持长轮询、立刻返回空结果时，隔多久再来
BACKFILL_COOLDOWN = 600  # 对账发现少了记录、从头补齐，最短间隔（秒）


class CloudLink:
    def __init__(self, vault, base, token, device_id):
        self.vault = vault
        self.base = base.rstrip("/")
        self.token = token
        self.device_id = device_id
        self.cursor_path = vault.cursor_path
        self.status = {"state": "未连接", "last_ok": 0, "pulls": 0, "pushes": 0, "rule_pushes": 0,
                       "full_pushes": 0, "events": 0, "backfills": 0, "error": None,
                       "cloud_total": None, "board_total": None, "complete": None}
        self._backfill_at = 0
        self._pending = {}        # 娃娃编号 -> 还没推成功的阶段
        self._tries = {}          # 娃娃编号 -> 已经重试了几次
        self.cursor = 0           # 已经从云端拿到哪里

    # ----- 基础 -----

    def _call(self, method, path, body=None, timeout=40):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            # 云端支持两种写法：Bearer 与 X-Board-Token，两个都带上，兼容不同版本
            headers["Authorization"] = "Bearer " + self.token
            headers["X-Board-Token"] = self.token
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None,
            headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        return json.loads(raw.decode("utf-8")) if raw else {}

    def _save_cursor(self, cursor):
        tmp = self.cursor_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"cursor": cursor}, f)
        os.replace(tmp, self.cursor_path)

    def _load_cursor(self):
        try:
            with open(self.cursor_path, encoding="utf-8") as f:
                return json.load(f).get("cursor", 0)
        except Exception:
            return 0            # 第一次连接：从 0 开始，把云端的历史全部拿下来

    def run(self):
        threading.Thread(target=self._pull_loop, daemon=True).start()
        threading.Thread(target=self._push_loop, daemon=True).start()

    # ----- 线程一：拉取 -----

    def _pull_loop(self):
        self.cursor = self._load_cursor()
        while True:
            try:
                q = urllib.parse.urlencode({"device_id": self.device_id, "cursor": self.cursor,
                                            "wait": PULL_WAIT, "limit": PAGE})
                data = self._call("GET", "/api/sync/pull?" + q, timeout=PULL_WAIT + 15).get("data") or {}
                quiet = not data.get("events")

                # 参考数据（人设 + 材料）以云端为准，板子只缓存
                personas = data.get("personas") or []
                materials = data.get("materials") or []
                if personas or materials:
                    self.vault.library.apply_cloud(personas, materials, source="cloud")
                    self.vault.refresh_personas()

                # 云端事件是扁平的，板子按娃娃编号分组入库
                by_doll = {}
                for ev in data.get("events") or []:
                    if not isinstance(ev, dict):
                        continue
                    doll_id = ev.get("dollId") or ev.get("doll_id")
                    if not doll_id:
                        continue
                    if ev.get("type") == "doll":
                        persona = self.vault.library.persona_by_id.get(ev.get("personaId")) or {}
                        self.vault.upsert_meta(doll_id, {
                            "id": doll_id,
                            "name": ev.get("name"),
                            "mbti": persona.get("mbti"),
                            "persona_name": persona.get("name"),
                            "avatar": ev.get("avatarUrl"),
                        })
                        # 娃娃事件也留一份在板子上，保证「云端有的记录板子都有」
                        by_doll.setdefault(doll_id, []).append(ev)
                        continue
                    by_doll.setdefault(doll_id, []).append(ev)

                touched, accepted = [], 0
                for doll_id, evs in by_doll.items():
                    r = self.vault.add_events(doll_id, evs, analyze=False)
                    accepted += r["accepted"]
                    if r["accepted"] and doll_id not in touched:
                        touched.append(doll_id)

                if "cursor" in data and data["cursor"] != self.cursor:
                    self.cursor = data["cursor"]
                    self._save_cursor(self.cursor)
                for doll_id in touched:          # 先全部入库，再每个娃娃只重算一次
                    self.vault.touch(doll_id, llm=True)
                self.status["events"] += accepted
                self.status.update({"state": "已连接云端", "last_ok": int(time.time()), "error": None})
                self.status["pulls"] += 1
                if accepted:
                    sys.stderr.write("从云端收到 %d 条新记录，涉及 %s；规则层已重算\n" % (accepted, "、".join(touched)))
                if self._reconcile(data):
                    continue                     # 对账发现少了，已经把游标拨回 0，立刻重拉
                if quiet and not data.get("more"):
                    time.sleep(IDLE_S)          # 云端没有新数据时不要空转
            except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
                self.status.update({"state": "连不上云端", "error": str(e)[:200]})
                sys.stderr.write("云端同步：%s %s\n" % (self.status["state"], self.status["error"]))
                time.sleep(10)

    def _reconcile(self, data):
        """对账：云端说一共 N 条，板子手上少了，就从头再拿一遍（按 id 去重，不会重复入库）。"""
        total = data.get("total")
        if total is None:
            return False
        board = self.vault.count_cloud()
        self.status.update({"cloud_total": total, "board_total": board,
                           "complete": board >= total})
        done = data.get("cursor") == total
        if done and board < total and time.time() - self._backfill_at > BACKFILL_COOLDOWN:
            self._backfill_at = time.time()
            self.cursor = 0
            self._save_cursor(0)
            self.status["backfills"] += 1
            self.status["complete"] = False
            sys.stderr.write("对账：云端 %d 条，板子 %d 条，少 %d 条 → 从头补齐\n" % (total, board, total - board))
            return True
        return False

    # ----- 线程二：回传 -----

    def _push_loop(self):
        while True:
            item = self.vault.outbox.get()
            if not item:
                time.sleep(1)
                continue
            self._pending[item[0]] = item[1]
            time.sleep(0.4)                       # 同一个娃娃连着更新时，只推最新的一份
            try:
                while True:
                    item = self.vault.outbox.get_nowait()
                    if item:
                        self._pending[item[0]] = item[1]
            except queue.Empty:
                pass
            while self._pending:
                self._flush()
                if self._pending:
                    time.sleep(5)

    def _flush(self):
        for doll_id in list(self._pending):
            stage = self._pending.pop(doll_id)
            a = self.vault.analysis(doll_id)
            if not a or not a.get("analyses"):
                continue
            try:
                self._call("POST", "/api/sync/analysis", {
                    "deviceId": self.device_id,
                    "dollId": doll_id,
                    "version": int(a.get("version") or 0),
                    "stage": stage,
                    "sourceEvents": int(a.get("source_events") or 0),
                    "analysis": a,
                }, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code in (400, 401, 403, 404, 409, 413, 422):      # 云端明确拒绝：重试也没用
                    self.status["error"] = "云端拒绝回传 HTTP %d" % e.code
                    sys.stderr.write("云端拒绝了回传（HTTP %d），这份分析丢弃：%s v%s\n" % (e.code, doll_id, a.get("version")))
                    continue
                self._failed(doll_id, stage, e)
                return
            except (urllib.error.URLError, OSError, ValueError) as e:
                self._failed(doll_id, stage, e)
                return
            self.status["pushes"] += 1
            self.status["rule_pushes" if stage == "rules" else "full_pushes"] += 1
            self.status["error"] = None
            sys.stderr.write("已回传云端（%s）：%s v%s\n" % (
                "规则层，实时" if stage == "rules" else "含板载模型要点", a.get("name") or doll_id, a.get("version")))

    def _failed(self, doll_id, stage, e):
        n = self._tries.get(doll_id, 0) + 1
        self._tries[doll_id] = n
        if n >= 8:                              # 连不上太久：放弃这一份，等下一次更新再推
            self._tries[doll_id] = 0
            sys.stderr.write("回传一直失败，放弃这一份：%s\n" % doll_id)
            return
        self._pending[doll_id] = stage
        self.status["error"] = str(e)[:200]
        sys.stderr.write("回传云端失败（稍后重试 %d/8）：%s\n" % (n, self.status["error"]))


def make_cloud_link(vault):
    base, token = os.environ.get("GUOKE_CLOUD_URL", ""), os.environ.get("GUOKE_CLOUD_TOKEN", "")
    if not base:
        return None
    return CloudLink(vault, base, token, os.environ.get("GUOKE_DEVICE_ID", "rdk-s100-01"))


def start(link):
    if link is not None:
        link.run()
