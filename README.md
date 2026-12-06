# Gether

> 多源长视频深度研报生成 Agent —— 不总结视频，而是裁决视频之间的分歧。

Gether 接收用户指定的 B站 / YouTube 视频集合，完成多模态解析（字幕 / ASR / 关键帧 OCR），构建可溯源的 Evidence Ledger，检测并标注 claim 级冲突，最终生成一份带时间戳引用的深度研报。

## 演示

![Gether 演示：输入视频 → 构建证据链 → 三段式结论 → 冲突并排 → 证据缺口与增量追加 → 评测指标](docs/assets/gether-demo.gif)

6.8 秒循环（1200×750 / 68 帧 / 10fps）：提出问题 → SSE 阶段解析 → 共识 / 分歧 / 证据不足首屏 → 双方 claim 并排与时间戳回链 → 证据缺口 + 跨任务素材复用 + 主题切换 → 可复现指标。

> 这是**离线可复现的 UI 演示动画**：用项目真实 Bold UI 样式与文案逐帧渲染（`docs/assets/demo.html`），不是实机录屏；实机录屏待完整栈端到端验收后替换同名文件即可，README 引用路径不变。

重新生成（需要 Edge/Chrome + Pillow；仓库 venv 已自带 ffmpeg 与 Pillow）：

```bash
python scripts/make_demo_gif.py                  # 输出 docs/assets/gether-demo.gif
python scripts/make_demo_gif.py --only 3:12     # 只出单帧预览到 .run/demo_preview/
python scripts/make_demo_gif.py --fps 8 --keep  # 调整帧率并保留 PNG 帧
```

## 架构

```text
React/TS 前端
   │  HTTP + SSE
   ▼
Spring Boot 治理层（JDK 21 虚拟线程）
   │  任务状态机 / SSE Hub / 异步调度 / 鉴权限流
   ▼  HTTP 异步 + 回调
FastAPI 执行层（无状态）
   │  解析 → 证据包 → 混合检索 → LangGraph 编排 → 裁决
   ▼
PostgreSQL(pgvector) + MinIO + Redis(可选)
```

设计文档：

- [分阶段实施计划](docs/分阶段实施计划.md)
- [配置与技术选型](docs/配置与技术选型.md)
- [项目架构选型说明](docs/项目架构选型说明：Java%20+%20FastAPI%20双栈架构设计.md)
- [竞品分析](docs/竞品分析.md)
- [核心协议](docs/protocol.md)
- [开发日志](docs/开发日志.md)
- [测试流程](docs/测试流程.md)
- [P3.5 验收报告](docs/P3.5验收报告.md)
- [混合检索调优记录](docs/混合检索调优记录.md)
- [视频发现与筛选设计](docs/视频发现与筛选设计.md)
- [Discovery、证据检索与排序设计](docs/Discovery与检索排序设计.md)
- [项目初衷与评测原则](docs/项目初衷与评测原则.md)
- [简历项目定位与演示脚本](docs/简历项目定位与演示脚本.md)
- [简历 bullet 与数字口径](docs/简历bullet.md)
- [任务状态与错误链路设计](docs/任务状态与错误链路设计.md)
- [前端信息架构与设计规范](docs/前端信息架构与设计规范.md)

Discovery 评测：

```bash
python eval/scripts/eval_discovery.py --no-live
python eval/scripts/eval_discovery.py --question ai_coding_efficiency
```

广泛问题集：`eval/datasets/discovery_broad_questions.json`（48 个问题；48 个已标注，480 个 Top-10 候选已 pooled seed 标注）。

```bash
python eval/scripts/baseline_broad.py --limit 3
python eval/scripts/eval_discovery.py --no-live   --dataset eval/datasets/discovery_broad_questions.json   --session-dir eval/results/discovery_broad_sessions
python eval/scripts/eval_rankers.py
python eval/scripts/export_pool.py
python eval/scripts/train_ltr.py
python eval/scripts/llm_rerank.py --limit 30
python eval/scripts/holdout_eval.py
python eval/scripts/tune_mnp.py
python eval/scripts/coverage_report.py
python eval/scripts/cross_encoder_rerank.py
# 选中集合 Recall 报告见 eval/results/broad_selection_recall.md
```

