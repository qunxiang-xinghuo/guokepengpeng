# -*- coding: utf-8 -*-
"""果壳碰碰 · 娃娃的大脑。

职责：把「人设 + 长期记忆 + 最近对话」拼成一句提示，交给大模型，拿回回答；
      再把聊过的内容沉淀成「记忆要点」。

大模型是可替换的，由环境变量 GUOKE_LLM 决定：
  bpu    —— 板子上的 BPU 大模型（常驻进程，默认）
  openai —— 任何 OpenAI 兼容接口（GUOKE_OPENAI_BASE / GUOKE_OPENAI_MODEL）
  fake   —— 不用模型，固定回一句。给做网页的同事在自己电脑上联调用
"""
import json
import os
import re
import select
import subprocess
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

# 16 种 MBTI 是固定枚举；具体人设（名字、性格、说话风格、开场白）来自云端，
# 板子不自带副本：sync 下来之后由 set_personas() 填进来。
MBTI_TYPES = ["INTJ", "INTP", "ENTJ", "ENTP", "INFJ", "INFP", "ENFJ", "ENFP",
              "ISTJ", "ISTP", "ESTJ", "ESTP", "ISFJ", "ISFP", "ESFJ", "ESFP"]

# 每组一个主色，只用于界面显示，不是人设数据
_GROUP_COLOR = {"NT": "#4C6EF5", "NF": "#AE3EC9", "SJ": "#2F9E6E", "SP": "#E8894A"}

PERSONAS = {}


def _color_for(mbti):
    return _GROUP_COLOR.get(str(mbti)[:2].upper(), "#AE3EC9")


def set_personas(items):
    """用云端下发的人设刷新板端的「说话方式」表。

    云端字段 → 板端字段：
      mbti → type，name → name，tagline → title，
      materialHint → traits，speechStyle → style，openingLine → opener
    """
    table = {}
    for p in items or []:
        mbti = str(p.get("mbti") or "").upper()
        if not mbti:
            continue
        traits = p.get("materialHint") or p.get("tagline") or ""
        style = p.get("speechStyle") or p.get("tagline") or ""
        table[mbti] = {
            "type": mbti,
            "name": p.get("name") or mbti,
            "title": p.get("tagline") or "",
            "traits": traits,
            "style": style,
            "likes": p.get("visualTrait") or "",
            "quirks": "",
            "opener": p.get("openingLine") or "你来了。",
            "color": p.get("color") or _color_for(mbti),
        }
    PERSONAS.clear()
    PERSONAS.update(table)
    return len(PERSONAS)


def persona_of(mbti):
    """取一个人设；云端还没同步下来时给一个通用兜底，保证离线也能聊。"""
    key = str(mbti or "").upper()
    if key in PERSONAS:
        return PERSONAS[key]
    return {
        "type": key or "INFP", "name": "果子", "title": "还没同步云端人设",
        "traits": "安静好奇", "style": "说话简短", "likes": "", "quirks": "",
        "opener": "你来了。", "color": _color_for(key),
    }

# 板端运行时一次只收一行，提示词里的换行用它连接
JOIN = " ｜ "
MAX_ANSWER_CHARS = 80


def _one_line(text, limit=None):
    """压成一行并截断。"""
    text = re.sub(r"\s+", " ", str(text)).strip()
    if limit and len(text) > limit:
        text = text[:limit]
    return text


def tidy_answer(raw):
    """去掉模型的思考过程，只留它会说出口的话。"""
    text = raw or ""
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    elif "<think>" in text:
        return ""
    text = text.replace("[Assistant] >>>", "").strip()
    # 去掉剧本式旁白：「小橡：xxx」只留 xxx
    m = re.match(r"^[^：:\"]{1,12}[：:]\s*[「\"“]?(.+?)[」\"”]?\s*$", text, re.S)
    if m and not text.endswith("。"):
        text = m.group(1)
    sentences = [s for s in re.split(r"(?<=[。！？!?…])", text) if s.strip()]
    out = "".join(sentences[:2]) if sentences else text
    out = out.strip().strip("「」\"“”")
    if len(out) > MAX_ANSWER_CHARS:
        out = out[:MAX_ANSWER_CHARS].rstrip("，、, ") + "…"
    return out


