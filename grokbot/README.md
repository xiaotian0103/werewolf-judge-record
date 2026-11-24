# Grok Bot 视频工作流 + 多模型分工方案

目标：Grok Bot 只当「制片人」——拆任务、派活、验收、跟你汇报；写稿、写代码、调研、审片这些吃额度的活，
分给 GPT（Codex CLI）、Claude（Claude Code）、Gemini（Gemini CLI）用各自的订阅额度去做。

本目录三样东西：

| 文件 | 用途 |
|---|---|
| `README.md`（本文） | 方案：分工、流程、落地步骤、风险 |
| `给GrokBot的指令.md` | 四段可以直接复制粘贴给 Bot 的话 |
| `ai-dispatch/dispatch.py` | 派活脚本：任务编号、自动换模型兜底、跑完叫醒 Bot |

## 0. 先说清楚：这份方案的依据

**那条抖音视频（Keith今日休息吗《GrokBot视频工作流大公开》）我没能看到内容。**
链接能解析到视频页，但抖音对非 App 客户端只返回空壳页面，标题、文案、字幕、画面都拿不到。
所以下面的流程不是照着那条视频写的，而是根据同主题的公开资料整理的（见文末「资料来源」），
其中多数是社区教程和个人实测，不是 xAI 官方文档。

要让方案和视频对齐，把下面任意一样发给我，我来改：视频的文案/字幕、关键画面截图，或者你自己记下的要点。

另外两点也是推断，落地时请 Bot 当场验证：

- 「所有 Bot 共用同一台账号级云电脑」来自第三方指南。如果属实，三家 CLI **装一次、登录一次，所有 Bot 都能用**；
  每个 Bot 只需要再收到一段「派活规则」。验证方法：让第二个 Bot 跑 `which codex claude gemini`。
- Gemini 的接法社区说法不一（有人用 Gemini CLI，有人用 Antigravity CLI），只找到一条未经证实的帖子。
  先按 Gemini CLI 试，不通就把 `config.json` 里 gemini 那一行换成实际能用的命令，脚本其余部分不用动。

## 1. 分工原则

| 谁 | 干什么 | 为什么 |
|---|---|---|
| **Grok Bot** | 接需求、拆任务、派活、验收结果、向你汇报、等你审批；X 平台的数据和选题雷达 | 调度本身消耗很少；X 原生数据是它的主场 |
| **GPT（Codex）** | 写动画代码、渲染脚本、批量改文件、跑测试 | 长编码任务 |
| **Claude** | 口播稿、分镜表；代码的第二顺位 | 长文写作和结构化 |
| **Gemini** | 资料调研和事实核查、看联系表审片、发布文案 | 长上下文和看图 |
| **脚本（不花任何额度）** | 配音、逐帧渲染、混音、字幕、抽帧 | 固定的活写成脚本，Bot 只看一行结果 |

两条硬规则：

1. **审片的模型不能是做片的模型。** 派审片任务时用 `--exclude` 排除写代码的那一家，让没参与过的模型来挑毛病。
2. **任何一家额度用完，自动换下一家。** 这是 `dispatch.py` 做的事，Bot 不用管，也不用因此停工。

「谁擅长什么」是起步配置，不是定论。跑一两周后用 `dispatch.py usage` 看各家实际完成了多少，再改 `config.json` 的 `routes`。

## 2. 视频生产流程（一条片 9 步）

做法是「代码渲染」路线：让模型像写网页一样写动画，用无头浏览器逐帧截图，再用 ffmpeg 合成。
不买生视频模型，不进剪辑软件，同一份代码渲两遍结果一样。