主动反证检索 / 冲突裁决基准评测（纯离线、确定性，不依赖运行中服务；已接入 `test.sh fast` 门禁）：

```bash
python eval/scripts/eval_conflicts.py
# 结果：eval/results/conflicts/summary.md（8 组人工标注配对，含 P/R 与冲突类型准确率）
```

数据集 `eval/datasets/conflict_pairs.json` 标注了「正文 claim ↔ 其他来源反证」的观点相反配对，以及同视频 / 主题不相干 / 同立场三类负样本，用于回归验证 `conflicts` 不会恒为 0、也不会乱报。

引用忠实度 guard 的离线回归评测（重放真实质量审计样本，纯离线确定性，已接入 `test.sh fast` 门禁）：

```bash
python eval/scripts/eval_citation_guard.py
# 结果：eval/results/citation_guard/summary.md
# 6 份真实研报：unsupported 78 → 54（过滤 24 条标题/元陈述，下降 30.8%）
```

guard 把「无引用的事实句」移出正文并列入证据缺口，把「有引用但低支撑 / 时间戳异常」的句子保留正文并标记待复核；同时不再把加粗标题与「现有证据不足」这类诚实降级话术误算成无支撑结论。

## 当前进度

| 阶段 | 状态 |
|---|---|
| P0 骨架与环境 | ✅ |
| P1 多模态解析 | ✅ 字幕/ASR/OCR/落库全链路（B站）；YouTube 元数据与字幕层已实机验收，下载 / ASR 层待完整栈 |
| P2 索引与检索 | ✅ 30 query 调参 + 过滤 + 10k 压测（P95 296ms） |
| P2.6 视频发现 | ✅ B站默认 + YouTube 可启用：搜索/排序/过滤/HITL、双源元数据按 source 分派；content_type 过滤后 precision 1.0 / recall 0.67；YouTube 元数据 / 字幕实机验收 9/9 |
| P5.5 Discovery 排序 | 🚧 默认 8 条/180 分钟；分层 Recall 0.534，P 0.813；m/n/p 维持 |
| P3 Agent 与裁决 | 🚧 LangGraph + HITL + Ledger/Guard + SSE + 冲突面板；多视频真实验收待补 |
| P4 Java 治理层 | ✅ 状态机/虚拟线程/SSE/HMAC/前端代理/熔断/500 SSE soak/崩溃隔离/JWT |
| P5 前端 | ✅ 自动链路；快速/高质量模式；阶段耗时；SSE 失败同步回退 |
| P6 评测与包装 | 🚧 评测门禁 + 指标表 + Demo GIF + 简历 bullet + YouTube 实机验收 + e2e 401 契约修复已落地（数字口径见下）；30 组冲突标注 / 完整栈端到端实机指标 / 实机录屏待补 |
| 单视频研报 | ✅ B站 BV/链接 → 六段式研报 + 内容时间轴 + 证据缺口 |
| 增量追加视频 | ✅ 跨任务素材复用 + 只解析新增视频 + 索引重建 + HITL 重新生成 |

## 评测门禁与指标

一条命令可复现，不需要数据库、运行中服务、LLM 或 API key：

```bash
bash scripts/test.sh eval                    # 本地门禁
python eval/scripts/eval_gate.py              # 直接跑，输出 eval/results/gate/summary.md
python eval/scripts/eval_gate.py --strict     # 严格模式：n/a 也视为失败（master 当前 0 个 n/a）
python eval/scripts/judge_claim_support.py --self-test   # 判定链路 golden 回归
```

CI 的 `eval-gate` job 与本地共用同一脚本与阈值（`eval/scripts/eval_gate.py` 的 `THRESHOLDS`）。

