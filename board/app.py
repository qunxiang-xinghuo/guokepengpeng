# -*- coding: utf-8 -*-
"""果壳碰碰 · 板端服务（只依赖 Python 标准库）。

启动：  python3 app.py            （默认监听 0.0.0.0:8080）
环境：  GUOKE_PORT=8080   GUOKE_DATA=/data/guoke/data   GUOKE_LLM=bpu|openai|fake

网页（给观众手机用）：
  GET /                 新建娃娃：起名字、挑 16 种 MBTI 之一
  GET /d/<编号>         和某个娃娃聊天，看它的长期记忆。NFC 标签里写的就是这个网址

接口（给做网页的同事用，允许跨域）：
  GET    /api/health
  GET    /api/mbti
  GET    /api/dolls
  POST   /api/dolls                      {"mbti":"INFP","name":"小橡","maker":"小迪"}
  GET    /api/dolls/<编号>
  PATCH  /api/dolls/<编号>               {"name":..,"mbti":..,"maker":..}   改任意几项
  POST   /api/dolls/<编号>/chat          {"message":"你好","session":"访客标识"}
  GET    /api/dolls/<编号>/memory
  POST   /api/dolls/<编号>/memory        {"note":"主人喜欢枫叶"}
  DELETE /api/dolls/<编号>/memory        {"note":"..."}
  POST   /api/dolls/<编号>/digest        立刻把最近的对话整理成记忆

云端全量同步（板子当「云端记忆的本地仓库 + 实时分析器」，详见《果壳碰碰-云端对接接口约定》）：
  POST   /api/sync/dolls                 登记云端娃娃 {"id","name","mbti","alias"}
  POST   /api/sync/dolls/<编号>/events    推一批记录（不限类型，字段见约定文档）
  GET    /api/sync/dolls/<编号>/events    板子上实际存下的原始记录（核对用）
  GET    /api/sync/dolls/<编号>/analysis  板子分析出的整套结果（12 个维度）
  POST   /api/sync/dolls/<编号>/analyze   让板子立刻重新分析
  GET    /api/sync/dolls/<编号>/recall?q= 找合适的信息：相关的旧对话 + 相关的材料
  GET    /api/sync/status                同步总览：连接、对账、每个娃娃的分析进度
  GET    /api/nfc/resolve/<别名>          NFC 别名 → 娃娃编号（板子上是否已集成）
  GET    /api/cloud/<编号>               这个云端娃娃在板子上的档案（人设+记忆+结论）
  POST   /api/cloud/<编号>/chat           在板子上和它聊（离线也能聊，它记得云端的历史）
"""
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from brain import MBTI_TYPES, PERSONAS, persona_of, make_llm, build_prompt, build_memory_prompt, parse_notes, merge_notes, tidy_answer
from store import Store
from cloud_link import make_cloud_link, start as start_cloud_link
from sync import CloudVault
import personality_colors
import tuning
import tuning_page

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("GUOKE_PORT", "8080"))
DATA_DIR = os.environ.get("GUOKE_DATA", os.path.join(HERE, "data"))
DIGEST_EVERY = 4          # 主人每说 4 句，整理一次长期记忆

STARTED = time.time()
store = Store(DATA_DIR)
llm = make_llm()
digest_locks = {}
vault = CloudVault(DATA_DIR, llm)       # 云端记忆的本地仓库 + 画像分析
vault.refresh_personas()                # 人设来自云端，缓存里有就先装载
cloud_link = make_cloud_link(vault)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


# ---------- 业务 ----------

def _doll_or_404(doll_id):
    doll = store.get_doll(doll_id)
    if doll is None:
        raise ApiError(404, "没有这个娃娃：%s" % doll_id)
    return doll


