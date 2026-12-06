# 果壳碰碰 · NutShell Bump

果壳碰碰把手机照片变成可以亲手制作的果壳娃娃方案。观众能看到娃娃形象、对应的材料和裁剪尺寸，也能在制作前与角色聊几句。完成后可以保存娃娃和专属链接，下次回来接着聊。

[在线体验](https://www.snapunfold.online/) · [开始定制](https://www.snapunfold.online/create) · [查看图鉴](https://www.snapunfold.online/plaza)

## 应用场景

- **展位体验**。观众可直接和常驻娃娃对话，也可以拍照定制一只自己的娃娃。选好角色和配色后，按备料清单领取果壳、布料、绳材和配件，参考形象图做出成品。
- **手作工坊与体验后回访**。参与者可以先从图鉴找角色和材料灵感，再按手头材料调整搭配。保存并绑定娃娃后，可通过专属链接或二维码回到角色对话，并在收藏页查看作品和定制记录。

## 方案架构

| 环节 | 实现 |
| --- | --- |
| 感知 | React 网页支持摄像头抓拍和相册上传。MediaPipe 在浏览器中检查单人、清晰度、姿态等抓拍条件。阶跃星辰 Step Plan 识别照片里的可见造型和配色，为虚构娃娃推荐角色。 |
| 决策 | 根据推荐角色、照片配色和工坊库存，组装娃娃方案与备料清单，给出件数、长度和裁剪尺寸。参与者可手动换角色、布料和配件，也可先与推荐娃娃对话，再自主选做固定计分的情景测验。 |
| 执行 | Express 接收定制请求，Vercel Queues 异步调度生成。GPT Image 按所选实材参考图和配色出图，工坊可切换为 Nano Banana。Step Plan 按备料清单复核画面的部件与材质，通过后保存为可选版本。 |
| 绑定与续聊 | 选定生成版本后绑定娃娃并生成专属链接与二维码。Step Plan 提供流式角色对话，聊天记录和明确写入的记忆按会话隔离。Turso 保存会话、任务和版本，私有 Vercel Blob 存储照片及作品图。 |

## 成员贡献

| 署名 | 分工与交付 |
| --- | --- |
| 星星 | 团队需求文档中的产品与体验分工，涉及人格设定、文案、视觉方向、路演与现场引导。 |
| `kongleiwork-art` | 仓库的网页开发提交署名，覆盖定制与对话流程、材料图鉴、碰碰广场、部署与测试。 |

以上为需求文档与仓库中的可见署名，其他成员的个人贡献待团队核对后补录。[团队需求文档](https://github.com/kongleiwork-art/guokepengpeng/blob/main/docs/team/%E6%9E%9C%E5%A3%B3%E7%A2%B0%E7%A2%B0-%E7%BD%91%E9%A1%B5%E7%AB%AF%E9%9C%80%E6%B1%82.md) · [提交记录](https://github.com/kongleiwork-art/guokepengpeng/commits/main/)

## 已有基础

赛前搭建了果壳碰碰的基础网页。[赛前版本](https://github.com/kongleiwork-art/guokepengpeng/commit/d14bc28)

## 现场新增

### 材料图鉴

在「图鉴」新增材料页，收录 11 大类、173 个条目，涵盖果壳、种子、布料、绳材、配件和成品参考。可以按类别浏览，也能按编号、名称或用途搜索。比如搜索「带帽橡果」，点开可放大看纹理和参考用法，已接入选材的条目标有「工坊可定制」。[材料图鉴提交](https://github.com/kongleiwork-art/guokepengpeng/commit/20197f8)

### 自由配色选材

定制工坊增加了「森系苔绿」「复古丹宁」等 6 套配色预设，也能按类别或关键词找材料，一只娃娃最多选 8 项。比如套用「复古丹宁」后，可以把藏蓝素布换成酒红素布，再调整果壳和配件。备料清单会同步显示所选色样、件数和裁剪尺寸，生图沿用这份选材。[定制功能提交](https://github.com/kongleiwork-art/guokepengpeng/commit/5f139aa)

### 碰碰广场

首页的「晒娃日记」可以选一只娃娃发动态，也可以加入每周手帐话题。在「碰友匹配」选择自己的娃娃，广场会按 MBTI 推荐同好角色，点「碰一碰」就能收到角色的一句招呼。动态、留言和碰一碰记录保存在当前浏览器，刷新后仍能看到。[广场功能提交](https://github.com/kongleiwork-art/guokepengpeng/commit/5f139aa)

## 测试结果

2026 年 12 月 6 日对网页版本进行复测。[测试代码](https://github.com/kongleiwork-art/guokepengpeng/tree/main/test)

| 测试 | 结果 |
| --- | --- |
| 类型检查与生产构建 | `npm run lint`、`npm run build` 均通过。 |
| 自动化回归 | `npm test` 通过 17 项。覆盖抓拍质检、用料和色样映射、定制入队与幂等、成品材料验收、绑定、会话隔离和断线恢复。模型服务在测试中使用本地替身。 |
| 浏览器复测 | 在本地演示环境发布晒娃动态后，刷新仍能看到。材料图鉴可搜索并打开条目，套用「复古丹宁」配色后备料清单同步更新。展馆的常驻典藏、我的相册和定制记录入口可用。 |
| 正式站冒烟 | 首页和健康检查均返回 HTTP 200，角色接口返回 16 个角色及 4 个常驻角色，能力接口确认照片分析和生图已开启。 |

## 本地运行

使用 Node.js 24 和 npm。

```bash
npm ci
cp .env.example .env
npm run dev
```

在 `.env` 中设置 `CHAT_PROVIDER=mock` 和 `IMAGE_PROVIDER=mock` 可用示例服务演示。本地使用 SQLite 和文件存储。摄像头体验需要 HTTPS 或 localhost。[环境变量示例](https://github.com/kongleiwork-art/guokepengpeng/blob/main/.env.example) · [API 文档](https://github.com/kongleiwork-art/guokepengpeng/blob/main/docs/API.md)

## 硬件部分