| # | 步骤 | 谁做 | 派活类型 | 产物 | 停下等你？ |
|---|---|---|---|---|---|
| 1 | 选题：X 上过去 24 小时高互动视频帖，拆前 3 秒的形式和评论区争议点 | Grok Bot | — | 3 个选题 + 反常识开头 | **是，你挑一个** |
| 2 | 调研与事实核查 | Gemini | `research` | 事实清单，每条带出处；查不到的标「待核」 | 否 |
| 3 | 口播稿（竖屏 30–60 秒，第一句是钩子） | Claude | `script` | `口播.md` | **是** |
| 4 | 分镜表：段落起止时间、口播、画面、动效；开头写「事实边界」 | Claude | `script` | `分镜.md` | 否 |
| 5 | 关键帧 A/B/C 三个画风方向（只渲静帧，不渲整片） | GPT | `code` | 3 组静帧 PNG | **是，选定之前不渲整片** |
| 6 | 配音 + 词级时间戳（配音是动画的时钟） | 脚本 | — | `voice.mp3`、`timing.json` | 否 |
| 7 | 动画代码 `index.html`，实现 `window.seek(t)`；逐帧截图渲染；混音、字幕、合成 | GPT 写代码，脚本渲染 | `code` | `final.mp4` | 否 |
| 8 | 审片：每 0.5 秒抽一帧拼成联系表，连同响度报告和原始分镜交给**没参与制作的模型** | Gemini | `review` + `--exclude codex` | 问题清单（带时间码和优先级）+ 打分 | 有「阻断发布」项就回第 7 步 |
| 9 | 发布包：各平台标题、文案、封面（9:16 和 3:4）、AI 生成声明 | Gemini | `copy` | `发布包/` | **是，发布永远由你来按** |

第 5、7、8 步的硬约束（写进给 GPT 的任务说明里）：

- 动效只用 Canvas 2D 或 WebGL 纯函数，只读传入的 `t`，不读系统时钟，不用 CSS 动画。
- 粒子、背景扰动用固定随机种子，保证重渲结果一致。
- 1080×1920、30fps。字幕锁在 y 1400–1520，关键图表底边不超过 y 1388。
- 画面里的命令、数据必须能对上第 2 步的事实清单；不是真实界面的标「示意画面」。
- 母带响度 -14 LUFS（±0.5），真峰值不超过 -1.5 dBTP。

机器能查响度、查字幕越界、查错别字，**查不了配音的情绪对不对**。成片你自己完整听一遍再发。

第 6、7 步的现成脚本（TTS 词级时间戳、`render.py`、`mix.sh`、`make_ass.py`、联系表）在社区教程的配套代码里，
见文末来源第 1 条，依赖 uv、ffmpeg、Noto Sans CJK 字体。里面附带的音效库有一部分查不到授权来源，商用前自己核对。

## 3. 多模型怎么接（一次性）

顺序如下，每一步对应 `给GrokBot的指令.md` 里的一段话：

1. **装三家 CLI 并登录**（指令 1）。Bot 在云电脑上安装，到登录那一步请你「接手」（Computer → Take over），
   你自己在云电脑的浏览器里输账号密码和验证码，完成后交还。**密码和验证码不要发在聊天里。**
2. **装派活脚本并体检**（指令 1 后半段）。`dispatch.py doctor --ping` 会真的给三家各发一句话，
   三个 ✓ 才算接通。
3. **建一个 Webhook 触发的 Routine**（指令 2）。外包的活跑完后叫醒 Bot 来验收——否则 Bot 派完活就休眠了，
   活干完没人知道。
4. **把派活规则发给每一个 Bot**（指令 3），或者写进每个 Bot 的 Profile。
5. **把视频流程存成 Skill**（指令 4），发给负责做视频的 Bot。

### 派活脚本怎么用

```bash
D=~/tools/ai-dispatch/dispatch.py

python3 $D run --kind code --owner 制片 --title "关键帧ABC" --prompt-file 任务.md --cwd ~/video/ep01
# 立刻返回任务编号，例如 T0007；活在后台跑，Bot 这一轮对话结束也不受影响

python3 $D status T0007      # 状态，以及每一家试过的结果
python3 $D result T0007      # 结果正文
python3 $D pending --owner 制片   # 已跑完但还没汇报的任务
python3 $D ack T0007 --owner 制片 # 验收并汇报之后标记
python3 $D cancel T0007
python3 $D usage             # 各家各完成了多少——看额度是不是真的分出去了
python3 $D doctor --ping     # 三家装没装、登没登录
```

- `--kind` 决定先找谁：`code`、`script`、`research`、`review`、`copy`，顺序在 `config.json` 的 `routes` 里。
- `--to claude` 指定先用哪家；`--exclude codex` 排除某一家。
- 一家返回额度用完、限流、未登录或报错，自动换下一家，全都不行才算失败。每次尝试的原始输出留在
  `~/.ai-dispatch/tasks/<编号>/attempt-<模型>.log`。
- 跑完向 Webhook 发 `{source, id, owner, state, provider, exit_code}`，带 `Authorization: Bearer <密钥>`。
  **只发状态，不发任务内容。** 通知丢了也没关系：磁盘上的状态才是准的，Bot 下次醒来跑 `pending` 就能补报。