def build_prompt(persona, doll_name, notes, history, user_msg, speaking=None):
    """生成对话提示。history 是 [(主人说的话, 娃娃的回答), ...]。

    措辞经过板端模型实测：不能出现「扮演」「旁白」「规则」这类词，
    否则模型会把它当成写作任务。要用「你正在和主人聊天」这种直白的说法。

    speaking 是调音层算出来的说话方式（见 tuning.py），排在性格描述之后：
    性格是骨架不动，说话方式随这位主人变。
    """
    parts = [
        "你是一个用果壳和落叶做的小娃娃，名字叫%s，性格%s：%s，说话%s。"
        % (doll_name, persona["type"], persona["traits"], persona["style"]),
    ]
    if speaking:
        parts.append("和这位主人相处时，你的说话方式："
                     + "；".join(_one_line(s, 30) for s in speaking[:5]) + "。")
    if notes:
        parts.append("你记得关于主人的事：" + "；".join(_one_line(n, 40) for n in notes[:12]) + "。")
    else:
        parts.append("今天是主人第一次和你说话。")
    parts.append("你正在和主人聊天。")
    if history:
        parts.append("刚才主人说「%s」，你回答「%s」。" % (
            _one_line(history[-1][0], 60), _one_line(history[-1][1], 60)))
    parts.append("主人说：%s 请以%s的身份直接回答主人，像面对面聊天一样，不超过40字，不要说明自己是模型。"
                 % (_one_line(user_msg, 300), doll_name))
    return JOIN.join(parts)


def build_memory_prompt(notes, dialog):
    """生成「整理记忆」的提示。dialog 是 [(主人说的话, 娃娃的回答), ...]。"""
    known = "；".join(_one_line(n, 40) for n in notes) if notes else "（暂无）"
    body = "。".join("主人说「%s」，我说「%s」" % (_one_line(u, 80), _one_line(a, 80)) for u, a in dialog)
    return (
        "下面是一段娃娃和主人的对话，请提炼出需要长期记住的、关于主人的事实"
        "（名字、喜好、经历、计划、禁忌等），最多6条，每条一行，以 - 开头，不要解释，不要编造。"
        + JOIN + "已经知道的记忆要点：" + known + "。" + JOIN + "新发生的对话：" + body
    )


def parse_notes(text):
    """从模型的回答里取出要点行。"""
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    notes = []
    for line in text.splitlines():
        line = line.strip().lstrip("-*·•").strip()
        line = re.sub(r"^\d+[.、)]\s*", "", line).strip().rstrip("。")
        if 4 <= len(line) <= 40 and line and line not in notes:
            notes.append(line)
    return notes[:6]


def merge_notes(old, new):
    """合并记忆：去掉重复或互相包含的，最多保留 12 条，新的在后。"""
    out = list(old)
    for n in new:
        dup = next((o for o in out if n in o or o in n), None)
        if dup is not None:
            continue
        out.append(n)
    return out[-12:]


class BaseLLM:
    kind = "base"
    ready = False
    error = None

    def start(self):
        return self.ready

    def raw(self, prompt, timeout=120):
        raise NotImplementedError