def _quick_facts(text):
    """主人直接说出口的事实，不等模型，立刻记下来。"""
    facts = []
    rules = [
        (r"我(?:叫|的名字叫|的名字是|名字叫)\s*([\u4e00-\u9fffA-Za-z·]{1,8})", "主人叫{}"),
        (r"我(?:最|特别|超)?喜欢([^，。！？,.!?～~]{1,14})", "主人喜欢{}"),
        (r"我(?:最|特别)?(?:不喜欢|讨厌|怕)([^，。！？,.!?～~]{1,12})", "主人不喜欢{}"),
        (r"我对([^，。！？,.!?～~]{1,10})(?:过敏)", "主人对{}过敏"),
    ]
    for pattern, tpl in rules:
        m = re.search(pattern, text)
        if m:
            value = m.group(1).strip()
            if value and value not in ("的", "你", "你呀"):
                facts.append(tpl.format(value))
    return facts[:2]


def _digest(doll_id):
    """把最近的对话交给模型，提炼成长期记忆要点。"""
    with digest_locks.setdefault(doll_id, threading.Lock()):
        mem = store.memory(doll_id)
        dialog = store.pairs(doll_id, limit=DIGEST_EVERY + 2)
        if not dialog:
            return mem
        try:
            raw = llm.raw(build_memory_prompt(mem["notes"], dialog), timeout=150)
        except Exception:
            return mem
        fresh = [n for n in parse_notes(raw) if n]
        if fresh:
            return store.save_memory(doll_id, merge_notes(mem["notes"], fresh),
                                     store.count_user_turns(doll_id))
        return mem


def _view(doll):
    mem = store.memory(doll["id"])
    persona = persona_of(doll.get("mbti"))
    return {
        "id": doll["id"], "name": doll["name"], "mbti": doll["mbti"],
        "persona_title": persona.get("title", ""), "color": persona.get("color", "#AE3EC9"),
        "maker": doll.get("maker", ""), "created_at": doll.get("created_at", 0),
        "url": "/d/%s" % doll["id"], "user_turns": store.count_user_turns(doll["id"]),
        "notes": mem["notes"], "memory_updated_at": mem.get("updated_at", 0),
    }


def api_health():
    out = {"ok": True, "uptime_s": int(time.time() - STARTED),
           "llm": {"kind": llm.kind, "ready": llm.ready, "error": llm.error},
           "dolls": len(store.list_dolls()), "data_dir": DATA_DIR,
           "cloud_dolls": len(vault.list_dolls()), "cloud_events": vault.count_cloud(),
           "analysis_schema": 2,
           "library": {"materials": len(vault.library.accessories), "personas": len(vault.library.personas),
                       "source": vault.library.source, "updated_at": vault.library.updated_at},
           "queue": {"llm_waiting": vault.jobs.qsize(), "push_waiting": vault.outbox.qsize()}}
    if cloud_link is not None:
        out["cloud_link"] = cloud_link.status
    return out


# ---------- 云端记忆仓库 + 画像 ----------

def _sync_doll(doll_id):
    meta = vault.get_meta(doll_id)
    if meta is None:
        raise ApiError(404, "云端没有推送过这个娃娃：%s" % doll_id)
    return meta


def api_sync_list():
    return {"dolls": vault.list_dolls()}


def api_sync_upsert(doll_id, body):
    try:
        return vault.upsert_meta(doll_id, body)
    except ValueError as e:
        raise ApiError(400, str(e))


def api_sync_events(doll_id, body):
    try:
        return vault.add_events(doll_id, body.get("events"))
    except ValueError as e:
        raise ApiError(400, str(e))


def api_sync_analysis(doll_id, wait):
    _sync_doll(doll_id)
    if wait:
        a = vault.wait_fresh(doll_id, timeout=min(max(wait, 1), 240))
    else:
        a = vault.analysis(doll_id)
    return a or {"doll_id": doll_id, "stale": True, "version": 0}


def api_sync_analyze(doll_id):
    _sync_doll(doll_id)
    vault.touch(doll_id, llm=True)
    return {"queued": True, "doll_id": doll_id}


def api_sync_raw(doll_id, limit):
    """板子上实际存下来的原始记录——用来核对「云端的每一条是不是都到板子了」。"""
    _sync_doll(doll_id)
    limit = min(max(int(limit), 1), 500)
    return {"doll_id": doll_id, "count": vault.count(doll_id), "events": vault.recent_events(doll_id, limit)}