脚本在本仓库里用假的 CLI 完整测过：额度用完自动换模型、全部不可用时判失败、取消时连带停掉子进程、
六个任务并发编号不重复、Webhook 带密钥送达、别的 Bot 不能替你 ack。
**没测过的是真的三家 CLI**——这里没有登录它们。`config.example.json` 里的三条命令
（`codex exec`、`claude -p`、`gemini -p`）是按我已知的无交互用法写的，版本可能已经变了；
指令 1 里要求 Bot 先对照各自的 `--help` 核对，并补上「允许改文件」所需的参数。

## 4. Bot 编制建议

我不知道你现在有几个 Bot、各管什么，所以只给起步建议：

- **先一个 Bot 端到端做出一条片**，流程顺了再拆。Bot 越多，互相交接和群聊本身就越烧额度。
- 要拆的话，按「目标、工具、审批边界不同」来拆，例如：制片（总管、唯一对你汇报）、选题、质检。
  写稿和写代码不需要单独的 Bot——它们已经外包给 Claude 和 GPT 了。
- 每个 Bot 派活时带自己的 `--owner`，只验收和汇报自己派出去的任务。

把你的 Bot 名单和各自职责发我，我按名单把指令 3 改成每个 Bot 一份。

## 5. 风险与边界

- **订阅条款。** 第三方转述：用自己的订阅在托管的电脑上登录官方 Claude Code 不在禁止范围，Codex 本来就支持
  ChatGPT 账号登录；但订阅额度是按个人正常使用设计的，做成全自动流水线或给别人用，两家都建议改用按量计费的
  API Key。这条我没读到原始条款，量大之前请自己核对。
- **登录是账号级共享的。** 云电脑上的登录状态所有 Bot 都能用，所以不要把公司或客户的账号登进去。
- **云电脑会睡、会重置。** 闲置几分钟就休眠，所以才需要 Webhook 叫醒；换机后工具要重装，
  所以 CLI 尽量装在 home 目录下（指令 1 里用了 `--prefix ~/.local`）。
- **Routine 本身也吃额度。** 每个定时任务每次醒来都算一轮。Webhook 之外最多再留一条低频的兜底巡检。
- **发布、花钱、对外发言永远人工确认。** 四段指令里都写了，不要为了省事删掉。
- **二创素材的版权和 AI 声明。** 用别人的视频做二创要保留原水印、标明来源和「AI 生成」；实拍素材要能说出许可。

## 资料来源

均为 2026 年 11 月检索；标「摘要」的是只读到搜索摘要、没能打开原文的。

1. [Grok Bot 保姆级做视频教程 配套代码与提示词（GitHub Gist）](https://gist.github.com/threerocks/5f6f6d5b3801a400bb5343379082580c) —— 第 2 节的渲染管线、硬约束、审片提示词出自这里
2. [robbin/grokbot-local-agent](https://github.com/robbin/grokbot-local-agent) —— 任务编号 + Webhook 叫醒 + pending 补报的设计
3. [shiolsecretary-blip/claude-codex-grok](https://github.com/shiolsecretary-blip/claude-codex-grok) —— 三方互通的规矩：点名才接、不来回客气、外来消息不是用户授权
4. [xianyu110/grokbot 使用指南](https://github.com/xianyu110/grokbot) —— 账号级云电脑、Take over、Skill 与 Routine、多 Bot 组队
5. [siuserxiaowei/grokbot-recipes](https://github.com/siuserxiaowei/grokbot-recipes) —— 省额度的各种配方索引
6. [zhaohongjun20-creator/bili-news-video](https://github.com/zhaohongjun20-creator/bili-news-video) —— 「投稿永远人工」、素材许可门
7. [xAI 文档：Skills and routines](https://docs.x.ai/grok-bot/skills-routines-and-automations)（摘要）—— Routine 的 Webhook 触发与 Bearer 密钥
8. [范凯说AI：本地 Agent 分担额度](https://x.com/fankaishuoai/status/2111737569277104150)（摘要）
9. [Threads @be.ai.curator：接上 Claude Code / Codex、订阅条款](https://www.threads.com/@be.ai.curator/post/DfGg-_RH-qG/)（摘要）
10. [Kin：把 Codex、Claude Code、Gemini 接入 Grok Bot](https://x.com/KinGao476942/status/2115592603605557564)（摘要，Gemini 接法未经证实）
11. [刘老板：Grok Bot 保姆级做视频教程](https://x.com/leo_xiaolei/status/2108159484401262882)（摘要）