class BpuLLM(BaseLLM):
    """板端 BPU 模型：一个常驻进程，模型只加载一次。"""
    kind = "bpu"

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.log_path = os.path.join(HERE, "logs", "llm.log")
        self.starts = 0

    def _spawn(self):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        log = open(self.log_path, "ab")
        log.write(("\n===== start %s =====\n" % time.strftime("%F %T")).encode())
        log.flush()
        self.proc = subprocess.Popen(
            ["sh", os.path.join(HERE, "llm.sh")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, bufsize=0)
        self.starts += 1

    def _read(self, seconds):
        """读到没数据为止。必须用增量解码：一个中文字可能被切在两块中间，
        逐块解码会在接缝处产生乱码。"""
        import codecs
        end = time.time() + seconds
        out = ""
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            left = end - time.time()
            if left <= 0:
                break
            hit, _, _ = select.select([self.proc.stdout], [], [], left)
            if not hit:
                break
            chunk = os.read(self.proc.stdout.fileno(), 4096)
            if not chunk:
                break
            out += decoder.decode(chunk)
            end = time.time() + 0.8
        return out + decoder.decode(b"", True)

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, wait=25):
        with self.lock:
            return self._start_locked(wait)

    def _start_locked(self, wait):
        if self._alive() and self.ready:
            return True
        self.ready = False
        self.error = None
        try:
            self._spawn()
        except Exception as e:  # noqa
            self.error = "无法启动模型进程: %s" % e
            return False
        boot = self._read(wait)
        if "xlm init success" in boot or "请输入你的问题" in boot:
            self.ready = True
            return True
        if not self._alive():
            self.error = "模型进程启动后退出，见 logs/llm.log"
        else:
            self.ready = True  # 标志没等到但进程还活着，按可用处理
        return self.ready

    def raw(self, prompt, timeout=120):
        with self.lock:
            if not self._start_locked(20):
                raise RuntimeError(self.error or "模型未就绪")
            self.proc.stdin.write(b"reset\n")   # 每次都带上完整上下文，先清掉上一次的缓存
            self.proc.stdin.flush()
            self._read(1.5)
            began = time.time()
            self.proc.stdin.write((prompt.replace("\n", JOIN) + "\n").encode())
            self.proc.stdin.flush()
            text = ""
            while "Performance prefill" not in text:
                left = timeout - (time.time() - began)
                if left <= 0:
                    self.proc.kill()
                    self.ready = False
                    raise RuntimeError("模型回答超时")
                if not self._alive():
                    self.ready = False
                    raise RuntimeError("模型进程中途退出，见 logs/llm.log")
                text += self._read(min(3, left))
            m = re.search(r"\[Assistant\] >>> (.*?)Performance prefill", text, re.S)
            return m.group(1) if m else ""


class OpenAILLM(BaseLLM):
    """OpenAI 兼容接口（换成更强的模型时用）。"""
    kind = "openai"

    def __init__(self):
        self.base = os.environ.get("GUOKE_OPENAI_BASE", "http://127.0.0.1:8000/v1").rstrip("/")
        self.model = os.environ.get("GUOKE_OPENAI_MODEL", "default")
        self.key = os.environ.get("GUOKE_OPENAI_KEY", "")

    def start(self):
        self.ready = True
        return True

    def raw(self, prompt, timeout=120):
        req = urllib.request.Request(
            self.base + "/chat/completions",
            data=json.dumps({"model": self.model, "temperature": 0.7, "max_tokens": 200,
                             "messages": [{"role": "user", "content": prompt}]}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     **({"Authorization": "Bearer " + self.key} if self.key else {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            msg = json.load(r)["choices"][0]["message"]
        return (msg.get("reasoning_content") or "") + "</think>\n" + (msg.get("content") or "")


class FakeLLM(BaseLLM):
    """不用模型：给网页联调用。"""
    kind = "fake"

    def start(self):
        self.ready = True
        return True

    def raw(self, prompt, timeout=120):
        if "请提炼出" in prompt:
            # 联调用的「模型」：把提示词里主人说过的话原样挑出来当要点，模拟「有原文依据」的输出
            saids = re.findall(r"主人说「([^」]{4,60})」", prompt.split("新发生的对话：", 1)[-1])
            if saids:
                return chr(10).join("- " + s for s in reversed(saids[:4]))
            return "</think>\n- 主人正在测试网页\n"
        return "</think>\n（这是联调用的固定回答，板子上会换成真正的娃娃回答。）"


def make_llm():
    kind = os.environ.get("GUOKE_LLM", "bpu")
    return {"bpu": BpuLLM, "openai": OpenAILLM, "fake": FakeLLM}.get(kind, BpuLLM)()