def api_sync_recall(doll_id, query):
    """板子从自己的库里找合适的信息：和这句话相关的旧对话、和这位主人相关的材料。"""
    _sync_doll(doll_id)
    return dict(vault.recall(doll_id, query), doll_id=doll_id)


def api_sync_status():
    """云端同步总览：连接情况、对账结果、每个娃娃的分析进度。"""
    out = {"link": cloud_link.status if cloud_link else None,
           "board_events": vault.count_cloud(), "dolls": []}
    for m in vault.list_dolls():
        a = vault.analysis(m["id"]) or {}
        out["dolls"].append({
            "id": m["id"], "name": m.get("name", ""), "events": vault.count(m["id"]),
            "analyzed_events": a.get("source_events", 0), "version": a.get("version", 0),
            "llm_version": a.get("llm_version", 0), "stage": a.get("stage"),
            "stale": bool(m.get("stale")), "llm_stale": bool(m.get("llm_stale")),
            "integrated": vault.board_profile(m["id"]) is not None})
    return out


# ---------- 云端按约定调板端的接口（/v1/*） ----------

def api_v1_capabilities():
    """板端能力清单：云端据此判断哪些事能在现场这块板子上做。"""
    return {
        "device_id": os.environ.get("GUOKE_DEVICE_ID", "rdk-s100-01"),
        "board": "RDK S100",
        "image_generation": False,
        "image_generation_note": "S100 没有扩散模型，生图在云端完成",
        "chat_model": llm.kind,
        "chat_ready": bool(llm.ready),
        "analysis": True,
        "analysis_dimensions": 12,
        "wire_color_recognition": True,
        "wire_color_types": len(personality_colors.PERSONALITY_COLORS),
        "library": vault.library.stats(),
        "cloud_link": cloud_link.status if cloud_link else None,
    }


def api_v1_wire_color(body):
    """识别线材属于哪种人格。

    body: {"rgb": [r,g,b]} 或 {"pixels": [[r,g,b], ...]}（取中位色，更稳）
    """
    body = body or {}
    rgb = body.get("rgb")
    pixels = body.get("pixels")
    if isinstance(pixels, list) and pixels:
        res = personality_colors.match_median([tuple(p[:3]) for p in pixels if isinstance(p, (list, tuple))])
    elif isinstance(rgb, (list, tuple)) and len(rgb) >= 3:
        res = personality_colors.match_rgb(int(rgb[0]), int(rgb[1]), int(rgb[2]))
    else:
        raise ApiError(400, "需要 rgb 或 pixels")
    if res.get("type"):
        # 识别结果留在板子上，跟着分析一起回传云端
        try:
            vault.add_events("wire-colors", [{
                "id": "wire-%d" % int(time.time() * 1000),
                "ts": int(time.time()),
                "type": "wire_color",
                "text": "%s（%s）" % (res["name"], res["type"]),
                "confidence": res["confidence"],
                "mbti": res["type"],
            }], analyze=False)
        except Exception:
            pass
    return res


def api_v1_analyze(body):
    """云端按需要一份分析包：立刻用规则层重算并返回（模型层仍在后台补）。"""
    doll_id = str((body or {}).get("dollId") or (body or {}).get("doll_id") or "").strip()
    if not doll_id:
        raise ApiError(400, "缺少 dollId")
    if vault.get_meta(doll_id) is None:
        raise ApiError(404, "板子上还没有这个云端娃娃：%s" % doll_id)
    vault.touch(doll_id, llm=True)
    a = vault.analysis(doll_id) or {}
    if not a.get("analyses"):
        raise ApiError(404, "这只娃娃还没有分析结果")
    return {
        "dollId": doll_id,
        "version": a.get("version", 0),
        "stage": a.get("stage", "rules"),
        "analyses": a.get("analyses", {}),
        "dimensions": a.get("dimensions", []),
        "about_user": a.get("about_user", ""),
        "about_lines": a.get("about_lines", []),
        "next_moves": a.get("next_moves", []),
        "recall": a.get("recall", {}),
        "source_events": a.get("source_events", 0),
        "analyzed_at": a.get("analyzed_at", 0),
    }


# ---------- 云端娃娃「集成」到板子上之后，板子自己也能和它聊 ----------

