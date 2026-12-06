# -*- coding: utf-8 -*-
"""果壳碰碰 · 娃娃的长期记忆仓库。

全部是普通文件，存在板子的 /data/guoke/data 下，断电不丢：

  data/index.json                 所有娃娃的花名册
  data/dolls/<编号>/profile.json  娃娃档案：编号、名字、MBTI、创建时间
  data/dolls/<编号>/turns.jsonl   完整对话流水，一句一行，只追加
  data/dolls/<编号>/memory.json   从对话里提炼出来的「记忆要点」
"""
import json
import os
import random
import threading
import time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉容易看错的 0/O/1/I


def _now():
    return int(time.time())


class Store:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.dolls_dir = os.path.join(self.root, "dolls")
        self.index_path = os.path.join(self.root, "index.json")
        self.lock = threading.RLock()
        os.makedirs(self.dolls_dir, exist_ok=True)
        if not os.path.exists(self.index_path):
            self._write_json(self.index_path, {"dolls": {}})

    # ---------- 底层读写 ----------

    def _write_json(self, path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    @staticmethod
    def _read_json(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _doll_dir(self, doll_id):
        if not doll_id or not all(c in ALPHABET for c in doll_id):
            raise KeyError(doll_id)
        return os.path.join(self.dolls_dir, doll_id)

    # ---------- 娃娃档案 ----------

    def list_dolls(self):
        with self.lock:
            index = self._read_json(self.index_path, {"dolls": {}})
        return sorted(index["dolls"].values(), key=lambda d: d.get("created_at", 0), reverse=True)

    def get_doll(self, doll_id):
        with self.lock:
            index = self._read_json(self.index_path, {"dolls": {}})
            if doll_id not in index["dolls"]:
                return None
            return self._read_json(os.path.join(self._doll_dir(doll_id), "profile.json"), None)

    def create_doll(self, mbti, name=None, maker=None):
        with self.lock:
            index = self._read_json(self.index_path, {"dolls": {}})
            for _ in range(50):
                doll_id = "".join(random.choice(ALPHABET) for _ in range(4))
                if doll_id not in index["dolls"]:
                    break
            else:
                raise RuntimeError("编号用完了")
            profile = {
                "id": doll_id,
                "name": (name or "").strip() or "小果壳",
                "mbti": mbti,
                "maker": (maker or "").strip(),
                "created_at": _now(),
            }
            os.makedirs(self._doll_dir(doll_id), exist_ok=True)
            self._write_json(os.path.join(self._doll_dir(doll_id), "profile.json"), profile)
            index["dolls"][doll_id] = profile
            self._write_json(self.index_path, index)
            return profile

    def update_doll(self, doll_id, **fields):
        with self.lock:
            profile = self.get_doll(doll_id)
            if profile is None:
                return None
            for k in ("name", "mbti", "maker"):
                if k in fields and fields[k]:
                    profile[k] = str(fields[k]).strip()
            self._write_json(os.path.join(self._doll_dir(doll_id), "profile.json"), profile)
            index = self._read_json(self.index_path, {"dolls": {}})
            index["dolls"][doll_id] = profile
            self._write_json(self.index_path, index)
            return profile

    # ---------- 对话流水 ----------

    def _turns_path(self, doll_id):
        return os.path.join(self._doll_dir(doll_id), "turns.jsonl")

    def append_turn(self, doll_id, role, content, session=""):
        """role 是 user 或 assistant。只追加，永不改写。"""
        with self.lock:
            with open(self._turns_path(doll_id), "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": _now(), "s": session, "role": role, "text": content},
                                   ensure_ascii=False) + "\n")

    def turns(self, doll_id, limit=50):
        with self.lock:
            path = self._turns_path(doll_id)
            if not os.path.exists(path):
                return []
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def count_user_turns(self, doll_id):
        with self.lock:
            path = self._turns_path(doll_id)
            if not os.path.exists(path):
                return 0
            n = 0
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if '"role": "user"' in line:
                        n += 1
            return n

    def pairs(self, doll_id, limit=8):
        """把流水整理成 [(主人说, 娃娃答), ...]。"""
        out, pending = [], None
        for t in self.turns(doll_id, limit=limit * 2 + 2):
            if t.get("role") == "user":
                pending = t.get("text", "")
            elif pending is not None:
                out.append((pending, t.get("text", "")))
                pending = None
        return out[-limit:]

    # ---------- 长期记忆 ----------

    def _memory_path(self, doll_id):
        return os.path.join(self._doll_dir(doll_id), "memory.json")

    def memory(self, doll_id):
        with self.lock:
            mem = self._read_json(self._memory_path(doll_id), None)
        return mem or {"notes": [], "updated_at": 0, "digested_turns": 0}

    def save_memory(self, doll_id, notes, digested_turns):
        with self.lock:
            mem = {"notes": list(notes), "updated_at": _now(), "digested_turns": int(digested_turns)}
            self._write_json(self._memory_path(doll_id), mem)
            return mem

    def add_note(self, doll_id, note):
        note = str(note).strip()
        if not note:
            return self.memory(doll_id)
        with self.lock:
            mem = self.memory(doll_id)
            if note not in mem["notes"]:
                mem["notes"].append(note)
            return self.save_memory(doll_id, mem["notes"], mem.get("digested_turns", 0))

    def delete_note(self, doll_id, note):
        with self.lock:
            mem = self.memory(doll_id)
            return self.save_memory(doll_id, [n for n in mem["notes"] if n != note],
                                    mem.get("digested_turns", 0))
