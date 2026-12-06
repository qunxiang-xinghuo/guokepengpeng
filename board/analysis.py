# -*- coding: utf-8 -*-
"""果壳碰碰 · 实时分析引擎（规则层）。

输入：这个娃娃名下的全部原始记录 + 娃娃档案。
输出：关于「这位主人」的 12 个维度的分析，每个维度都有：
  summary       一句话结论（给人和云端大模型看的）
  confidence    可信度 0~1（依据越多越高；只是语言线索的天然偏低）
  evidence      原文依据
  prompt_lines  可以直接拼进提示词的句子

只用规则和词表，不依赖模型，所以每来一批新记录都能立刻重算。
"""
import re

TOPICS = {
    "手作": ("手作", "做娃娃", "缝", "针线", "胶枪", "布料", "果壳", "橡果", "松果", "材料", "枫叶"),
    "画画设计": ("画画", "画了", "设计", "配色", "手绘", "插图"),
    "出行": ("旅行", "旅游", "出差", "海边", "爬山", "机场", "坐飞机"),
    "美食": ("好吃", "美食", "咖啡", "奶茶", "做饭", "吃"),
    "音乐": ("听歌", "唱歌", "音乐", "乐队", "钢琴", "吉他"),
    "宠物": ("猫", "狗", "宠物", "仓鼠"),
    "工作": ("上班", "工作", "加班", "老板", "项目", "开会"),
    "学习": ("学习", "考试", "上学", "作业", "考研", "读书"),
    "家人朋友": ("妈妈", "爸爸", "家人", "朋友", "闺蜜", "孩子"),
    "健康": ("过敏", "医院", "身体", "失眠", "熬夜"),
    "心情": ("开心", "难过", "累", "烦", "焦虑", "压力", "治愈", "放松", "害怕"),
}

TENDENCY = {
    "e_i": {"E": ("朋友", "一起", "大家", "热闹", "聚会", "分享"),
            "I": ("自己", "独处", "安静", "一个人", "宅", "不想说话")},
    "s_n": {"S": ("怎么做", "步骤", "颜色", "多少钱", "具体", "多少"),
            "N": ("想象", "可能", "意义", "未来", "梦想", "如果")},
    "t_f": {"T": ("因为", "所以", "逻辑", "方案", "效率", "数据"),
            "F": ("感觉", "开心", "难过", "害怕", "在意", "温暖")},
    "j_p": {"J": ("计划", "安排", "准时", "清单", "准备好"),
            "P": ("随便", "看情况", "突然", "临时", "都行")},
}

POS = ("开心", "高兴", "喜欢", "笑", "哈哈", "太好了", "棒", "不错", "谢谢", "幸福", "满意", "可爱",
       "好玩", "有意思", "期待", "好耶", "顺利")
NEG = ("难过", "累", "烦", "焦虑", "压力", "害怕", "失眠", "不开心", "伤心", "想哭", "崩溃", "紧张",
       "担心", "孤单", "孤独", "无聊", "生气", "委屈", "难受", "郁闷", "无语", "唉")

PLAN = re.compile(r"明天|后天|下周|周末|下次|以后|待会|等会|晚上|打算|计划|准备去|要去|想去做|约了|要考试|要出差")
FRUSTRATION = ("没听懂", "再说一遍", "不是这个意思", "答非所问", "重说", "听不懂", "没回答", "不是问你", "答不上")
AFFECTION = ("喜欢你", "爱你", "想你", "抱抱", "谢谢你", "谢谢", "好喜欢", "宝贝", "可爱")
ASKS_DOLL = ("你喜欢", "你会不会", "你能不能", "你想", "你叫什么", "你累", "你饿", "你今天", "你是谁",
             "你几岁", "你吃饭", "你睡觉", "你记得", "你会一直", "你会像")
SELF_MBTI = re.compile(r"我(?:也是|就是|是)\s*([IE])([SN])([TF])([JP])(?![A-Za-z])", re.I)
COLOR = re.compile(r"(?:红|粉|蓝|绿|黄|紫|黑|白|棕|金|橙)色")
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
CJK = re.compile(r"[\u4e00-\u9fff]+")
STOP_CHARS = set("的了是我你有他她它这那什怎为因所如但还就不了没有知道一个一些这样那样话呢吧啊呀嘛哦")
STOP_WORDS = ("喜欢", "今天", "明天", "觉得", "有点", "真的", "可以", "好多", "东西", "时候", "一点", "自己",
              "还是", "已经", "其实", "然后", "不是", "就是", "什么", "怎么", "为什么", "没有", "一个")
SESSION_GAP_S = 1800
RECENT_N = 12          # 「最近」= 主人最近说的 12 句


