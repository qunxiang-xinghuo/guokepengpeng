# -*- coding: utf-8 -*-
"""健康检查：python3 health.py [端口]"""
import json
import os
import sys
import urllib.request

port = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GUOKE_PORT", "8080")


def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%s%s" % (port, path), timeout=8) as r:
        return json.load(r)


try:
    h = get("/api/health")
except Exception as e:
    print("网页服务: 连不上 (%s)" % e)
    sys.exit(1)
llm = h["llm"]
lib = h.get("library") or {}
print("网页服务: 正常，已运行 %d 秒，已有 %d 个娃娃" % (h["uptime_s"], h["dolls"]))
print("云端记忆: 已存 %d 个云端娃娃的 %d 条记录（板子上的库：%d 种人设、%d 种材料）" % (
    h.get("cloud_dolls", 0), h.get("cloud_events", 0), lib.get("personas", 0), lib.get("materials", 0)))
link = h.get("cloud_link")
if link:
    comp = link.get("complete")
    print("云端同步: %s，拉取 %d 次，收到 %d 条记录，回传 %d 次（规则层 %d 次 + 含模型层 %d 次）" % (
        link["state"], link["pulls"], link.get("events", 0), link["pushes"],
        link.get("rule_pushes", 0), link.get("full_pushes", 0)))
    if comp is None:
        print("          对账: 云端没有报 total，无法核对完整性")
    else:
        print("          对账: %s（云端 %s 条，板子 %s 条）" % (
            "完整" if comp else "不完整，会自动从头补齐", link.get("cloud_total"), link.get("board_total")))
    if link.get("error"):
        print("          错误: %s" % link["error"])
else:
    print("云端同步: 未配置（没有设置 GUOKE_CLOUD_URL）")
try:
    for d in get("/api/sync/status").get("dolls", []):
        print("          %s：存了 %d 条，分析到第 %d 条（v%d，模型层读了 %d 次）%s" % (
            d.get("name") or d["id"], d["events"], d["analyzed_events"], d["version"],
            d.get("llm_version") or 0, "，模型层还没读" if d.get("llm_stale") else ""))
except Exception:
    pass
print("大模型  : %s，%s" % (llm["kind"], "已就绪" if llm["ready"] else "还没就绪（首次加载要十几秒）"))
if llm.get("error"):
    print("          错误: %s" % llm["error"])
