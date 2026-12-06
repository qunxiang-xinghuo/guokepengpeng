# -*- coding: utf-8 -*-
"""果壳碰碰 · 板子自己的「库」：拿着分析结果，去库里找合适的信息。

板子不自带人设和材料的副本——它们都在云端（16 种人设、11 大类 173 条材料），
板子通过 /api/sync/pull 拿到参考数据后缓存在 data/reference.json，
这样线上改了人设或材料，板子下次同步就跟着变，不会出现两份数据各说各话。

这个模块负责三件事：
  1. find_materials      主人聊过什么、喜欢什么、给娃娃用过什么 → 找出库里相关的材料
  2. find_memories       主人现在这句话 → 找出以前说过的相关的话
  3. build_board_profile 把「人设 + 记忆 + 分析结论 + 找到的材料」合成这个娃娃在板子上的档案
"""
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MATERIAL_BASE = os.path.join(HERE, "materials")


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


class Library:
    """人设 + 材料库。数据来源是云端，本地只留一份缓存。"""

    def __init__(self, base=None, cache_path=None):
        self.base = base or MATERIAL_BASE
        self.cache_path = cache_path
        self.personas = []
        self.accessories = []
        self.source = "empty"
        self.updated_at = 0
        self._reindex()
        self.load_cache()

    # ----- 数据来源 -----

    def load_cache(self):
        """读本地缓存（上次从云端拿到的参考数据）。"""
        if not self.cache_path:
            return False
        data = _load(self.cache_path)
        if not isinstance(data, dict):
            return False
        personas = data.get("personas")
        materials = data.get("materials")
        if not isinstance(personas, list) or not isinstance(materials, list):
            return False
        self.personas = personas
        self.accessories = materials
        self.source = data.get("source", "cache")
        self.updated_at = int(data.get("updated_at") or 0)
        self._reindex()
        return True

    def apply_cloud(self, personas, materials, source="cloud"):
        """用云端下发的参考数据刷新本地库。"""
        if isinstance(personas, list):
            self.personas = personas
        if isinstance(materials, list):
            self.accessories = materials
        self.source = source
        self.updated_at = int(time.time())
        self._reindex()
        self.save_cache()
        return True

    def save_cache(self):
        if not self.cache_path:
            return False
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"personas": self.personas, "materials": self.accessories,
                           "source": self.source, "updated_at": self.updated_at},
                          f, ensure_ascii=False)
            os.replace(tmp, self.cache_path)
            return True
        except Exception:
            return False

    def _reindex(self):
        self.by_mbti = {str(p.get("mbti", "")).upper(): p for p in self.personas if p.get("mbti")}
        self.by_id = {a["id"]: a for a in self.accessories if a.get("id")}
        self.persona_by_id = {p["id"]: p for p in self.personas if p.get("id")}

    def stats(self):
        return {"personas": len(self.personas), "materials": len(self.accessories),
                "source": self.source, "updated_at": self.updated_at}

    # ----- 检索 -----

    def find_materials(self, user_words=None, chosen=(), mbti=None, limit=6):
        """user_words 是 {词: 次数}；chosen 是主人给娃娃用过的材料 [{id?, label}]。"""
        words = [(w, n) for w, n in sorted((user_words or {}).items(), key=lambda x: -x[1])
                 if len(w) >= 2][:40]
        scored = {}

        def hit(aid, score, reason):
            s = scored.setdefault(aid, {"score": 0, "reasons": []})
            s["score"] += score
            if reason not in s["reasons"]:
                s["reasons"].append(reason)

        for a in self.accessories:
            text = " ".join(str(a.get(k, "")) for k in ("label", "material", "visualHint", "categoryLabel"))
            for w, n in words:
                if w in text:
                    hit(a["id"], 2 + min(n, 20), "主人聊到过「%s」%d 次" % (w, n))
        for c in chosen or []:
            label = str(c.get("label") or "").strip()
            cand = []
            if c.get("id") in self.by_id:
                cand = [self.by_id[c["id"]]]
            elif len(label) >= 2:
                cand = [a for a in self.accessories if label in a.get("label", "") or a.get("label", "") in label]
            for a in cand[:3]:
                hit(a["id"], 10, "主人给娃娃用过「%s」" % a.get("label", ""))
        p = self.by_mbti.get(str(mbti or "").upper())
        if p:
            for mid in (p.get("recommendedMaterials") or [])[:4]:
                if mid in self.by_id:
                    hit(mid, 1, "%s 性格的娃娃常用材料" % p["mbti"])
        out = []
        for aid, s in sorted(scored.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:limit]:
            a = self.by_id[aid]
            out.append({"id": aid, "label": a.get("label", ""), "category": a.get("categoryLabel", ""),
                        "image": a.get("referenceImageUrl", ""), "visual": a.get("visualHint", ""),
                        "reason": "；".join(s["reasons"][:2]), "score": s["score"]})
        return out


def _grams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)}


def find_memories(events, query, k=3):
    """拿现在这句话，在主人以前说过的话里找相关的。"""
    q = str(query or "").strip()
    if len(q) < 2:
        return []
    qg = _grams(q)
    out, last = [], None
    for e in events:
        if e.get("type") == "chat" and e.get("role") == "user" and e.get("text"):
            last = e
    for e in events:
        if e.get("type") != "chat" or e.get("role") != "user" or e is last or not e.get("text"):
            continue
        text = str(e["text"])
        if text.strip() == q:
            continue
        shared = qg & _grams(text)
        if len(shared) >= 2 and len(shared) / max(1, len(qg)) >= 0.25:
            out.append({"ts": e.get("ts"), "text": text[:60], "score": round(len(shared) / max(1, len(qg)), 2)})
    out.sort(key=lambda m: (-m["score"], -(m["ts"] or 0)))
    return out[:k]


def build_board_profile(meta, a, library):
    """把云端娃娃「集成」到板子上：人设 + 记忆 + 分析结论 + 相关材料。"""
    d = (a or {}).get("analyses") or {}
    notes = []

    def add(s):
        s = re.sub(r"\s+", " ", str(s or "")).strip()[:60]
        if s and not any(s in x or x in s for x in notes):
            notes.append(s)

    for line in (a or {}).get("about_lines") or []:
        add(line)
    for line in d.get("llm_insights", {}).get("evidence") or []:
        add("主人说过：" + str(line).strip("「」"))
    return {
        "doll_id": meta.get("id", ""), "name": meta.get("name", ""), "mbti": meta.get("mbti", ""),
        "alias": meta.get("alias", ""), "notes": notes[:12],
        "materials": ((a or {}).get("recall") or {}).get("materials") or [],
        "next_moves": (a or {}).get("next_moves") or [],
        "about_user": (a or {}).get("about_user", ""),
        "analysis_version": (a or {}).get("version", 0),
        "source": "cloud", "updated_at": (a or {}).get("analyzed_at", 0),
    }
