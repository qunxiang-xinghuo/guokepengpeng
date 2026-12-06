# 板端对接：RDK S100 ↔ 云端

果壳碰碰的分工：**云端接待访客，板子负责「记住 + 分析」。**

云端照常做拍照定制、生图、聊天、图鉴、广场；板子（现场的 RDK S100）做四件事：

1. **全量收下**云端发生的每一条记录（对话、记忆、选材、娃娃），原样存到板子上，断电不丢；
2. **实时分析**：每来一批新记录立刻用规则重算 12 个维度（毫秒级），板载大模型随后再补一遍要点；
3. **集成到板子**：把「人设 + 记忆 + 分析结论 + 找到的相关材料」合成这个娃娃在板子上的档案，板子自己也能带着这份认识和人聊；
4. **回传云端**：把整套分析包推给云端，供云端大模型使用。

---

## 一、为什么是板子主动连云端

云服务器在公网，板子在演示现场的路由器后面，**云端找不到板子**；但板子可以主动找云端。
所以同步由板子发起，两条线各干各的：

| 线程 | 做什么 | 频率 |
| --- | --- | --- |
| 拉取 | `GET /api/sync/pull` 拿新记录 → 入库 → 立刻重算规则层 | 一直在拉，没新数据就 1 秒后再来 |
| 回传 | 规则层一算完就推一次（`stage=rules`）；板载模型读完再推一次（`stage=full`） | 有变化就推，失败自动重试（最多 8 次） |

---

## 二、云端接口

### `GET /api/sync/pull`

板子拉取增量事件。查询参数：`device_id`（必填）、`cursor`（上次收到的 seq）、`limit`（默认 500）。

```jsonc
{
  "data": {
    "deviceId": "rdk-s100-01",
    "cursor": 128,          // 板子下次带上这个数
    "total": 128,           // 云端事件总数，板子用它对账
    "more": false,          // 还有没有没拉完的
    "fromStart": false,     // true 表示 cursor 超界，云端从头重发
    "serverTime": "2026-12-06T08:44:15.728Z",
    "events": [             // 扁平的事件流，按 seq 递增
      { "seq": 5, "id": "msg_xxx", "type": "chat", "dollId": "demo-walnut",
        "sessionId": "sess_xxx", "ts": "...", "role": "user", "text": "你好呀，我叫小林" },
      { "seq": 6, "id": "mem_xxx", "type": "memory", "dollId": "demo-walnut", "text": "用户称呼" },
      { "seq": 7, "id": "demo-walnut", "type": "doll", "dollId": "demo-walnut",
        "name": "蜜桃胡桃", "personaId": "persona_infp" }
    ],
    "personas": [ /* 16 种人设，板子不自带副本 */ ],
    "materials": [ /* 材料库，板子不自带副本 */ ]
  }
}
```

事件流由数据库触发器自动产生（`messages` / `memories` / `dolls` 插入即写入 `board_sync_events`），
业务代码不用改，新增的记录下一次拉取就会到板子上。

**板子不自带人设和材料**：每次拉取都带上 `personas` 和 `materials`，板子覆盖本地缓存
（`data/reference.json`）。线上改了人设或材料，板子下次同步就跟着变，不会出现两份数据各说各话。

### `POST /api/sync/analysis`

板子回传分析包。

```jsonc
{
  "deviceId": "rdk-s100-01",
  "dollId": "demo-walnut",
  "version": 3,             // 递增；比已存版本旧会被拒绝（409 STALE_ANALYSIS_VERSION）
  "stage": "rules",         // rules = 规则层（实时）；full = 含板载模型要点
  "sourceEvents": 3,
  "analysis": { /* 完整分析包：12 个维度 + about_user + next_moves + recall */ }
}
```

### `GET /api/sync/analysis`

读回板端回传的分析包。`?doll_id=xxx` 取某只娃娃，`?device_id=xxx` 取某台设备，不带参数取最近 100 份。

### 鉴权

设置 `BOARD_SYNC_TOKEN` 后，板子必须带 `X-Board-Token`（或 `Authorization: Bearer`）。
不设置则不鉴权，仅用于本地演示。