| 指标 | 实测 | 来源 / 口径 | 门禁阈值 |
|---|---|---|---|
| 冲突检出 Precision / Recall | 1.0 / 1.0 | `feat/counter-evidence`：8 组人工标注（5 正 3 负）冲突基准集 | ≥ 0.80 |
| 冲突类型准确率 | 8/8 | 同上；含 numeric / negation / stance / qualifier 四类 | ≥ 7/8 |
| 反证落账本且证据有效 | 5/5 | 同上；检出冲突必须产出 rebut/mixed ledger 条目 | ≥ 0.80 |
| 引用 guard 非断言过滤率 | 30.8%（78 → 54） | `feat/citation-guard`：真实质量审计样本回放，过滤标题/元陈述/过渡句 | ≥ 0.20 |
| guard 行为用例 | 6/6 | 同上；含「有支撑句保留」「无引用事实句硬降级」等 | 全部通过 |
| Claim-Evidence 判定链路 | 10/10 | `eval/datasets/claim_judge_golden.json`，覆盖 5 种 relation | = 10/10 |
| 引用有效率 / 时间戳有效率 | 100% / 100% | `report_quality/summary.json`，5 份历史研报 | ≥ 0.99 |
| 10k 分块混合检索延迟 | P95 296.38 ms / P50 192.48 ms | `bench_10k.json`，10000 chunks / 40 queries（仅延迟口径） | 非门禁 |

口径边界，避免误读：

- 四个 feature 分支已全部合并到 master，上表标注分支名的指标由对应分支的评测产物产生，
  **统一门禁在 master 上 9 项硬检查全部生效**（`--strict` 下 `n/a` 数为 0）。
  CI 的 `eval-gate` job 同样使用 `--strict`，产物缺失会直接让构建失败。
- `--backend mock` 在历史研报上算出的 support rate 是**词面重叠代理值**，只用于验证判定链路与
  输出 schema，**不是研报质量指标**，不参与门禁、不写入上表。语义级指标需
  `python eval/scripts/judge_claim_support.py --backend llm`（需 LLM 配置，离线不可复现）。
- `citation_valid_rate` / `timestamp_valid_rate` 是**引用格式与时间戳结构校验**，不等于
  「证据在语义上支持结论」；语义层由 LLM-as-judge 与人工标注基准集覆盖。

> 哪些数字可以写进简历、每个数字对应哪个产物文件与复现命令、以及**暂时不能写**的未实测指标，见 [简历 bullet 与数字口径](docs/简历bullet.md)。

## 单视频研报

给一个 BV 号或 B 站链接，解析原片并生成一份可回查的研报：视频信息卡 → 一句话结论 → 内容脉络（时间轴）→ 核心观点与依据 → 关键数据 → 论证质量与局限 → 行动建议。可选附一个问题，会额外生成「针对你的问题」章节。

```bash
# 治理层（需 JWT）
curl -X POST http://localhost:8080/api/tasks/single \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"input":"BV1GJ411x7h7","question":"这条视频的结论可信吗？","mode":"fast"}'

# 执行层直连
curl -X POST http://localhost:8000/internal/single/tasks \
  -H "Content-Type: application/json" \
  -d '{"input":"https://www.bilibili.com/video/BV1GJ411x7h7"}'
```

单视频模式与多视频的差别：固定六段式大纲（少一次 planner LLM 调用）、按时间轴窗口铺满全片而非只检索开头、不做跨来源冲突检测，改为输出「证据缺口」与证据支撑率。

## 研报追问

研报生成后，前端报告底部可以继续追问。回答只使用研报正文、claims、ledger 和 citations，不引入视频外知识；没有依据时会明确返回“研报中没有足够证据”。

```bash
curl -X POST http://localhost:8080/api/tasks/<task_id>/chat   -H "Authorization: Bearer <token>"   -H "Content-Type: application/json"   -d '{"message":"这个结论依赖哪些证据？","history":[]}'
```

返回：

```json
{
  "task_id": "...",
  "answer": "研报中的结论来自…… [ev:<evidence_id>]",
  "citations": [
    {
      "evidence_id": "...",
      "start_ms": 1020,
      "quote": "...",
      "url": "..."
    }
  ]
}
```

## 增量追加视频

