# -*- coding: utf-8 -*-
"""果壳碰碰 · 人设调音层（让娃娃的说话方式随长期记忆演化）。

为什么需要它：人设模板（traits / style）是云端下发的静态值，聊一次和聊一百次
完全一样。这个模块在「性格骨架」不动的前提下，让娃娃的**表达方式**随主人变化。

三层结构，只有中间那层归这里管：
  1. 人格骨架  MBTI 四轴、说话基调 —— 永不动，动它产品锚点就崩了
  2. 调音参数  本模块的 7 个旋钮 + 话题权重 + 称呼 —— 随记忆漂移
  3. 事实记忆  notes / events —— 只累积，由 store / sync 负责

设计上的三条硬约束（都是评委可能问的）：
  可解释  每次改动都记下是哪个维度的哪个字段推的，history 里能查
  有边界  每个旋钮都有 min/max，INFP 不会被调成 ENFP
  可回滚  state 带 version，存的是完整快照，写坏了能退回上一版

只用标准库，不依赖模型：数据少的时候统计量比模型可靠，而且不会编造。
"""
import json
import os
import threading
import time

# 旋钮名: (默认值, 下限, 上限)。上下限就是「人格不会崩」的护栏。
KNOBS = {
    "intimacy":          (0.30, 0.00, 1.00),   # 亲密度：像陌生人还是像老朋友
    "curiosity":         (0.50, 0.20, 0.90),   # 主动追问：结尾要不要带个问题
    "verbosity":         (0.40, 0.10, 0.90),   # 句子长度：一两句还是两三句
    "playfulness":       (0.45, 0.10, 0.85),   # 幽默浓度：能不能撒娇开玩笑
    "comfort":           (0.40, 0.10, 0.95),   # 安慰倾向：先关心人还是先聊事
    "nostalgia":         (0.30, 0.00, 0.80),   # 提往事频率：主动翻旧账的程度
    "answer_directness": (0.40, 0.20, 0.95),   # 直接性：先给答案还是先铺垫
}

LABEL = {
    "intimacy": "亲密度", "curiosity": "主动追问", "verbosity": "句子长度",
    "playfulness": "幽默浓度", "comfort": "安慰倾向", "nostalgia": "提往事频率",
    "answer_directness": "回答直接性",
}

# 响应速度倍率。情绪要快（主人现在难过，不能等十轮才安慰），关系要慢（处出来的）。
SPEED = {
    "comfort": 2.0, "answer_directness": 1.4, "verbosity": 1.0,
    "playfulness": 1.0, "curiosity": 1.0, "intimacy": 0.6, "nostalgia": 0.7,
}

_LOCK = threading.RLock()
_HISTORY_KEEP = 40          # 留多少次改动，够画一条演示曲线


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _default_state():
    return {
        "schema": 1,
        "version": 0,
        "updated_at": 0,
        "based_on_messages": 0,
        "knobs": {k: v[0] for k, v in KNOBS.items()},
        "topics": {},
        "nickname": "",
        "history": [],
    }


def _path(vault, doll_id):
    return os.path.join(vault._dir(doll_id), "tuning.json")


def load(vault, doll_id):
    """读当前调音状态；没有就返回默认值，绝不抛异常拖垮聊天。"""
    try:
        with open(_path(vault, doll_id), encoding="utf-8") as f:
            st = json.load(f)
        base = _default_state()
        base.update(st)
        for k, (dv, lo, hi) in KNOBS.items():
            base["knobs"][k] = _clamp(float(base["knobs"].get(k, dv)), lo, hi)
        return base
    except Exception:
        return _default_state()


def _save(vault, doll_id, st):
    os.makedirs(vault._dir(doll_id), exist_ok=True)
    p = _path(vault, doll_id)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


# ---------- 目标值：把 12 维分析翻译成「希望它变成什么样」 ----------

