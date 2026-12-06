# -*- coding: utf-8 -*-
"""16 型线材人格色卡 —— 板端视觉识别用。

现场工位上的 16 种线材，每一种颜色对应一种 MBTI 性格。
机械臂上的 D435i 摄像头拍到线材后，板子按这张表判断它属于哪只娃娃。

识别思路：每种线材有一个参考色（取自色卡），摄像头取线材区域的中位色，
再和 16 个参考色比距离：色相距离（环形）+ 饱和度差 + 明度差，加权取最近的那个。
色相接近的（奶油黄 / 向日葵黄）主要靠饱和度区分，现场还需实物核对。

识别结果和置信度会写进板端的记录里，也跟着分析包一起回传云端。
"""
import colorsys
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# no, MBTI, 颜色名, 性格关键词, 参考色 RGB
PERSONALITY_COLORS = [
    {"no": 1,  "type": "INTJ", "name": "炭黑",     "trait": "策略规划", "rgb": (38, 38, 40)},
    {"no": 2,  "type": "INFJ", "name": "冰薄荷青", "trait": "洞察共情", "rgb": (168, 222, 205)},
    {"no": 3,  "type": "ESTJ", "name": "杏仁米",   "trait": "组织执行", "rgb": (233, 214, 180)},
    {"no": 4,  "type": "ISTJ", "name": "岩灰",     "trait": "细致守序", "rgb": (128, 130, 132)},
    {"no": 5,  "type": "ISFJ", "name": "象牙白",   "trait": "默默守护", "rgb": (247, 243, 232)},
    {"no": 6,  "type": "ENFJ", "name": "奶油黄",   "trait": "温暖鼓舞", "rgb": (245, 225, 165)},
    {"no": 7,  "type": "ESFP", "name": "蜜橘橙",   "trait": "即兴表达", "rgb": (240, 150, 60)},
    {"no": 8,  "type": "ISFP", "name": "灰藕粉",   "trait": "感受与审美", "rgb": (214, 196, 198)},
    {"no": 9,  "type": "ESFJ", "name": "浅樱粉",   "trait": "亲切周到", "rgb": (247, 190, 203)},
    {"no": 10, "type": "INTP", "name": "云朵白",   "trait": "好奇推演", "rgb": (243, 242, 238)},
    {"no": 11, "type": "INFP", "name": "丁香紫",   "trait": "想象与理想", "rgb": (176, 140, 205)},
    {"no": 12, "type": "ENFP", "name": "向日葵黄", "trait": "热情探索", "rgb": (240, 200, 60)},
    {"no": 13, "type": "ESTP", "name": "焦糖棕",   "trait": "动手应变", "rgb": (140, 95, 50)},
    {"no": 14, "type": "ENTP", "name": "青柠绿",   "trait": "联想与创意", "rgb": (150, 205, 80)},
    {"no": 15, "type": "ENTJ", "name": "山莓红",   "trait": "果断带领", "rgb": (190, 35, 55)},
    {"no": 16, "type": "ISTP", "name": "浅天蓝",   "trait": "冷静拆解", "rgb": (140, 185, 225)},
]

BY_TYPE = {c["type"]: c for c in PERSONALITY_COLORS}
BY_NO = {c["no"]: c for c in PERSONALITY_COLORS}

NEUTRAL_S = 0.16          # 饱和度低于这个算「无彩色」（黑白灰那一族）
MAX_DISTANCE = 0.45      # 超过这个距离就不认了


def to_hsv(r, g, b):
    """RGB(0-255) → (H 0-179, S 0-1, V 0-1)。"""
    return colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)


def _hue_distance(h1, h2):
    d = abs(h1 - h2) % 1.0
    return min(d, 1.0 - d)


def _distance(hsv1, hsv2):
    """色相 + 饱和度 + 明度的加权距离。无彩色之间不比色相。"""
    h1, s1, v1 = hsv1
    h2, s2, v2 = hsv2
    if s1 < NEUTRAL_S and s2 < NEUTRAL_S:
        hd = 0.0
    else:
        hd = _hue_distance(h1, h2)
    return hd * 1.0 + abs(s1 - s2) * 1.2 + abs(v1 - v2) * 0.6


def match_rgb(r, g, b, threshold=MAX_DISTANCE):
    """给一个 RGB，返回最接近的线材人格和置信度（0-1）。认不出就 type=None。"""
    hsv = to_hsv(r, g, b)
    best, best_d = None, None
    for c in PERSONALITY_COLORS:
        d = _distance(hsv, to_hsv(*c["rgb"]))
        if best_d is None or d < best_d:
            best, best_d = c, d
    if best is None or best_d > threshold:
        return {"type": None, "name": None, "no": None, "confidence": 0.0,
                "rgb": [r, g, b],
                "hsv": [int(round(hsv[0] * 179)), int(round(hsv[1] * 255)), int(round(hsv[2] * 255))]}
    conf = max(0.0, min(1.0, 1.0 - best_d / threshold))
    return {"type": best["type"], "name": best["name"], "no": best["no"],
            "trait": best["trait"], "confidence": round(conf, 2), "rgb": [r, g, b],
            "hsv": [int(round(hsv[0] * 179)), int(round(hsv[1] * 255)), int(round(hsv[2] * 255))]}


def match_median(pixels):
    """从一堆像素里取中位色再匹配。pixels 是 [(r,g,b), ...]。"""
    if not pixels:
        return {"type": None, "name": None, "confidence": 0.0}
    px = list(pixels)
    n = len(px)
    med = tuple(sorted(p[i] for p in px)[n // 2] for i in range(3))
    return match_rgb(*med)


def load_color_map(path=None):
    """把色卡导出成 JSON，便于前端或设备端读取。"""
    path = path or os.path.join(HERE, "personality_colors.json")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump([dict(c, rgb=list(c["rgb"])) for c in PERSONALITY_COLORS],
                      f, ensure_ascii=False, indent=1)
    except Exception:
        return False
    return True


if __name__ == "__main__":
    load_color_map()
    print("16 型线材人格色卡：")
    for c in PERSONALITY_COLORS:
        print("  %02d %-5s %-8s %s  rgb%s" % (c["no"], c["type"], c["name"], c["trait"], c["rgb"]))