def _one(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _ets(e):
    try:
        return int(float(e.get("ts") or 0))
    except Exception:
        return 0


def dim(summary, confidence, evidence=None, prompt=None, **extra):
    d = {"summary": summary, "confidence": round(float(confidence), 2), "evidence": (evidence or [])[:8]}
    if prompt:
        d["prompt_lines"] = [p for p in prompt if p][:6]
    d.update(extra)
    return d


def _quote(text, limit=28):
    return "「%s」" % _one(text, limit)


def quick_facts(text):
    """主人直接说出口的事实：[(类别, 要点, 原词)]。"""
    rules = [
        (r"我(?:叫|的名字叫|的名字是|名字叫)\s*([\u4e00-\u9fffA-Za-z·]{1,8})", "主人叫{}", "nickname"),
        (r"我(?:最|特别|超)?喜欢([^，。！？,.!?～~]{1,14})", "主人喜欢{}", "like"),
        (r"我(?:最|特别)?(?:不喜欢|讨厌|怕)([^，。！？,.!?～~]{1,12})", "主人不喜欢{}", "dislike"),
        (r"我(?:对)?([^，。！？,.!?～~]{1,10})过敏", "主人对{}过敏", "allergy"),
    ]
    facts = []
    for pattern, tpl, kind in rules:
        m = re.search(pattern, text or "")
        if m:
            value = m.group(1).strip()
            if value and value not in ("的", "你", "你呀"):
                facts.append((kind, tpl.format(value), value))
    return facts[:2]


def sessions_of(events):
    """把聊天记录按时间间隔切成一段段会话。"""
    out, cur = [], None
    for e in events:
        if e.get("type") != "chat" or e.get("role") not in ("user", "assistant"):
            continue
        text = str(e.get("text") or "").strip()
        if not text:
            continue
        ts = _ets(e)
        item = (ts, e["role"], text)
        if cur is not None and (not ts or not cur["end"] or ts - cur["end"] <= SESSION_GAP_S):
            cur["msgs"].append(item)
            cur["end"] = max(cur["end"], ts)
        else:
            cur = {"start": ts, "end": ts, "msgs": [item]}
            out.append(cur)
    return out


def context(events):
    """把原始记录整理成好用的形状。"""
    memories = []
    for e in events:
        if e.get("type") != "memory":
            continue
        value = _one(e.get("value"), 120)
        if not value:
            continue
        if e.get("op", "add") == "add":
            if not any(m["value"] == value for m in memories):
                memories.append({"kind": str(e.get("kind", "fact")), "value": value, "ts": _ets(e)})
        else:
            memories = [m for m in memories if m["value"] != value]
    user = [(_ets(e), str(e["text"]), i) for i, e in enumerate(events)
            if e.get("type") == "chat" and e.get("role") == "user" and e.get("text")]
    assistant = [(_ets(e), str(e["text"])) for e in events
                 if e.get("type") == "chat" and e.get("role") == "assistant" and e.get("text")]
    return {"events": events, "memories": memories, "user": user, "assistant": assistant,
            "sessions": sessions_of(events)}


def dim_identity(ctx):
    nickname, stated, facts = None, [], []
    for ts, text, _ in ctx["user"]:
        for kind, note, value in quick_facts(text):
            if kind == "nickname":
                nickname = nickname or value
            else:
                stated.append({"text": note, "quote": _quote(text), "ts": ts})
    for m in ctx["memories"]:
        if m["kind"] == "user_nickname":
            nickname = nickname or m["value"]
        else:
            facts.append({"kind": m["kind"], "text": m["value"], "ts": m["ts"]})
    head = "称呼主人「%s」" % nickname if nickname else "还不知道怎么称呼主人"
    n = len(ctx["user"])
    lines = ([head] if nickname else []) + \
        ["主人说过：" + s["text"] for s in stated[:6] if not s["text"].startswith(("主人喜欢", "主人不喜欢", "主人对"))] + \
        ["云端记住的：" + f["text"] for f in facts
         if f["kind"] not in ("user_nickname", "accessories") and "过敏" not in f["text"]][:4]
    known = [s["text"] for s in stated] + [f["text"] for f in facts if f["kind"] != "accessories"]
    summary = head + ("；已经知道 %d 件关于主人的明确事实" % len(known) if known else "")
    return dim(summary, min(1, 0.4 + 0.1 * len(known)), [s["quote"] for s in stated[:5]],
               lines, nickname=nickname, stated=stated[:12], facts=facts[:12], user_messages=n)


def dim_preferences(ctx):
    likes, dislikes, allergies, chosen, others = [], [], [], [], []
    for ts, text, _ in ctx["user"]:
        for kind, note, value in quick_facts(text):
            value = value.rstrip("了的地得啊呀哦吧呢")
            item = {"text": value, "quote": _quote(text), "ts": ts}
            bucket = {"like": likes, "dislike": dislikes, "allergy": allergies}.get(kind)
            if bucket is not None and not any(value in x["text"] or x["text"] in value for x in bucket):
                bucket.append(item)
    for m in ctx["memories"]:
        item = {"text": m["value"], "quote": "云端记忆", "ts": m["ts"]}
        if "过敏" in m["value"]:
            allergies.append(item)
        elif m["kind"] == "accessories":
            chosen.append({"label": m["value"]})
        elif m["kind"] != "user_nickname" and not any(item["text"] in o["text"] or o["text"] in item["text"] for o in others):
            others.append(item)
    for e in ctx["events"]:
        if e.get("type") == "material":
            data = e.get("data") or {}
            chosen.append({"id": e.get("value") if str(e.get("value", "")).startswith("kit_") else data.get("id"),
                           "label": data.get("label") or e.get("value") or ""})
    for c in list(chosen):
        for part in re.split(r"[、,，;；/]+", c.get("label") or ""):
            if len(part.strip()) >= 2:
                chosen.append({"label": part.strip()})
    lines = []
    if allergies:
        lines.append("重要：主人%s，不要提、不要推荐相关的东西" % "、".join(a["text"] for a in allergies))
    if dislikes:
        lines.append("主人不喜欢或害怕：%s，聊到要小心" % "、".join(d["text"] for d in dislikes[:4]))
    if likes:
        lines.append("主人喜欢：%s，可以多聊" % "、".join(l["text"] for l in likes[:4]))
    if others:
        lines.append("关于主人：%s" % "；".join(o["text"][:20] for o in others[:4]))
    head = "喜欢 %s" % "、".join(l["text"] for l in likes[:4]) if likes else "还不知道主人喜欢什么"
    return dim(head, min(1, 0.5 + 0.15 * (len(likes) + len(dislikes) + len(allergies) + len(others))),
               [x["quote"] for x in (allergies + dislikes + likes + others)[:6]], lines,
               likes=likes[:8], dislikes=dislikes[:8], allergies=allergies[:8], others=others[:8],
               chosen=chosen[:12])


def _keywords(texts):
    """主人反复说到的词：2~3 个字的中文片段，至少出现 2 次、分布在至少 2 句话里（聊得少时也看得出重点）。"""
    freq, docs = {}, {}
    for text in texts:
        seen = set()
        for run in CJK.findall(text):
            for n in (2, 3):
                for i in range(len(run) - n + 1):
                    g = run[i:i + n]
                    if not any(c in STOP_CHARS for c in g):
                        seen.add(g)
        for g in seen:
            freq[g] = freq.get(g, 0) + 1
            docs[g] = docs.get(g, 0) + 1
    cands = [(g, c) for g, c in freq.items() if c >= 2 and docs[g] >= 2 and g not in STOP_WORDS]
    out = []
    for g, c in sorted(cands, key=lambda x: (-len(x[0]), -x[1])):   # 更长且同样常见的词优先
        if not any(g in o and oc >= c for o, oc in out):
            out.append((g, c))
    return [{"word": g, "mentions": c} for g, c in sorted(out, key=lambda x: -x[1])[:8]]


def dim_interests(ctx):
    """主人关心什么：话题（整体 + 最近）、反复说的词、提到的颜色、给娃娃用过的材料。"""
    texts = [t for _, t, _ in ctx["user"]]
    recent = texts[-RECENT_N:]
    topics = []
    for name, words in TOPICS.items():
        n = sum(t.count(w) for t in texts for w in words)
        if not n:
            continue
        r = sum(t.count(w) for t in recent for w in words)
        rate, rrate = n / max(1, len(texts)), r / max(1, len(recent))
        trend = "最近聊得多" if (r >= 2 and rrate > rate * 1.5) else (
            "最近没聊" if len(texts) > RECENT_N and r == 0 else "一直有聊")
        topics.append({"topic": name, "mentions": n, "recent": r, "trend": trend})
    topics.sort(key=lambda t: -t["mentions"])
    kws = _keywords(texts[-400:])
    colors = sorted({c for t in texts for c in COLOR.findall(t)})
    words = {k["word"]: k["mentions"] for k in kws}
    for name, ws in TOPICS.items():
        for w in ws:
            c = sum(t.count(w) for t in texts)
            if c >= 2 and len(w) >= 2:
                words[w] = c
    for c in colors:
        words[c] = max(words.get(c, 0), 3)
    hot = [t for t in topics if t["trend"] == "最近聊得多"]
    lines = ["主人常聊：%s" % "、".join(t["topic"] for t in topics[:4])] if topics else []
    if hot:
        lines.append("主人最近对%s聊得多，可以从这里接话" % "、".join(t["topic"] for t in hot[:3]))
    if colors:
        lines.append("主人提到过喜欢%s" % "、".join(colors[:3]))
    head = "常聊 %s" % "、".join("%s×%d" % (t["topic"], t["mentions"]) for t in topics[:3]) if topics else "还看不出主人关心什么"
    return dim(head, min(1, 0.3 + 0.07 * sum(t["mentions"] for t in topics)),
               ["%s 提到 %d 次" % (t["topic"], t["mentions"]) for t in topics[:5]], lines,
               topics=topics[:10], keywords=kws, colors=colors[:5], words=words,
               n_messages=len(texts))


def _mood(text):
    return sum(text.count(w) for w in POS), sum(text.count(w) for w in NEG)


def _tone(p, n):
    if not p and not n:
        return "平静"
    if p > n:
        return "正向"
    return "负向" if n > p else "复杂"


RANK = {"正向": 1, "平静": 0, "复杂": 0, "负向": -1}


def dim_emotion(ctx):
    """主人现在心情如何、一路怎么变化、什么事让主人情绪低落。"""
    recent = ctx["user"][-6:]
    score, hits, evidence = 0, 0, []
    for i, (ts, text, _) in enumerate(recent):
        p, n = _mood(text)
        score += (p - n) * (2 if i >= len(recent) - 2 else 1)
        if p or n:
            hits += 1
            found = [w for w in POS if w in text] + [w for w in NEG if w in text]
            evidence.append("%s → %s" % (_quote(text, 22), "、".join(found[:3])))
    current = "偏低" if score < 0 else "不错" if score > 0 else "平稳"
    trajectory = []
    for s in ctx["sessions"]:
        p = sum(_mood(text)[0] for _, role, text in s["msgs"] if role == "user")
        n = sum(_mood(text)[1] for _, role, text in s["msgs"] if role == "user")
        trajectory.append({"at": s["start"], "tone": _tone(p, n), "positive": p, "negative": n})
    trend = None
    if len(trajectory) >= 2:
        diff = RANK[trajectory[-1]["tone"]] - RANK[trajectory[-2]["tone"]]
        trend = "回升" if diff > 0 else "走低" if diff < 0 else "平稳"
    streak = sum(1 for _, text, _ in ctx["user"][-5:] if _tone(*_mood(text)) == "负向")
    triggers = {}
    for _, text, _ in ctx["user"]:
        if _tone(*_mood(text)) != "负向":
            continue
        for name, ws in TOPICS.items():
            if name == "心情" or not any(w in text for w in ws):   # 「心情」本身就是情绪词，不能拿它当诱因
                continue
                triggers[name] = triggers.get(name, 0) + 1
    triggers = sorted([{"topic": k, "times": v} for k, v in triggers.items() if v >= 2],
                      key=lambda t: -t["times"])[:3]
    summary = "主人最近心情%s" % current
    if streak >= 3:
        summary += "，最近 5 句里有 %d 句情绪低落" % streak
    if trend:
        summary += "；和上一次比%s" % trend
    if triggers:
        summary += "；聊到%s时容易情绪低落" % "、".join(t["topic"] for t in triggers)
    lines = []
    if current == "偏低" or streak >= 3:
        lines.append("主人最近情绪偏低：先关心人，再聊事，少讲道理")
    elif current == "不错":
        lines.append("主人最近心情不错：可以轻快一点，多分享有趣的事")
    if triggers:
        lines.append("聊到%s时主人情绪会低落，先别主动提" % "、".join(t["topic"] for t in triggers))
    return dim(summary, min(1, 0.3 + 0.2 * hits) if hits else 0.15, evidence, lines,
               current=current, streak=streak, trend=trend, trajectory=trajectory[-12:],
               triggers=triggers, low_mood_recent=current == "偏低" or streak >= 3)


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def dim_style(ctx):
    """主人怎么说话、怎么读回答：据此决定娃娃该怎么回。"""
    texts = [t for _, t, _ in ctx["user"]]
    n = len(texts)
    avg = round(sum(len(t) for t in texts) / n) if n else 0
    q = sum(1 for t in texts if "？" in t or "?" in t)
    emoji = sum(1 for t in texts if EMOJI.search(t))
    particle = sum(1 for t in texts if any(c in t for c in "啊呀呢吧哈嘛哦哟啦"))
    switches, latency, long_ret, short_ret, questions = 0, [], [0, 0], [0, 0], [0, 0]
    for s in ctx["sessions"]:
        msgs = s["msgs"]
        last_topics = None
        for i, (ts, role, text) in enumerate(msgs):
            if role == "user":
                tp = frozenset(name for name, ws in TOPICS.items() if any(w in text for w in ws))
                if last_topics is not None and tp != last_topics and (tp or last_topics):
                    switches += 1
                last_topics = tp
                continue
            nxt = msgs[i + 1] if i + 1 < len(msgs) else None
            ret = nxt is not None and nxt[1] == "user"
            bucket = long_ret if len(text) >= 80 else short_ret
            bucket[1] += 1
            bucket[0] += 1 if ret else 0
            if text.rstrip().endswith(("？", "?")):
                questions[1] += 1
                questions[0] += 1 if ret else 0
            if ret and ts and nxt[0] and 0 < nxt[0] - ts < 900:
                latency.append(nxt[0] - ts)
    frustration = sum(texts.count(w) for w in FRUSTRATION)
    med = _median(latency)
    features, lines = [], []
    if n >= 4:
        if avg <= 8:
            features.append("话不多")
            lines.append("主人话不多：回答短一点，一次只问一个问题")
        elif avg >= 30:
            features.append("爱展开说")
            lines.append("主人爱展开说：多接话、少打断、多追问细节")
        if n and q / n >= 0.4:
            features.append("常提问")
            lines.append("主人常提问：先给具体答案，再补充")
        if n and emoji / n >= 0.3:
            features.append("爱用表情")
            lines.append("主人爱用表情符号，可以适当用")
        if long_ret[1] >= 3 and short_ret[1] >= 3:
            lr, sr = long_ret[0] / long_ret[1], short_ret[0] / short_ret[1]
            if lr < sr - 0.1:
                features.append("长回答后容易走")
                lines.append("长回答之后主人常常不接话：把回答控制在两三句")
            else:
                features.append("读得进长回答")
                lines.append("主人读得进长回答：可以讲完整的小故事")
    if med is not None:
        if med <= 10:
            features.append("回得快")
        elif med >= 40:
            features.append("喜欢慢慢看")
    if frustration >= 2:
        features.append("有过不满")
        lines.append("主人有 %d 次表示没得到想要的回答：先正面回答，再展开" % frustration)
    summary = "主人说了 %d 句，平均 %d 字/句，%d%% 是提问" % (n, avg, round(100 * q / n) if n else 0)
    if features:
        summary += "；" + "、".join(features)
    return dim(summary, min(1, n / 8) if n else 0, [], lines,
               user_messages=n, avg_len=avg, question_ratio=round(q / n, 2) if n else 0,
               emoji_ratio=round(emoji / n, 2) if n else 0, particle_ratio=round(particle / n, 2) if n else 0,
               topic_switches=switches, reply_latency_s=med,
               long_reply_retention=round(long_ret[0] / long_ret[1], 2) if long_ret[1] else None,
               short_reply_retention=round(short_ret[0] / short_ret[1], 2) if short_ret[1] else None,
               answer_doll_question_rate=round(questions[0] / questions[1], 2) if questions[1] else None,
               frustration=frustration, features=features)


AXES = ("e_i", "s_n", "t_f", "j_p")


def dim_tendency(ctx):
    """性格倾向线索：只数主人自己说过的话里出现的词。是线索，不是测评结果。"""
    texts = [t for _, t, _ in ctx["user"]]
    tendency = {}
    for axis in AXES:
        sides = list(TENDENCY[axis].items())
        counts = {side: [w for t in texts for w in words if w in t] for side, words in sides}
        (sa, _), (sb, _) = sides
        total = len(counts[sa]) + len(counts[sb])
        if total >= 4 and len(counts[sa]) != len(counts[sb]):
            win = sa if len(counts[sa]) > len(counts[sb]) else sb
            tendency[axis] = {"hint": win, "confidence": round(len(counts[win]) / total * min(1, total / 12), 2),
                             "evidence": sorted(set(counts[win]))[:6]}
        else:
            tendency[axis] = {"hint": None, "confidence": 0, "evidence": []}
    known = [k for k in AXES if tendency[k]["hint"]]
    text = "".join(tendency[k]["hint"] for k in known)
    summary = "从用词看，主人偏 %s（只是线索）" % text if known else "还看不出主人的性格倾向"
    lines = ["主人用词偏 %s（只是语言线索，不要当成测评结果）" % text] if known else []
    return dim(summary, max([tendency[k]["confidence"] for k in AXES] + [0]),
               [w for k in known for w in tendency[k]["evidence"][:2]][:6], lines, axes=tendency)


def _gap(hours):
    """两次来访隔了多久：不到两天说小时，更久说天。"""
    return ("约 %g 天" % round(hours / 24, 1)) if hours >= 48 else ("约 %g 小时" % round(hours, 1))


def dim_relationship(ctx, meta):
    """主人和这个娃娃处得怎么样：来过几次、亲不亲近、把不把娃娃当回事。"""
    texts = [t for _, t, _ in ctx["user"]]
    n = len(texts)
    name = str(meta.get("name") or "")
    affection = [w for t in texts for w in AFFECTION if w in t]
    aff_n = sum(1 for t in texts if any(w in t for w in AFFECTION))
    asks = sum(1 for t in texts if any(w in t for w in ASKS_DOLL))
    mention = sum(1 for t in texts if name and name in t)
    ss = ctx["sessions"]
    days = len({ts // 86400 for ts, _t, _i in ctx["user"] if ts})
    gaps = [(ss[i]["start"] - ss[i - 1]["end"]) / 3600 for i in range(1, len(ss))
            if ss[i]["start"] and ss[i - 1]["end"] and ss[i]["start"] > ss[i - 1]["end"]]
    back = ("隔了%s又回来" % _gap(_median(gaps))) if gaps else ""
    summary = "主人来过 %d 次，一共聊了 %d 句" % (len(ss), n)
    if len(ss) >= 2:
        summary += "，是回头的访客"
    if aff_n:
        summary += "；对娃娃表达过 %d 次亲近" % aff_n
    if asks:
        summary += "；%d 次主动问娃娃自己的事" % asks
    lines = []
    if len(ss) >= 2:
        lines.append("主人不是第一次来（上次%s）。可以提到上次聊过的事，让主人知道你记得" % back)
    if aff_n >= 2:
        lines.append("主人对娃娃很亲近（%s）：像老朋友一样回应" % "、".join(sorted(set(affection))[:3]))
    if asks:
        lines.append("主人会主动问娃娃的感受：认真把娃娃当成一个有自己想法的角色来回答")
    return dim(summary, min(1, n / 6) if n else 0, sorted(set(affection))[:6], lines,
               visits=len(ss), messages=n, days_active=days, affection_times=aff_n,
               asks_about_doll=asks, doll_name_mentions=mention,
               self_disclosure=round(sum(1 for t in texts if "我" in t) / n, 2) if n else None)


def dim_loops(ctx):
    """没说完的事：主人问了还没回答的、主人提到要去做的事。娃娃主动跟进，会显得记得人。"""
    unanswered, plans, used = [], [], set()
    for s in ctx["sessions"]:
        last = s["msgs"][-1] if s["msgs"] else None
        if last and last[1] == "user" and last[2].rstrip().endswith(("？", "?")):
            unanswered.append({"question": last[2][:40], "ts": last[0]})
    for ts, text, _ in reversed(ctx["user"]):
        for sent in re.split(r"[。！？!?\n]+", text):
            sent = sent.strip()
            if not (4 <= len(sent) <= 60) or not PLAN.search(sent) or sent in used:
                continue
            used.add(sent)
            # 长句只留和时间安排有关的那几个小句，别把整句话都当成「要做的事」
            hit = [c.strip() for c in re.split(r"[，,；;：:]+", sent) if PLAN.search(c)]
            plan = sent if len(sent) <= 14 else "，".join(hit)[:40]
            if len(plan) >= 4 and not any(plan == p["plan"] for p in plans):
                plans.append({"plan": plan, "ts": ts})
    plans = plans[:6]
    summary = "%d 件主人提到要做的事" % len(plans) if plans else ""
    if unanswered:
        summary = (summary + "，" if summary else "") + "%d 个问题还没回答" % len(unanswered)
    lines = ["主人提到过这些事，可以问问进展：%s" % "；".join(p["plan"] for p in plans[:3])] if plans else []
    if unanswered:
        lines.append("主人上次问了你还没回答：%s" % " / ".join(u["question"] for u in unanswered[:2]))
    return dim(summary or "暂时没有没说完的事", min(1, 0.5 + 0.1 * (len(plans) + len(unanswered))) if (plans or unanswered) else 0.2,
               [p["plan"] for p in plans[:4]] + [u["question"] for u in unanswered[:2]], lines,
               plans=plans, unanswered=unanswered[:4])


def dim_risks(ctx, d):
    """说话前必须知道的：过敏、忌讳、情绪低落、敏感话题、沟通上的不满。排在提示词最前面。"""
    items = []
    for a in d["preferences"]["allergies"]:
        items.append({"kind": "过敏", "text": "主人%s" % a["text"], "advice": "不要提、不要推荐相关的东西"})
    for x in d["preferences"]["dislikes"]:
        items.append({"kind": "忌讳", "text": "主人不喜欢或害怕%s" % x["text"], "advice": "不要拿它开玩笑，聊到时要安抚"})
    emo = d["emotional_state"]
    if emo["streak"] >= 3 or (emo["current"] == "偏低" and emo["streak"] >= 2):
        items.append({"kind": "情绪", "text": "主人最近情绪偏低（最近 5 句里 %d 句低落）" % emo["streak"],
                      "advice": "先关心人，少讲道理，不要强行逗乐"})
    for t in emo["triggers"]:
        items.append({"kind": "敏感话题", "text": "聊到%s时主人情绪低落" % t["topic"], "advice": "不要主动提"})
    st = d["conversation_style"]
    if st["frustration"] >= 2:
        items.append({"kind": "沟通", "text": "主人有 %d 次表示没得到想要的回答" % st["frustration"],
                      "advice": "回答要直接，先给结论"})
    summary = ("有 %d 处需要留意：%s" % (len(items), "、".join(i["kind"] for i in items))) if items \
        else "没有发现需要特别留意的事"
    return dim(summary, min(1, 0.6 + 0.1 * len(items)) if items else 0.3,
               [i["text"] for i in items[:6]], [i["text"] + "，" + i["advice"] for i in items[:6]], items=items)


def dim_fit(ctx, meta, style):
    """主人对现在这个性格的娃娃反应如何：接不接娃娃的问题、亲不亲近、是不是同类。"""
    texts = [t for _, t, _ in ctx["user"]]
    persona = str(meta.get("mbti") or "")
    rate = style["answer_doll_question_rate"]
    aff = sum(1 for t in texts if any(w in t for w in AFFECTION))
    same = next((re.sub(r"[^A-Za-z]", "", m.group(0))[-4:].upper() for t in texts
                 for m in [SELF_MBTI.search(t)] if m), None)
    parts, lines = [], []
    if rate is not None:
        parts.append("娃娃抛出问题后 %d%% 会接话" % round(rate * 100))
        if rate < 0.5:
            lines.append("娃娃用提问结尾时主人常常不接：改成先分享娃娃自己的事，少追问")
        elif rate >= 0.8:
            lines.append("主人愿意接娃娃的问题：可以用一个提问结尾，一次只问一个")
    if aff:
        parts.append("表达过 %d 次亲近" % aff)
    if aff >= 2:
        lines.append("主人喜欢这个性格的娃娃：保持现在的说话风格")
    if same:
        parts.append("主人自己也是 %s" % same)
        lines.append("主人自己也是 %s 型：娃娃可以说「我们有点像」" % same)
    summary = "主人面对%s型娃娃：%s" % (persona, "；".join(parts)) if parts else "聊得还少，看不出主人对这个性格的反应"
    return dim(summary, min(0.7, len(texts) / 10) if parts else 0.1, [], lines,
               doll_mbti=persona, user_mbti=same, answer_question_rate=rate, affection_times=aff)


def dim_digest(ctx):
    """最近一次会话的小结：开场、结尾、聊了什么、情绪如何。"""
    ss = ctx["sessions"]
    if not ss:
        return dim("还没有对话", 0, [], [])
    s = ss[-1]
    u = [text for _ts, role, text in s["msgs"] if role == "user"]
    if not u:
        return dim("最近一次主人没有说话", 0.1, [], [])
    topics = [name for name, ws in TOPICS.items() if any(w in t for t in u for w in ws)]
    gap = None
    if len(ss) >= 2 and s["start"] and ss[-2]["end"] and s["start"] > ss[-2]["end"]:
        gap = round((s["start"] - ss[-2]["end"]) / 3600, 1)
    tone = _tone(sum(_mood(t)[0] for t in u), sum(_mood(t)[1] for t in u))
    summary = "最近一次：主人说了 %d 句，聊了%s，情绪%s" % (len(u), "、".join(topics[:3]) or "日常", tone)
    if gap is not None:
        summary += "；离开%s后回来" % _gap(gap)
    return dim(summary, 0.8, ["开场：" + _one(u[0], 30), "结尾：" + _one(u[-1], 30)], [],
               session_index=len(ss), start=s["start"], end=s["end"], user_messages=len(u),
               assistant_messages=len(s["msgs"]) - len(u), topics=topics[:5], tone=tone,
               opening=_one(u[0], 40), closing=_one(u[-1], 40), gap_hours=gap)


DIMENSIONS = ["identity", "preferences", "interests", "emotional_state", "conversation_style",
              "personality_hints", "relationship", "open_loops", "risks", "persona_fit",
              "session_digest", "llm_insights"]

ABOUT_ORDER = ("risks", "identity", "preferences", "emotional_state", "open_loops", "interests",
               "conversation_style", "relationship", "persona_fit", "personality_hints")


def build_about(d):
    """把各维度里能直接用的句子，按重要程度排成一串给云端大模型的提示词。"""
    lines = []

    def similar(a, b):
        ga = {a[i:i + 2] for i in range(len(a) - 1)}
        gb = {b[i:i + 2] for i in range(len(b) - 1)}
        return len(ga & gb) >= 0.5 * max(1, min(len(ga), len(gb)))

    for key in ABOUT_ORDER:
        for line in (d[key].get("prompt_lines") or [])[:4]:
            if not any(similar(line, x) for x in lines):
                lines.append(line)
    return lines[:14]


def build_moves(d):
    """给娃娃的下一步建议。每条都来自具体依据，不是套话。"""
    moves = []
    emo = d["emotional_state"]
    if emo["current"] == "偏低" or emo["streak"] >= 3:
        moves.append("先关心主人：问问今天是不是很累，听完再聊别的")
    for u in d["open_loops"]["unanswered"][:1]:
        moves.append("先补上上次没回答的问题：%s" % u["question"])
    for p in d["open_loops"]["plans"][:2]:
        moves.append("问问这件事的进展：%s" % p["plan"])
    hot = [t["topic"] for t in d["interests"]["topics"] if t["trend"] == "最近聊得多"]
    if hot:
        moves.append("接着聊主人最近关心的话题：%s" % "、".join(hot[:2]))
    likes = [x["text"] for x in d["preferences"]["likes"][:2]]
    if likes:
        moves.append("围绕主人喜欢的%s，说说娃娃自己的一个小想法" % "、".join(likes))
    if d["relationship"]["visits"] >= 2:
        moves.append("主人是回头来的：提一句上次聊过的事，让主人知道你记得")
    elif d["conversation_style"]["user_messages"] <= 2:
        moves.append("主人刚来：用一个开放式问题了解主人（喜欢什么、今天做了什么）")
    if not moves:
        moves.append("多听少说：先用一句话接住主人说的重点，再自然地问一个问题")
    return moves[:5]


def analyze(events, meta, library=None):
    """规则层主函数：全部原始记录 → 整套分析。不调模型，所以可以每来一批就重算。"""
    ctx = context(events)
    d = {}
    d["identity"] = dim_identity(ctx)
    d["preferences"] = dim_preferences(ctx)
    d["interests"] = dim_interests(ctx)
    d["emotional_state"] = dim_emotion(ctx)
    d["conversation_style"] = dim_style(ctx)
    d["personality_hints"] = dim_tendency(ctx)
    d["relationship"] = dim_relationship(ctx, meta)
    d["open_loops"] = dim_loops(ctx)
    d["risks"] = dim_risks(ctx, d)
    d["persona_fit"] = dim_fit(ctx, meta, d["conversation_style"])
    d["session_digest"] = dim_digest(ctx)
    d["llm_insights"] = dim("板载模型还没读这段记录", 0, [], [])
    ts = [_ets(e) for e in events if _ets(e)]
    user_n = len(ctx["user"])
    stats = {"events": len(events), "user_messages": user_n, "assistant_messages": len(ctx["assistant"]),
             "memories": len(ctx["memories"]), "sessions": len(ctx["sessions"]),
             "days_active": len({t // 86400 for t, _x, _i in ctx["user"] if t}),
             "first_ts": min(ts) if ts else None, "last_ts": max(ts) if ts else None,
             "local_events": sum(1 for e in events if (e.get("data") or {}).get("source") == "board")}
    p, st = d["preferences"], d["conversation_style"]
    rules = {                                            # 旧字段，保留给已经接了 v1 的网页
        "nickname": d["identity"]["nickname"],
        "likes": [x["text"] for x in p["likes"]], "dislikes": [x["text"] for x in p["dislikes"]],
        "allergies": [x["text"] for x in p["allergies"]],
        "facts": [x["text"] for x in p["others"]] + [x["text"] for x in d["identity"]["facts"][:4]
                                                     if x["kind"] not in ("accessories", "user_nickname")],
        "accessories": [x["label"] for x in p["chosen"] if x.get("label") and "、" not in x["label"]],
        "topics": [{"topic": t["topic"], "mentions": t["mentions"]} for t in d["interests"]["topics"]],
        "speech": {"user_messages": user_n, "avg_len": st["avg_len"], "question_ratio": st["question_ratio"],
                   "low_mood_recent": d["emotional_state"]["low_mood_recent"]},
        "tendency": d["personality_hints"]["axes"],
    }
    about = build_about(d)
    moves = build_moves(d)
    words = d["interests"]["words"]
    recall = {"materials": [], "words": [w for w, _n in sorted(words.items(), key=lambda x: -x[1])][:8]}
    if library is not None:
        try:
            recall["materials"] = library.find_materials(words, p["chosen"], meta.get("mbti"), limit=6)
        except Exception:  # noqa
            recall["materials"] = []
    return {"schema": 2, "dimensions": DIMENSIONS, "analyses": d, "stats": stats, "rules": rules,
            "about_lines": about, "about_user": "\n".join(about), "next_moves": moves,
            "persona_advice": moves, "recall": recall}