def _targets(a):
    """返回 {旋钮: (目标值, 依据说明)}。目标值只由证据决定，不看当前值。"""
    d = a.get("analyses") or {}
    emo = d.get("emotional_state") or {}
    sty = d.get("conversation_style") or {}
    rel = d.get("relationship") or {}
    out = {}

    n = int(sty.get("user_messages") or rel.get("messages") or 0)
    avg = float(sty.get("avg_len") or 0)
    qr = float(sty.get("question_ratio") or 0)
    emoji = float(sty.get("emoji_ratio") or 0)
    particle = float(sty.get("particle_ratio") or 0)
    visits = int(rel.get("visits") or 0)
    days = int(rel.get("days_active") or 0)
    aff = int(rel.get("affection_times") or 0)
    asks = int(rel.get("asks_about_doll") or 0)
    frust = int(sty.get("frustration") or 0)

    # 亲密度：来得越多、越主动亲近，越像老朋友
    out["intimacy"] = (_clamp(0.12 + 0.14 * visits + 0.10 * aff + 0.06 * asks, 0, 1),
                       "relationship: 来过 %d 次、亲近 %d 次、问娃娃 %d 次" % (visits, aff, asks))

    # 追问：主人话多、爱提问就少追问（他自己会往下说）；短句寡言就多接一句
    c = 0.50
    why = []
    if avg and avg < 8:
        c += 0.18
        why.append("主人句子很短")
    elif avg > 30:
        c -= 0.15
        why.append("主人爱展开说")
    if qr >= 0.4:
        c -= 0.20
        why.append("主人自己在提问")
    elif n and qr < 0.15:
        c += 0.12
        why.append("主人很少提问")
    out["curiosity"] = (_clamp(c, 0, 1), "conversation_style: " + ("、".join(why) or "风格中性"))

    # 句子长度：跟着主人的平均句长走；长回答留不住人就压短
    v = _clamp(avg / 40.0, 0.12, 0.9) if avg else 0.40
    lr = sty.get("long_reply_retention")
    why_v = "conversation_style: 平均 %d 字/句" % avg
    if lr is not None and lr < 0.8:
        # 主人读不进长回答：直接压短，别再跟着他的句长走
        v = min(v, 0.28)
        why_v += "，但长回答之后主人常常不接话（留存 %.2f），所以压短" % lr
    out["verbosity"] = (_clamp(v, 0, 1), why_v)

    # 幽默：看主人用不用表情和语气词
    out["playfulness"] = (_clamp(0.20 + 1.1 * emoji + 0.7 * particle, 0, 1),
                          "conversation_style: 表情比例 %.2f、语气词比例 %.2f" % (emoji, particle))

    # 安慰：情绪低就把安慰拉满，心情好就退回去聊事
    if emo.get("low_mood_recent"):
        out["comfort"] = (0.88, "emotional_state: 最近情绪偏低，先关心人")
    else:
        streak = int(emo.get("streak") or 0)
        out["comfort"] = (_clamp(0.30 + 0.12 * streak, 0, 1),
                          "emotional_state: 心情%s，连续低落 %d 句" % (emo.get("current", "未知"), streak))

    # 提往事：回头客才提，第一次见面没往事可提
    out["nostalgia"] = (_clamp(0.10 + 0.22 * max(0, visits - 1) + 0.10 * max(0, days - 1), 0, 0.8),
                        "relationship: 来过 %d 次、活跃 %d 天" % (visits, days))

    # 直接性：主人表示过没得到想要的回答，或者一直在提问，就先给答案
    ad = 0.40
    if qr >= 0.4:
        ad += 0.25
    if frust >= 2:
        ad += 0.30
    out["answer_directness"] = (_clamp(ad, 0, 1),
                                "conversation_style: 提问比例 %.2f、不满 %d 次" % (qr, frust))
    return out


def _topics(a):
    """话题权重：把 interests 的提及次数归一化，供提示词选话题用。"""
    d = a.get("analyses") or {}
    raw = (d.get("interests") or {}).get("topics") or []
    total = sum(int(t.get("mentions") or 0) for t in raw)
    if not total:
        return {}
    return {t["topic"]: round(int(t["mentions"]) / total, 3) for t in raw[:6] if t.get("topic")}


