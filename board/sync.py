# -*- coding: utf-8 -*-
"""果壳碰碰 · 云端全量数据的本地仓库 + 实时分析 + 集成。

云端照常接待访客；板子做四件事：
  1. 全量入库：云端发生的每一条记录（对话、记忆、选材、出图、碰一碰……不限类型）都原样存到板子上，
     断电不丢。板子第一次连上云端时从 0 号游标开始拿，也就是把历史全部拿下来。
  2. 实时分析：每来一批新记录，立刻用规则重算这个人的 12 个维度（见 analysis.py，毫秒级）；
     板载大模型随后再读一遍全部记录补充要点（模型层，几十秒），不拖慢前一步。
  3. 集成到板子：把「人设 + 记忆 + 分析结论 + 从板子材料库里找到的相关材料」合成这个娃娃在板子上的档案，
     板子自己也能带着这份认识和人聊（见 recall.py）。
  4. 回传：规则层一算完就把整套分析推给云端；模型层读完再推一次更完整的。

存放在  data/cloud/<云端娃娃编号>/：
  meta.json          娃娃档案（来自云端：名字、MBTI、NFC 别名）
  events.jsonl       全部原始记录，只追加，按 id 去重（板子上自己聊的也记在这里，data.source=board）
  analysis.json      板子分析出的整套结果
  board_profile.json 集成到板子上的娃娃档案
  cursor.json        已经从云端拿到哪里（断电后接着拿）
"""
import hashlib
import json
import os
import queue
import re
import sys
import threading
import time

from analysis import analyze
from brain import build_memory_prompt, parse_notes, set_personas
from recall import Library, build_board_profile, find_memories

DEBOUNCE_S = 6          # 模型层：最后一条记录到达后，等几秒再读（把连续的一批合并掉）
TEXT_LIMIT = 4000       # 单条文字上限
DATA_LIMIT = 8000       # 单条附加字段上限（超过只留字段名，不让大对象拖慢板子）
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KEEP = ("role", "kind", "value", "text", "op", "session")


def _now():
    return int(time.time())