对已生成研报（或已解析）的任务追加新视频，不必从头重跑整条链路：

```bash
# 治理层（需 JWT）
curl -X POST http://localhost:8080/api/tasks/<taskId>/append \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"videos":["BV1xx411c7mD","https://www.bilibili.com/video/BV1yy411c7mE"]}'

# 执行层直连
curl -X POST http://localhost:8000/internal/tasks/<taskId>/append \
  -H "Content-Type: application/json" \
  -d '{"videos":["BV1xx411c7mD"]}'
```

行为与口径：

- 按 `(source, source_video_id, page)` 判重：本任务已有、同一批内重复的直接跳过。
- **跨任务素材复用**：同一源视频在其它任务里已解析出证据时，复制其证据包到本任务（生成新 `evidence_id`，保留文本、时间戳、模态与 `content_hash`），跳过下载 / ASR / OCR；`ON CONFLICT (video_id, content_hash)` 保证重复追加幂等。**不共享 evidence_id**，避免跨任务账本互相污染。
- 只有真正没解析过的视频才进入解析流程；`chunks` 是任务级 `replace_chunks` 语义，追加后按任务 `force` 重建索引（素材层增量、索引层重建）。
- 用专用 `reopen_for_append` 把 `DONE` / `PLANNING` / `FAILED` 放回 `PENDING` → 解析 → 索引 → `PLANNING`。**不放宽通用任务状态机**（终态不可回退仍是默认约束），不删旧研报；用户确认大纲后重新生成，HITL 保留。
- 前端在研报操作区点「追加视频 +」展开面板，支持空格 / 逗号分隔多个链接（最多 8 个），并显示复用 / 新解析 / 跳过数量与复用证据条数。

离线回归：`pytest -q tests/test_material_reuse.py`（19 例，纯决策层 + fake 仓储，无需数据库）。

## 一键启动（推荐）

Windows 直接双击项目根目录的：

```text
start.bat
```

Git Bash / macOS / Linux：

```bash
bash scripts/start_all.sh          # 启动
bash scripts/start_all.sh check    # 只检查环境，不启动
bash scripts/start_all.sh status   # 查看容器与健康状态
bash scripts/start_all.sh stop     # 停止应用与基础设施
```

脚本会自动完成：

1. 拉起 Docker Desktop（未运行时）并等待引擎就绪
2. 启动 PostgreSQL 与 MinIO（镜像拉取失败时自动回退到本地 bitnami 镜像，OCR 上传仍可用），必要时补数据库迁移
3. 检查 Python venv、前端 `node_modules`、治理层 jar，缺失时自动安装/构建
4. 启动 Java Governor / Python Executor / 前端
5. 健康检查通过后打开 `http://localhost:5173`

首次启动 Docker 可能需要 1–3 分钟。运行日志在 `.run/logs/`。

更细粒度的启动（需先 `bash scripts/dev.sh up`）：

```bash
bash scripts/start_demo.sh start
bash scripts/start_demo.sh status
bash scripts/start_demo.sh stop
bash scripts/start_demo.sh logs
```

## 快速开始

依赖：Python 3.12+、Node 20+、Docker、Git。Java 21 仅在本地运行治理层时需要，也可用 Docker。

```bash
# 1. 准备配置（已存在则不会覆盖）
bash scripts/dev.sh init
# 编辑 .env：至少填写 DeepSeek 或 DashScope 的 API Key；
# 没有 Key 时设置 LLM_PROVIDER=mock 可离线跑通链路。

# 2. 启动基础设施（Postgres+pgvector / MinIO / Redis）
bash scripts/dev.sh up

# 3. 安装并启动执行层
bash scripts/dev.sh install
bash scripts/dev.sh executor

# 4. 打开 http://localhost:8000/docs 查看内部接口

# 5. 本地 fixture 演示（创建任务 → 解析 → 查证据）
bash scripts/dev.sh demo
```

无 Make 环境统一使用 `scripts/dev.sh`：