def _cloud_doll(doll_id):
    prof = vault.board_profile(doll_id)
    if prof is None and vault.get_meta(doll_id) is not None:
        vault.touch(doll_id, llm=False)        # 刚登记、还没集成：现在就集成
        prof = vault.board_profile(doll_id)
    if prof is None:
        raise ApiError(404, "板子上还没有这个云端娃娃：%s" % doll_id)
    return prof


def _cloud_view(prof):
    persona = persona_of(str(prof.get("mbti") or "").upper())
    a = vault.analysis(prof["doll_id"]) or {}
    tune = tuning.load(vault, prof["doll_id"])
    return {
        "id": prof["doll_id"], "name": prof.get("name") or "小果壳",
        "mbti": prof.get("mbti") or "INFP", "persona_title": persona.get("title", ""),
        "color": persona.get("color", "#AE3EC9"), "maker": "", "source": "cloud",
        "created_at": (a.get("stats") or {}).get("first_ts") or 0,
        "url": "/c/" + prof["doll_id"], "user_turns": (a.get("stats") or {}).get("user_messages", 0),
        "notes": prof.get("notes", []), "memory_updated_at": prof.get("updated_at", 0),
        "about_user": a.get("about_user", ""), "next_moves": a.get("next_moves", []),
        "speaking_rules": tuning.prompt_lines(tune),
        "tuning_version": tune.get("version", 0),
        "tuning_summary": tuning.summary(tune),
    }


def api_cloud_get(doll_id):
    return _cloud_view(_cloud_doll(doll_id))


def api_cloud_chat(doll_id, body):
    prof = _cloud_doll(doll_id)
    message = str(body.get("message", "")).strip()
    if not message:
        raise ApiError(400, "message 不能为空")
    message = message[:500]
    session = str(body.get("session", ""))[:64]
    persona = persona_of(str(prof.get("mbti") or "").upper())
    name = prof.get("name") or "小果壳"
    notes = list(prof.get("notes") or [])
    for h in vault.recall(doll_id, message)["memories"][:2]:       # 找出主人以前说过的相关的话
        notes.append("主人以前说过「%s」" % h["text"][:30])
    # 调音层：这位主人的说话方式（性格骨架不动，表达方式随记忆变）
    speaking = tuning.prompt_lines(tuning.load(vault, doll_id))
    began = time.time()
    failed = False
    try:
        reply = tidy_answer(llm.raw(
            build_prompt(persona, name, notes, vault.last_pairs(doll_id, limit=4), message,
                         speaking=speaking), timeout=150))
    except Exception as e:  # noqa
        reply, failed = "（娃娃眨了眨眼，一时没接上话）你能再说一遍吗？", True
        llm.error = str(e)
    if not reply:
        reply = "（娃娃想了半天，还是没想好怎么说）换个说法试试？"
    vault.add_local_pair(doll_id, message, reply, session)          # 也记进板子的全量记录里
    # add_local_pair 会同步重算 12 维分析，所以这里拿到的就是包含本轮的新画像
    try:
        _tune, learned = tuning.update_from_analysis(vault, doll_id, vault.analysis(doll_id))
        for c in learned:
            sys.stderr.write("调音：%s %s → %s（%s）\n" % (c["label"], c.get("from"), c.get("to"), c["why"]))
    except Exception as e:  # noqa
        learned = []
        sys.stderr.write("调音层失败（不影响聊天）：%r\n" % e)
    view = _cloud_view(_cloud_doll(doll_id))     # 重读一遍：返回的是聊完之后的画像，不是聊天前的快照
    view.update({"reply": reply, "model_failed": failed, "elapsed_s": round(time.time() - began, 1),
                 "learned": learned})
    return view


def api_cloud_tuning(doll_id, recompute=False):
    """看这个娃娃的说话方式被调成了什么样。

    POST 会用已有记录重算一次：演示时不用现聊十几轮，也能让评委看到参数在动。
    """
    prof = _cloud_doll(doll_id)
    learned = []
    if recompute:
        _tune, learned = tuning.update_from_analysis(vault, doll_id, vault.analysis(doll_id))
    view = tuning.public_view(tuning.load(vault, doll_id))
    view.update({"id": doll_id, "name": prof.get("name") or "小果壳",
                 "mbti": prof.get("mbti") or "", "learned_now": learned})
    return view