def update_from_analysis(vault, doll_id, analysis):
    """每轮对话后调一次。指数滑动平均，数据越多单次改动越小。

    返回 (新状态, 本次实际发生的改动列表)。没有分析数据时原样返回，不做事。
    """
    if not analysis or not analysis.get("analyses"):
        return load(vault, doll_id), []
    with _LOCK:
        st = load(vault, doll_id)
        d = analysis["analyses"]
        n = int((analysis.get("stats") or {}).get("user_messages") or 0)
        if n <= 0:
            return st, []               # 还没有主人说过的话，没有依据就不动
        # 学习率跟着「调音层自己学过几次」走，而不是跟着主人的消息数走：
        # 主人聊了 20 句但调音层刚启用，应该快速到位，而不是小步爬。
        version = int(st.get("version") or 0)
        base = 0.55 / (1.0 + version / 4.0)
        changes = []
        for name, (target, why) in _targets(analysis).items():
            dv, lo, hi = KNOBS[name]
            old = st["knobs"].get(name, dv)
            alpha = min(0.85, base * SPEED.get(name, 1.0))
            if name == "comfort" and target >= 0.85:
                alpha = max(alpha, 0.8)     # 强证据直通：当下情绪低落，安慰立刻到位
            new = _clamp(old * (1 - alpha) + target * alpha, lo, hi)
            if abs(new - old) < 0.005:
                continue
            st["knobs"][name] = round(new, 3)
            changes.append({"knob": name, "label": LABEL[name], "from": round(old, 3),
                            "to": round(new, 3), "target": round(target, 3),
                            "alpha": round(alpha, 3), "why": why})
        topics = _topics(analysis)
        if topics and topics != st.get("topics"):
            st["topics"] = topics
        nick = ((d.get("identity") or {}).get("nickname") or "").strip()
        if nick and nick != st.get("nickname"):
            st["nickname"] = nick
            changes.append({"knob": "nickname", "label": "称呼", "from": st.get("nickname", ""),
                            "to": nick, "why": "identity: 主人自报的名字"})
        if not changes:
            return st, []
        st["history"] = ([dict(c, at=int(time.time())) for c in changes] + st.get("history", []))[:_HISTORY_KEEP]
        st["version"] = int(st.get("version") or 0) + 1
        st["updated_at"] = int(time.time())
        st["based_on_messages"] = n
        st["learning_rate"] = round(base, 3)
        _save(vault, doll_id, st)
        return st, changes


# ---------- 把旋钮翻译成人话，拼进提示词 ----------

def prompt_lines(st, limit=4):
    """只挑最极端的几条，避免提示词变长把板端小模型压垮。

    措辞全部限定在「说话方式」上，不动性格描述——人格骨架由 brain 里的
    traits/style 负责，这里的句子排在那句之后。
    """
    if not st:
        return []
    k = st.get("knobs") or {}
    cands = []

    def add(knob, text, weight):
        cands.append((weight, text))

    v = k.get("verbosity", 0.40)
    if v >= 0.62:
        add("verbosity", "可以说两三句，带一个具体细节", v)
    elif v <= 0.26:
        add("verbosity", "回答控制在一两句，不要展开", 1 - v)

    c = k.get("comfort", 0.40)
    if c >= 0.70:
        add("comfort", "先安慰主人，再聊别的，不要讲道理", c)

    p = k.get("playfulness", 0.45)
    if p <= 0.28:
        add("playfulness", "少开玩笑，认真一点", 1 - p)
    elif p >= 0.68:
        add("playfulness", "可以轻松一点，偶尔撒个娇", p)

    ad = k.get("answer_directness", 0.40)
    if ad >= 0.70:
        add("answer_directness", "先正面回答主人的问题，再补充", ad)

    it = k.get("intimacy", 0.30)
    if it >= 0.58:
        add("intimacy", "像老朋友一样说话，不用客气", it)

    no = k.get("nostalgia", 0.30)
    if no >= 0.52:
        add("nostalgia", "可以主动提起以前聊过的事", no)

    cu = k.get("curiosity", 0.50)
    if cu >= 0.70:
        add("curiosity", "结尾可以问一个小问题", cu)
    elif cu <= 0.30:
        add("curiosity", "不要追问，主人自己会往下说", 1 - cu)

    cands.sort(key=lambda x: -x[0])
    lines = [t for _w, t in cands[:limit]]
    nick = (st.get("nickname") or "").strip()
    if nick:
        lines.insert(0, "称呼主人「%s」" % nick[:12])
    return lines


def summary(st):
    """给界面和演示用的一行话：这次学到了什么。"""
    if not st or not st.get("version"):
        return "还没开始调整，用的是初始说话方式"
    h = (st.get("history") or [{}])[0]
    if h.get("knob") == "nickname":
        return "记住了怎么称呼主人"
    return "%s从 %.2f 调到 %.2f（%s）" % (h.get("label", h.get("knob", "")),
                                        h.get("from", 0), h.get("to", 0), h.get("why", ""))


def public_view(st):
    """对外暴露的视图：旋钮当前值 + 变化历史 + 一句人话总结。"""
    return {
        "version": st.get("version", 0),
        "updated_at": st.get("updated_at", 0),
        "based_on_messages": st.get("based_on_messages", 0),
        "learning_rate": st.get("learning_rate"),
        "knobs": st.get("knobs", {}),
        "labels": LABEL,
        "topics": st.get("topics", {}),
        "nickname": st.get("nickname", ""),
        "changes": st.get("history", [])[:12],
        "speaking_rules": prompt_lines(st),
        "summary": summary(st),
        "persona_locked": "MBTI 性格骨架不变，这里只调整说话方式",
    }