---

## 三、板端接口（云端按需调用板子）

| 接口 | 用途 | 说明 |
| --- | --- | --- |
| `GET /v1/capabilities` | 板端能力清单 | 云端据此判断哪些事能在现场做 |
| `POST /v1/analyze` | 按需要一份分析包 | 传 `{"dollId": "..."}`，返回完整分析包 |
| `POST /v1/generate` | 板端生图 | **S100 没有扩散模型，返回 501**；生图在云端（GPT Image / Nano Banana） |

云端侧的调用实现在 `server/providers/rdkAdapter.ts`：
`RdkAnalysisProvider` 是真实可用的，`RdkImageProvider` 保留完整契约但会如实报错，不做静默回退。

环境变量：

```bash
RDK_ANALYSIS_ENDPOINT=http://192.168.127.10:8080   # 板端地址
RDK_IMAGE_ENDPOINT=http://192.168.127.10:8080      # 同上；板端无生图能力时留空
RDK_DEVICE_ID=rdk-s100-01
BOARD_SYNC_TOKEN=                                   # 与板端 GUOKE_CLOUD_TOKEN 一致
```

---

## 四、板端跑起来

板子是 RDK S100 出厂测试固件（OHOS / toybox），不是 Ubuntu：

- Python 解释器在 `/data/local/release/bin/python3`（3.12），需要 `LD_LIBRARY_PATH=/data/local/release/lib:/data/local/release/lib64`；
- 根分区只读，可写目录是 `/data`；
- 交付目录按官方规范放 `/data/local/tmp/<队名>/`。

```bash
# 板端
cd /data/local/tmp/guoke-board
cp cloud.env.example cloud.env   # 填 GUOKE_CLOUD_URL
sh run_demo.sh                   # 部署并启动（可重复执行）
sh run_demo.sh status
```

`cloud.env`：

```bash
GUOKE_CLOUD_URL=http://192.168.127.100:9310   # 板子主动连云端
GUOKE_CLOUD_TOKEN=
GUOKE_DEVICE_ID=rdk-s100-01
```

板端数据都在 `data/` 里：云端原始记录（`data/cloud/<娃娃编号>/events.jsonl`）、
分析结果（`analysis.json`）、集成档案（`board_profile.json`）、同步游标（`cursor.json`）、参考数据缓存（`reference.json`）。
**断电不丢，重启后接着拉。**

---

## 五、12 个分析维度

| 维度 | 看什么 |
| --- | --- |
| `identity` | 主人怎么称呼、叫什么 |
| `preferences` | 喜欢什么、讨厌什么、过敏、禁忌 |
| `interests` | 常聊的话题、颜色、词频 |
| `emotional_state` | 最近心情、情绪走向、触发点 |
| `conversation_style` | 句子长短、提问比例、称呼习惯 |
| `personality_hints` | 从说话方式看出的性格倾向（只作参考） |
| `relationship` | 关系亲疏、互动节奏 |
| `open_loops` | 没聊完的话题、答应过的事 |
| `risks` | 需要小心的点（过敏、情绪低落） |
| `persona_fit` | 和这个人设合不合适 |
| `session_digest` | 这一段的总结 |
| `llm_insights` | 板载模型补充的要点（带原文依据过滤） |

每个维度都有 `summary` / `confidence` / `evidence` / `prompt_lines`，
可以直接当提示词喂给云端大模型。`about_user` 是按重要度排好、去重后的提示词（风险排在最前）。

---

## 六、现场注意

- 板子重启后运行时 IP 会丢：`ip link set eth1 up; ip addr add 192.168.127.10/24 dev eth1`，
  然后重启服务。板子上 `boot.sh` 就是干这个的（串口 COM7，921600 波特率）。
- **网线接的是 eth1**，不是 eth0；两个网口不要配同网段 IP，否则回包走错口、ping 不通。
- 板子上没有 `scp` / `sftp-server`，传文件用 `ssh "cat > 目标" < 本地文件`。
- 板载大模型（DeepSeek-R1-Distill-Qwen-1.5B）第一次加载要十几秒，之后常驻。