| 命令 | 作用 |
|---|---|
| `bash scripts/dev.sh init` | 复制配置模板 |
| `bash scripts/dev.sh up` / `down` | 启动/停止基础设施 |
| `bash scripts/dev.sh install` | 安装 Python 依赖 |
| `bash scripts/dev.sh executor` | 启动 FastAPI（8000） |
| `bash scripts/dev.sh test` | 运行执行层测试 |
| `bash scripts/dev.sh smoke` | 离线冒烟测试（mock LLM） |
| `bash scripts/dev.sh check-llm` | 检查当前 LLM 供应商连通性 |
| `bash scripts/dev.sh demo` | 本地 fixture 演示：创建任务→解析→查证据 |
| `bash scripts/dev.sh export <BV号/链接>` | 解析单个视频并导出 evidence.md / .csv / .json |
| `bash scripts/dev.sh fuse <evidence.json>` | 对已有结果重做 OCR/ASR 融合，生成 fused.md |
| `bash scripts/dev.sh eval-retrieval` | 混合检索网格搜索（Recall/MRR/nDCG） |
| `python eval/scripts/bench_retrieval_10k.py` | 10k 分块检索延迟压测（需测试数据库） |
| `bash scripts/dev.sh lint` | ruff 检查 |
| `bash scripts/dev.sh web` | 启动前端（5173） |
| `bash scripts/dev.sh governor` | 启动 Java 治理层（8080） |

可选能力（体积较大，按需安装）：

```bash
cd services/executor
.venv/Scripts/python -m pip install -e ".[asr]"        # faster-whisper (CPU)
.venv/Scripts/python -m pip install -e ".[asr,asr-gpu]" # NVIDIA GPU（cuBLAS/cuDNN）
.venv/Scripts/python -m pip install -e ".[ocr]"        # RapidOCR (PP-OCR ONNX)
.venv/Scripts/python -m pip install -e ".[ocr-paddle]"  # 可选：PaddleOCR
```

> Windows 下请在 Git Bash 中执行；executor 通过 `scripts/run.py` 在 Windows 强制使用
> SelectorEventLoop（psycopg async 不支持 Proactor）。Makefile 供 CI / Linux 使用。

## 已实现的 P1 链路

```text
URL → 源归一化 → 字幕优先（yt-dlp）→ 无字幕则 ASR → 关键帧 OCR
    → Evidence Packet（时间戳/模态/去重）→ PostgreSQL
```

实测：3 个 B站短视频共 126 条证据（66 ASR + 60 OCR）；33 分钟长视频用 `base` + `beam_size=1` 产出 1009 条 ASR 证据，CPU 耗时约 4.3 分钟。

支持本地文件 fixture（`file:///.../demo.mp4` + 同名 `.srt`），用于无网络、无 ffmpeg 的链路演示。

人工检查输出质量：

```bash
bash scripts/dev.sh export BV1ZP4B6MECn
# 输出：data/output/bilibili/BV1ZP4B6MECn/evidence.md
#       data/output/bilibili/BV1ZP4B6MECn/evidence.csv
#       data/output/bilibili/BV1ZP4B6MECn/evidence.json
```

> YouTube 需本地代理访问；元数据与字幕链路已实机验收（9/9），完整研报链路仍待完整栈，详见下方「启用 YouTube」。

## 启用 YouTube（可选）

YouTube 的 URL 归一化（`watch` / `youtu.be` / `shorts` / `live`）、yt-dlp 下载与字幕、搜索 provider、Discovery 元数据补全、单视频研报头部均已就绪。`VIDEO_SOURCES` 默认就是 `bilibili,youtube`，直接提交 `youtube.com/watch?v=...` 链接即可解析。

Discovery 搜索默认只开 B站（`DISCOVERY_SOURCES=bilibili`）；要同时搜 YouTube，在 `.env` 改：

```bash
DISCOVERY_SOURCES=bilibili,youtube
YTDLP_PROXY=http://127.0.0.1:7897   # 按本机实际代理填写，国内访问 YouTube 必需
YOUTUBE_COOKIES_FILE=./secrets/youtube.cookies.txt   # 遇机器人校验时提供 Netscape 格式 cookies
```