def _one(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _ets(e):
    try:
        return int(float(e.get("ts") or 0))
    except Exception:
        return 0


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def safe_dir_name(doll_id):
    doll_id = str(doll_id or "").strip()
    return doll_id if SAFE_ID.match(doll_id) else "x_" + hashlib.sha1(doll_id.encode("utf-8")).hexdigest()[:20]


def _norm_event(e):
    """把云端的一条记录整理成板子存的格式。什么类型都收，认不出的字段原样放进 data。"""
    if not isinstance(e, dict) or not e.get("type"):
        return None
    typ = str(e["type"]).strip().lower()
    if typ in ("message", "turn"):
        typ = "chat"
    raw_id = str(e.get("id") or "").strip()
    try:
        eid = raw_id or hashlib.sha1(
            json.dumps(e, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]
    except Exception:
        eid = hashlib.sha1(repr(e).encode("utf-8")).hexdigest()[:16]
    ts = _ets(e)
    item = {"id": eid[:80], "ts": ts or _now(), "type": typ}
    for k in KEEP:
        v = e.get(k)
        if v is None and k == "text":
            v = e.get("content")
        if v is not None:
            item[k] = _one(v, TEXT_LIMIT)
    extra = {k: v for k, v in e.items()
             if k not in ("id", "ts", "type", "content") + KEEP and v is not None}
    if extra:
        try:
            if len(json.dumps(extra, ensure_ascii=False, default=str)) > DATA_LIMIT:
                extra = {"_truncated": True, "keys": [str(k)[:30] for k in list(extra)[:20]]}
        except Exception:
            extra = {"_truncated": True}
        item["data"] = extra
    return item


def build_insight_prompt(rules, events):
    """模型层的提问。措辞沿用板端模型实测可靠的那一种（「整理记忆」式，见 brain.build_memory_prompt），
    输入是主人说过的话和已有的记忆，不让它自由发挥写画像。"""
    pairs, pending = [], None
    for e in events:
        if e.get("type") == "chat" and e.get("role") == "user" and e.get("text"):
            pending = _one(e["text"], 80)
        elif e.get("type") == "chat" and e.get("role") == "assistant" and pending:
            pairs.append((pending, _one(e.get("text"), 80) or "（还没回答）"))
            pending = None
    if pending:
        pairs.append((pending, ""))
    notes = (["主人叫" + rules["nickname"]] if rules.get("nickname") else []) + [f[:40] for f in rules.get("facts", [])[:6]]
    return build_memory_prompt(notes, pairs[-14:])


def grounded(items, events):
    """只保留每个分句都能在原文里找到依据的要点。模型编出来的东西过不了这一关。"""
    source = " ".join(str(e.get("text", "")) + " " + str(e.get("value", "")) for e in events)
    out = []
    for item in items:
        keep = []
        for clause in re.split(r"[，,；;、\s（）()]+", item.replace("\ufffd", "")):
            clause = clause.strip("。「」“”\"'：:.-")
            if not clause or clause.startswith("已知"):
                continue
            grams = [clause[i:i + 2] for i in range(len(clause) - 1)]
            if not grams:
                ok = clause in source
            else:
                ok = sum(1 for g in grams if g in source) / len(grams) >= 0.6
            if ok:
                keep.append(clause)
        text = "，".join(keep)
        if text and len(text) >= 4 and text not in out:
            out.append(text)
    return out


class CloudVault:
    def __init__(self, root, llm=None, library=None):
        self.root = os.path.abspath(root)
        self.dolls_dir = os.path.join(self.root, "cloud")
        self.aliases_path = os.path.join(self.dolls_dir, "aliases.json")
        self.cursor_path = os.path.join(self.dolls_dir, "cursor.json")
        self.llm = llm
        # 人设和材料来自云端，本地只留缓存（data/reference.json）
        if library is None:
            library = Library(cache_path=os.path.join(self.root, "reference.json"))
        self.library = library
        os.makedirs(self.dolls_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.state = {}            # 云端编号 -> {"last_event", "stale"(规则层待算), "llm_stale"(模型层待读)}
        self._ids = {}             # 云端编号 -> 已入库的 id 集合（启动时读一次文件，之后只在内存里加）
        self._local = {}           # 云端编号 -> 板子上自己聊的记录 id 集合
        self.jobs = queue.Queue()          # 等模型层读的娃娃
        self.outbox = queue.Queue()        # 等回传云端的 (娃娃编号, 阶段)
        threading.Thread(target=self._worker, daemon=True).start()
        self._resume()

    def refresh_personas(self):
        """云端人设下来之后，刷新板端「说话方式」表。"""
        return set_personas(self.library.personas)

    def _dir(self, doll_id):
        return os.path.join(self.dolls_dir, safe_dir_name(doll_id))

    def _events_path(self, doll_id):
        return os.path.join(self._dir(doll_id), "events.jsonl")

    def _analysis_path(self, doll_id):
        return os.path.join(self._dir(doll_id), "analysis.json")

    def _board_path(self, doll_id):
        return os.path.join(self._dir(doll_id), "board_profile.json")

    def _meta_path(self, doll_id):
        return os.path.join(self._dir(doll_id), "meta.json")

    # ----- 档案 -----

    def get_meta(self, doll_id):
        return _read_json(self._meta_path(doll_id), None)

    def list_dolls(self):
        out = []
        for name in sorted(os.listdir(self.dolls_dir)):
            meta = _read_json(os.path.join(self.dolls_dir, name, "meta.json"), None)
            if meta:
                a = _read_json(os.path.join(self.dolls_dir, name, "analysis.json"), {})
                st = self.state.get(meta["id"], {})
                meta["analysis_version"] = a.get("version", 0)
                meta["schema"] = a.get("schema", 1)
                meta["stale"] = bool(a.get("stale", True) or st.get("stale", False))
                meta["llm_stale"] = bool(st.get("llm_stale", False))
                out.append(meta)
        return out

    def upsert_meta(self, doll_id, body):
        doll_id = str(body.get("id") or doll_id).strip()
        if not doll_id:
            raise ValueError("缺少娃娃编号")
        touch = False
        with self.lock:
            old = self.get_meta(doll_id)
            meta = dict(old or {"id": doll_id})
            meta["id"] = doll_id
            for k in ("name", "mbti", "alias", "persona_name", "maker", "avatar"):
                if body.get(k):
                    meta[k] = _one(body[k], 300)
            mbti = str(meta.get("mbti", "")).upper()
            if len(mbti) == 4:
                meta["mbti"] = mbti
            meta["updated_at"] = _now()
            os.makedirs(self._dir(doll_id), exist_ok=True)
            _write_json(self._meta_path(doll_id), meta)
            if meta.get("alias"):
                aliases = _read_json(self.aliases_path, {})
                if aliases.get(meta["alias"]) != doll_id:
                    aliases[meta["alias"]] = doll_id
                    _write_json(self.aliases_path, aliases)
            changed = old is not None and any(
                meta.get(k) != old.get(k) for k in ("name", "mbti", "alias", "persona_name"))
            if changed and self.count(doll_id):       # 档案真的变了才重新分析，否则每轮拉取都会白跑
                touch = True
        if touch:
            self.touch(doll_id, llm=False)
        return meta

    def resolve_alias(self, alias):
        doll_id = _read_json(self.aliases_path, {}).get(str(alias))
        return self.get_meta(doll_id) if doll_id else None

    # ----- 记录 -----

    def _load_events(self, doll_id):
        path = self._events_path(doll_id)
        out = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        continue
        return out

    def _known_ids(self, doll_id):
        ids = self._ids.get(doll_id)
        if ids is None:
            ids, local = set(), set()
            for e in self._load_events(doll_id):
                ids.add(e.get("id"))
                if (e.get("data") or {}).get("source") == "board":
                    local.add(e.get("id"))
            self._ids[doll_id], self._local[doll_id] = ids, local
        return ids

    def count(self, doll_id):
        return len(self._known_ids(doll_id))

    def count_cloud(self):
        """云端给来的记录总数（不含板子上自己聊的）。用来和云端的 total 对账。"""
        total = 0
        for m in self.list_dolls():
            total += len(self._known_ids(m["id"])) - len(self._local.get(m["id"], ()))
        return total

    def add_events(self, doll_id, events, analyze=True):
        """追加一批记录，按 id 去重。不限类型、不限条数，全部原样入库。"""
        doll_id = str(doll_id).strip()
        if not doll_id:
            raise ValueError("缺少娃娃编号")
        if not isinstance(events, list):
            raise ValueError("events 必须是数组")
        fresh, total = [], 0
        with self.lock:
            os.makedirs(self._dir(doll_id), exist_ok=True)
            if self.get_meta(doll_id) is None:
                self.upsert_meta(doll_id, {})
            known = self._known_ids(doll_id)
            for e in events:
                item = _norm_event(e)
                if item is None:
                    continue
                total += 1
                if item["id"] in known:
                    continue
                known.add(item["id"])
                fresh.append(item)
            if fresh:
                with open(self._events_path(doll_id), "a", encoding="utf-8") as f:
                    for item in fresh:
                        f.write(json.dumps(item, ensure_ascii=False) + "\n")
                        if (item.get("data") or {}).get("source") == "board":
                            self._local.setdefault(doll_id, set()).add(item["id"])
            st = self.state.setdefault(doll_id, {"last_event": 0, "stale": False, "llm_stale": False})
            if fresh and analyze:
                st.update({"last_event": time.time(), "stale": True, "llm_stale": True})
                self._run_rules(doll_id)        # 新记录一到，规则层立刻重算
                self.jobs.put(doll_id)          # 模型层排在后面读
            return {"accepted": len(fresh), "duplicated": total - len(fresh),
                    "events": len(known), "stale": st["stale"]}

    def add_local(self, doll_id, role, text, session=""):
        """板子上有人和这个云端娃娃说了句话，也记进同一份记录里。"""
        body = hashlib.sha1(("%s|%s|%s" % (doll_id, role, text)).encode("utf-8")).hexdigest()[:10]
        return self.add_events(doll_id, [{"id": "b-%d-%s" % (int(time.time() * 1000), body), "ts": _now(),
                                          "type": "chat", "role": role, "text": text, "session": session,
                                          "source": "board"}], analyze=True)

    def add_local_memory(self, doll_id, note):
        body = hashlib.sha1(str(note).encode("utf-8")).hexdigest()[:10]
        return self.add_events(doll_id, [{"id": "bm-%d-%s" % (_now(), body), "ts": _now(), "type": "memory",
                                          "kind": "fact", "value": note, "op": "add", "source": "board"}])

    # ----- 分析：规则层（立刻） -----

    def analysis(self, doll_id):
        return _read_json(self._analysis_path(doll_id), None)

    def board_profile(self, doll_id):
        return _read_json(self._board_path(doll_id), None)

    def touch(self, doll_id, llm=True):
        """有新东西进来了：立刻重算规则层；llm=True 时让模型层排在后面读一遍。"""
        with self.lock:
            st = self.state.setdefault(doll_id, {"last_event": 0, "stale": False, "llm_stale": False})
            st.update({"last_event": time.time(), "stale": True})
            if llm:
                st["llm_stale"] = True
            self._run_rules(doll_id)
        if llm:
            self.jobs.put(doll_id)

    def _run_rules(self, doll_id):
        with self.lock:
            meta = self.get_meta(doll_id) or {"id": doll_id}
            events = self._load_events(doll_id)
            old = self.analysis(doll_id) or {}
            st = self.state.setdefault(doll_id, {"last_event": 0, "stale": False, "llm_stale": False})
            a = analyze(events, meta, self.library)
            a.update({"doll_id": doll_id, "name": meta.get("name", ""), "mbti": meta.get("mbti", ""),
                      "alias": meta.get("alias", ""), "version": int(old.get("version", 0)) + 1,
                      "analyzed_at": _now(), "source_events": len(events),
                      "model": self.llm.kind if self.llm else "none", "stale": False,
                      "llm_stale": bool(st.get("llm_stale"))})
            if old.get("schema") == 2:                 # 模型层上一次读出的结果先留着，等它重读
                for k in ("llm_insights", "llm_note", "llm_version", "llm_source_events", "llm_analyzed_at",
                          "model_error"):
                    if k in old:
                        a[k] = old[k]
                a["analyses"]["llm_insights"] = old["analyses"].get("llm_insights", a["analyses"]["llm_insights"])
            a["stage"] = "full" if (a.get("llm_version") and not a["llm_stale"]) else "rules"
            _write_json(self._analysis_path(doll_id), a)
            self._integrate(doll_id, a, meta)
            st["stale"] = False
        self.outbox.put((doll_id, "rules"))

    def _integrate(self, doll_id, a, meta=None):
        meta = meta or self.get_meta(doll_id) or {"id": doll_id}
        try:
            _write_json(self._board_path(doll_id), build_board_profile(meta, a, self.library))
        except Exception as e:  # noqa
            sys.stderr.write("集成到板子失败 %s: %r\n" % (doll_id, e))

    def _resume(self):
        """开机：已有的记录如果没分析过、或模型层落后于记录数，排队补上。"""
        for meta in self.list_dolls():
            a = self.analysis(meta["id"])
            n = self.count(meta["id"])
            if a is None or a.get("schema") != 2:
                self.touch(meta["id"], llm=self.llm is not None)
            elif self.llm is not None and int(a.get("llm_source_events") or 0) < n:
                self.state[meta["id"]] = {"last_event": time.time(), "stale": False, "llm_stale": True}
                self.jobs.put(meta["id"])

    # ----- 分析：模型层（排在本机大模型空闲时，几十秒） -----

    def wait_fresh(self, doll_id, timeout=150):
        """等这个娃娃的规则层分析完（给回传云端用）。"""
        end = time.time() + timeout
        while time.time() < end:
            if not self.state.get(str(doll_id), {}).get("stale"):
                break
            time.sleep(0.5)
        return self.analysis(doll_id)

    def _worker(self):
        while True:
            doll_id = self.jobs.get()
            try:
                st = self.state.setdefault(doll_id, {"last_event": 0, "stale": False, "llm_stale": False})
                if self.llm is None:
                    st["llm_stale"] = False
                    continue
                seen = st["last_event"]
                time.sleep(DEBOUNCE_S)
                if st["last_event"] != seen:
                    self.jobs.put(doll_id)      # 睡着时又来了一批，重新排队合并
                    continue
                if not st.get("llm_stale"):
                    continue
                self._run_llm(doll_id)
            except Exception as e:  # noqa
                sys.stderr.write("模型层分析失败 %s: %r\n" % (doll_id, e))
                self.state.setdefault(doll_id, {"last_event": 0})["llm_stale"] = False

    def _run_llm(self, doll_id):
        events = self._load_events(doll_id)
        rules = (self.analysis(doll_id) or {}).get("rules") or {}
        try:
            fresh = grounded(parse_notes(self.llm.raw(build_insight_prompt(rules, events), timeout=200)), events)
            error = None if fresh else "模型没有给出有原文依据的要点"
        except Exception as e:  # noqa
            fresh, error = [], str(e)[:200]
        with self.lock:
            a = self.analysis(doll_id) or {}      # 模型读的这几分钟里可能又来了新记录，读最新的那份再写
            if not a.get("analyses"):
                return
            st = self.state.setdefault(doll_id, {"last_event": 0, "stale": False, "llm_stale": False})
            a["analyses"]["llm_insights"] = {
                "summary": ("板载模型读完全部记录后记下 %d 条有原文依据的要点" % len(fresh)) if fresh
                else "板载模型这次没有给出有原文依据的要点",
                "confidence": 0.4, "evidence": fresh[:6], "prompt_lines": fresh[:4],
                "note": "由板上小模型生成，只保留了原文里找得到依据的，使用前请核对"}
            about = list(a.get("about_lines") or [])
            for n in fresh:
                if not any(n in x or x in n for x in about):
                    about.append("主人说过：" + n)
            a.update({"llm_insights": fresh, "llm_note": a["analyses"]["llm_insights"]["note"],
                      "llm_version": int(a.get("llm_version", 0)) + 1, "llm_source_events": len(events),
                      "llm_analyzed_at": _now(), "model_error": error,
                      "about_lines": about[:14], "about_user": "\n".join(about[:14]),
                      "llm_stale": False, "stage": "full"})
            st["llm_stale"] = False
            _write_json(self._analysis_path(doll_id), a)
            self._integrate(doll_id, a)
        self.outbox.put((doll_id, "full"))

    # ----- 找合适的信息 -----

    def recall(self, doll_id, query=""):
        events = self._load_events(doll_id)
        materials = ((self.analysis(doll_id) or {}).get("recall") or {}).get("materials") or []
        return {"memories": find_memories(events, query) if query else [], "materials": materials}

    def last_pairs(self, doll_id, limit=4):
        """最近的几轮对话 [(主人说, 娃娃答)]，给板子自己聊天时当上下文。"""
        pairs, pending = [], None
        for e in events_turns(self, doll_id):
            if e.get("role") == "user":
                pending = e["text"][:80]
            elif pending is not None:
                pairs.append((pending, e["text"][:80]))
                pending = None
        return pairs[-limit:]

    def add_local_pair(self, doll_id, message, reply, session=""):
        """板子上的一轮对话（主人一句、娃娃一句）记进同一份记录，并立刻重算。"""
        base = int(time.time() * 1000)

        def ev(pid, role, text):
            return {"id": "b-%d-%s" % (base, pid), "ts": _now(), "type": "chat", "role": role,
                    "text": text, "session": session, "source": "board"}

        return self.add_events(doll_id, [ev("u", "user", message), ev("a", "assistant", reply)], analyze=True)

    def recent_events(self, doll_id, limit=50):
        return self._load_events(doll_id)[-limit:]

    def recent_turns(self, doll_id, limit=40):
        return [{"t": _ets(e), "role": e["role"], "text": e["text"]}
                for e in events_turns(self, doll_id)][-limit:]


def events_turns(vault, doll_id):
    return [e for e in vault._load_events(doll_id) if e.get("type") == "chat" and e.get("text")]