def api_persona_state(doll_id=""):
    """全部娃娃的调音状态总览；给 doll_id 就只看一个。"""
    if doll_id:
        return api_cloud_tuning(doll_id)
    out = []
    for meta in vault.list_dolls():
        did = meta.get("id")
        if not did:
            continue
        st = tuning.load(vault, did)
        out.append({"id": did, "name": meta.get("name") or "", "mbti": meta.get("mbti") or "",
                    "version": st.get("version", 0), "knobs": st.get("knobs", {}),
                    "summary": tuning.summary(st), "speaking_rules": tuning.prompt_lines(st)})
    return {"dolls": out, "knob_labels": tuning.LABEL,
            "note": "MBTI 性格骨架不变，这些旋钮只调说话方式；每次改动都带依据，可回滚"}


def api_cloud_memory_get(doll_id):
    prof = _cloud_doll(doll_id)
    return {"id": doll_id, "notes": prof.get("notes", []), "updated_at": prof.get("updated_at", 0),
            "turns": vault.recent_turns(doll_id, limit=40)}


def api_cloud_memory_add(doll_id, body):
    _cloud_doll(doll_id)
    note = str(body.get("note", "")).strip()
    if not note:
        raise ApiError(400, "note 不能为空")
    vault.add_local_memory(doll_id, note[:60])
    return api_cloud_memory_get(doll_id)


def api_cloud_memory_delete(doll_id, body):
    raise ApiError(400, "这个娃娃的记忆由云端管理，板子上只能补充，不能删除")


def api_mbti():
    return {"personas": [
        {"type": p["type"], "name": p["name"], "title": p["title"], "traits": p["traits"],
         "opener": p["opener"], "color": p["color"]} for p in PERSONAS.values()] or [{"type": t, "name": t, "title": "还没同步", "opener": "你来了。", "color": "#AE3EC9"} for t in MBTI_TYPES]}


def api_dolls_list():
    return {"dolls": [{k: v for k, v in _view(d).items() if k != "notes"} for d in store.list_dolls()]}


def api_dolls_create(body):
    mbti = str(body.get("mbti", "")).upper()
    if mbti not in MBTI_TYPES:
        raise ApiError(400, "mbti 必须是 16 种类型之一，收到的是：%r" % mbti)
    return _view(store.create_doll(mbti, body.get("name"), body.get("maker")))


def api_dolls_get(doll_id):
    return _view(_doll_or_404(doll_id))


def api_dolls_update(doll_id, body):
    _doll_or_404(doll_id)
    fields = {k: v for k, v in body.items() if k in ("name", "mbti", "maker")}
    if "mbti" in fields:
        fields["mbti"] = str(fields["mbti"]).upper()
        if fields["mbti"] not in MBTI_TYPES:
            raise ApiError(400, "mbti 不合法")
    return _view(store.update_doll(doll_id, **fields))


def api_chat(doll_id, body):
    doll = _doll_or_404(doll_id)
    message = str(body.get("message", "")).strip()
    if not message:
        raise ApiError(400, "message 不能为空")
    message = message[:500]
    session = str(body.get("session", ""))[:64]

    persona = persona_of(doll.get("mbti"))
    for fact in _quick_facts(message):
        store.add_note(doll_id, fact)

    began = time.time()
    failed = False
    try:
        raw = llm.raw(build_prompt(persona, doll["name"], store.memory(doll_id)["notes"],
                                   store.pairs(doll_id, limit=4), message))
        reply = tidy_answer(raw)
    except Exception as e:  # noqa
        reply, failed = "（娃娃眨了眨眼，一时没接上话）你能再说一遍吗？", True
        llm.error = str(e)
    if not reply:
        reply = "（娃娃想了半天，还是没想好怎么说）换个说法试试？"

    store.append_turn(doll_id, "user", message, session)
    store.append_turn(doll_id, "assistant", reply, session)

    view = _view(doll)
    if view["user_turns"] % DIGEST_EVERY == 0:
        threading.Thread(target=_digest, args=(doll_id,), daemon=True).start()
    view.update({"reply": reply, "model_failed": failed, "elapsed_s": round(time.time() - began, 1)})
    return view