元数据按 `SearchHit.source` 分派：B站走 `view` API，YouTube 走 yt-dlp `extract_info`；网络不可达时该候选被跳过，不会阻断整条 Discovery 链路。

> `YTDLP_PROXY` 传入 yt-dlp 的 `opts.proxy`，优先级高于 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量，只配这一项即可生效。

### 实机验收（2026-12-07）

代理就绪后跑 `scripts/verify_youtube.py`，四层 9 项全通过：

| 层 | 验证内容 | 结果 |
|---|---|---|
| L0 | `youtube.com` 经代理可达 | ✅ 1/1 |
| L1 | 3 个真实视频 yt-dlp 元数据 → `SearchHit` / `youtube_video_meta` | ✅ 4/4 |
| L2 | `watch` / `youtu.be` / `shorts` / `live` 归一化 + `RoutingMetadataClient` 按源分派 | ✅ 3/3 |
| L3 | 真实下载 `en` 字幕并落盘 VTT/SRT（无需 ffmpeg） | ✅ 1/1 |

```bash
python scripts/verify_youtube.py --proxy http://127.0.0.1:7897
```

产物 `eval/results/youtube_smoke/verify.json`（`9 passed / 0 failed`），不含时间戳、耗时、播放量与代理地址，网络正常时重复运行字节级一致；该产物不参与 `eval_gate.py` 的 strict 汇总。

> **口径边界**：这里的「实机验收」只覆盖**元数据与字幕链路**。未覆盖完整视频/音频下载（本机无 ffmpeg）、ASR / OCR、研报生成与数据库端到端、机器人校验与 cookies 登录态、直播流。因此不能写成「已能用 YouTube 视频跑完整研报」；实机录屏仍待完整栈验收。

## 端到端驱动

`eval/scripts/e2e_pipeline.py` 串起 Discovery → 解析 → 大纲 → SSE 研报 → 报告。端口不再写死：

```bash
# compose 默认 8080；一键脚本默认 8081
python eval/scripts/e2e_pipeline.py --base-url http://localhost:8080
# 也可用 GETHER_E2E_BASE_URL / GOVERNOR_BASE_URL / GOVERNOR_PORT 环境变量
```

脚本对齐前端 `api.ts` 的 **401 恢复契约**（开发日志 P5-042）：任意请求 401 时重新取 token 并重试一次，SSE 流同样刷新后重连；启动先做 `/api/health` 探活，避免打到被占用的端口后跑满 5 分钟才报错；失败时把 401 响应体写进产物 `stream_error`。

回归测试 `services/executor/tests/test_e2e_pipeline_auth.py`（5 项，纯离线 mock）：模拟服务端 JWT secret 轮换导致 stream 首次 401，验证刷新后重连可产出 `ok=true` / `stream_status=200` / `report_sections=6`；另有关闭重试复现历史失败形态、端口优先级、健康检查短路、命令行入口产物用例，由 `test.sh fast` 的 `pytest-unit` 自动覆盖。

> **口径边界**：历史产物 `eval/results/e2e/run.json` 仍是 `ok=false`（SSE 401、`report_sections=0`、`295.2s`），保留不改作为证据。本次修的是**脚本侧的鉴权与端口契约**，离线回归证明链路可恢复；**未在完整栈实跑**（当前 Docker daemon 与 executor 均未运行，8080 被其他应用占用），因此「≤3 分钟端到端」等实机指标仍属未实测，不写入简历。

## 目录

```text
docs/                文档与架构图
infra/               docker-compose、initdb、配置模板
services/executor/   Python / FastAPI 执行层
services/governor/   Java / Spring Boot 治理层
services/web/        React / TypeScript 前端
eval/                评测集与指标脚本
scripts/             本地开发脚本
```

## 边界

- 仅处理用户指定的有限视频集合，不做全网搜索。
- 冲突裁决基于结构化 Evidence Ledger 与确定性规则，不做多 Agent 自由辩论。
- 仅用于个人学习与研究，不存储/分发受版权保护的完整视频。