def api_memory_get(doll_id):
    _doll_or_404(doll_id)
    mem = store.memory(doll_id)
    return {"id": doll_id, "notes": mem["notes"], "updated_at": mem.get("updated_at", 0),
            "turns": store.turns(doll_id, limit=40)}


def api_memory_add(doll_id, body):
    _doll_or_404(doll_id)
    note = str(body.get("note", "")).strip()
    if not note:
        raise ApiError(400, "note 不能为空")
    return store.add_note(doll_id, note[:60])


def api_memory_delete(doll_id, body):
    _doll_or_404(doll_id)
    return store.delete_note(doll_id, str(body.get("note", "")))


def api_digest(doll_id):
    _doll_or_404(doll_id)
    return _digest(doll_id)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "GuokePengPeng/0.2"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def handle(self):
        # 手机切页面时会直接掐断连接；这不是故障，不打一长串报错吓人
        try:
            BaseHTTPRequestHandler.handle(self)
        except (ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _headers(self, status, kind, length):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _page(self):
        with open(os.path.join(HERE, "index.html"), "rb") as f:
            body = f.read()
        self._headers(200, "text/html; charset=utf-8", len(body))
        self.wfile.write(body)

    def _tuning_page(self):
        """演示页：手机扫一下就能看到说话方式在被调整。"""
        body = tuning_page.PAGE.encode("utf-8")
        self._headers(200, "text/html; charset=utf-8", len(body))
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "请求内容不是合法的 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "请求内容必须是一个 JSON 对象")
        return data

    def _route(self, method):
        path = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)
        parts = [unquote(p) for p in path.split("/") if p]
        try:
            if method == "OPTIONS":
                return self._headers(204, "text/plain", 0)
            if method == "GET" and (not parts or parts[0] in ("d", "c")):
                return self._page()
            if method == "GET" and parts == ["tuning"]:
                return self._tuning_page()
            if parts[:1] != ["api"] and parts[:1] != ["v1"]:
                raise ApiError(404, "没有这个地址")
            # ---- 云端按约定调板端的接口（见 docs/board-sync.md） ----
            if parts[:1] == ["v1"]:
                v = parts[1:]
                if v == ["generate"] and method == "POST":
                    # S100 上没有扩散模型，生图走云端；这里如实说明，不假装成功
                    raise ApiError(501, "板端（S100）没有生图模型，生图请使用云端 GPT Image / Nano Banana")
                if v == ["analyze"] and method == "POST":
                    return self._json(api_v1_analyze(self._body()))
                if v == ["capabilities"] and method == "GET":
                    return self._json(api_v1_capabilities())
                if v == ["wire-color"] and method == "POST":
                    return self._json(api_v1_wire_color(self._body()))
            rest = parts[1:]
            if rest == ["health"] and method == "GET":
                return self._json(api_health())
            if rest == ["mbti"] and method == "GET":
                return self._json(api_mbti())
            # ---- 人设调音层：说话方式随长期记忆演化 ----
            if rest == ["persona", "state"] and method == "GET":
                return self._json(api_persona_state((query.get("doll_id") or [""])[0]))
            # ---- 云端记忆仓库 ----
            if rest[:1] == ["nfc"] and len(rest) == 3 and method == "GET":
                meta = vault.resolve_alias(rest[2])
                if meta is None:
                    raise ApiError(404, "这个 NFC 别名还没有绑定娃娃")
                prof = vault.board_profile(meta["id"])
                return self._json({
                    "alias": rest[2], "doll_id": meta["id"], "name": meta.get("name", ""),
                    "mbti": meta.get("mbti", ""), "url": "/c/" + meta["id"],
                    "integrated": prof is not None, "notes": (prof or {}).get("notes", [])[:5]})
            if rest[:1] == ["sync"]:
                s = rest[1:]
                if s == ["status"] and method == "GET":
                    return self._json(api_sync_status())
                if s == ["dolls"]:
                    if method == "GET":
                        return self._json(api_sync_list())
                    if method in ("POST", "PUT"):
                        return self._json(api_sync_upsert("", self._body()))
                elif len(s) == 2 and s[0] == "dolls":
                    if method in ("POST", "PUT"):
                        return self._json(api_sync_upsert(s[1], self._body()))
                elif len(s) == 3 and s[0] == "dolls":
                    if s[2] == "events" and method == "POST":
                        return self._json(api_sync_events(s[1], self._body()))
                    if s[2] == "analysis" and method == "GET":
                        return self._json(api_sync_analysis(
                            s[1], int((query.get("wait") or ["0"])[0] or 0)))
                    if s[2] == "analyze" and method == "POST":
                        return self._json(api_sync_analyze(s[1]))
                    if s[2] == "events" and method == "GET":
                        return self._json(api_sync_raw(
                            s[1], int((query.get("limit") or ["50"])[0] or 50)))
                    if s[2] == "recall" and method == "GET":
                        return self._json(api_sync_recall(s[1], (query.get("q") or [""])[0]))
            # ---- 云端娃娃集成到板子上之后，在板子上和它聊 ----
            if len(rest) >= 2 and rest[0] == "cloud":
                doll_id, action = rest[1], (rest[2] if len(rest) > 2 else "")
                if len(rest) == 2 and method == "GET":
                    return self._json(api_cloud_get(doll_id))
                elif rest[2:] == ["chat"] and method == "POST":
                    return self._json(api_cloud_chat(doll_id, self._body()))
                elif rest[2:] == ["tuning"]:
                    if method == "GET":
                        return self._json(api_cloud_tuning(doll_id))
                    if method == "POST":
                        return self._json(api_cloud_tuning(doll_id, recompute=True))
                elif rest[2:] == ["memory"]:
                    if method == "GET":
                        return self._json(api_cloud_memory_get(doll_id))
                    if method == "POST":
                        return self._json(api_cloud_memory_add(doll_id, self._body()))
                    if method == "DELETE":
                        return self._json(api_cloud_memory_delete(doll_id, self._body()))
            # ---- 板子自己的娃娃（离线模式） ----
            if rest == ["dolls"]:
                if method == "GET":
                    return self._json(api_dolls_list())
                if method == "POST":
                    return self._json(api_dolls_create(self._body()), 201)
            if len(rest) >= 2 and rest[0] == "dolls":
                doll_id, action = rest[1].upper(), (rest[2] if len(rest) > 2 else "")
                if len(rest) == 2:
                    if method == "GET":
                        return self._json(api_dolls_get(doll_id))
                    if method == "PATCH":
                        return self._json(api_dolls_update(doll_id, self._body()))
                elif rest[2:] == ["chat"] and method == "POST":
                    return self._json(api_chat(doll_id, self._body()))
                elif rest[2:] == ["memory"]:
                    if method == "GET":
                        return self._json(api_memory_get(doll_id))
                    if method == "POST":
                        return self._json(api_memory_add(doll_id, self._body()))
                    if method == "DELETE":
                        return self._json(api_memory_delete(doll_id, self._body()))
                elif rest[2:] == ["digest"] and method == "POST":
                    return self._json(api_digest(doll_id))
            raise ApiError(404, "没有这个地址")
        except ApiError as e:
            return self._json({"detail": e.message}, e.status)
        except Exception as e:  # noqa
            sys.stderr.write("ERROR %s %s: %r\n" % (method, path, e))
            return self._json({"detail": "服务内部出错：%s" % e}, 500)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_DELETE(self):
        self._route("DELETE")

    def do_OPTIONS(self):
        self._route("OPTIONS")


def main():
    threading.Thread(target=llm.start, daemon=True).start()
    start_cloud_link(cloud_link)
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    httpd.daemon_threads = True
    sys.stderr.write("果壳碰碰 已启动 http://0.0.0.0:%d  模型=%s  数据=%s  云端同步=%s\n" % (
        PORT, llm.kind, DATA_DIR, "开" if cloud_link else "关"))
    sys.stderr.flush()
    httpd.serve_forever()


if __name__ == "__main__":
    main()
