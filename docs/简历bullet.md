# 简历 bullet 与数字口径

> 用途：把 Gether 的量化成果写成可直接粘贴进简历「项目经历」的条目。
>
> 原则：**每个数字都能指到仓库内的产物文件和一条复现命令**；口径受限的数字必须当场说清边界；没有实测依据的一律不写。
>
> 配套文档：[简历项目定位与演示脚本](简历项目定位与演示脚本.md)（定位、3 分钟演示流程、面试问答）、[README 指标表](../README.md#评测门禁与指标)。

---

## 1. 可直接使用的 bullet

按投递岗位挑 3–4 条，不要全塞。数字保持精确值，不加「约 / 近」，面试时能当场翻出产物。

- **设计并实现多视频 claim 级冲突裁决系统**：Python FastAPI 执行层 + Java 21 虚拟线程治理层双栈，23 个 OpenAPI 契约端点；把字幕 / ASR / OCR 解析为带时间戳的 Evidence Packet，以「共识 / 分歧 / 证据不足」三段式输出研报，每条结论回链原片时间戳。
- **建立可复现的评测门禁**：master 上 9 项硬检查全绿、`--strict` 下 `n/a` 数为 0，一条命令 `bash scripts/test.sh eval` 复现；配套 231 个自动化测试（207 pytest / 16 Vitest / 8 JUnit）与 5 个 CI job，四个 feature 分支合并后全量生效。
- **实现 claim 级反证检索与冲突裁决**：在 8 组人工标注基准集（5 正 3 负）上 Precision / Recall 均为 1.0、冲突类型判定 8/8、反证落账本且证据有效 5/5；判定链路 golden fixture 10/10，覆盖 5 种 claim-evidence 关系。
- **实现引用忠实度 guard**：在 6 份真实质量审计样本上回放，无支撑断言由 78 条降至 54 条（-30.8%），6/6 行为用例通过；对无引用的事实句硬降级，对加粗标题与诚实元陈述保留正文。
- **混合检索性能基线**：pgvector HNSW + BM25 + RRF 在 10,000 分块 / 40 查询下 P95 296.38 ms、P50 192.48 ms、P99 310.74 ms。

> 后两条技术味重，投算法 / 后端岗可保留；投产品 / 全栈岗建议换成「5 份历史研报共 176 claims / 172 引用，引用格式与时间戳结构有效率 100%」这类可溯源规模数字。

---

## 2. 数字溯源表

| 简历里写的数字 | 产物文件 | 复现命令 | 口径边界（不能顺口说成什么） |
|---|---|---|---|
| 9 项硬检查全绿 / 0 `n/a` | `eval/results/gate/gate.json`、`summary.md` | `python eval/scripts/eval_gate.py --strict` | 是**回归门禁与阈值契约**，不是「研报质量 9 分」；产物缺失即判失败 |
| 8 组基准 P/R 1.0、类型 8/8、账本 5/5 | `eval/results/conflicts/summary.json` | `python eval/scripts/eval_conflicts.py --no-write` | 仅 **8 组离线人工标注**，30 组目标未达成、未覆盖真实视频 / YouTube 实机**冲突标注**（与 P9-014 的链路验收无关）；不能说「线上冲突准确率 100%」 |
| golden 10/10、5 种 relation | `eval/datasets/claim_judge_golden.json` | `python eval/scripts/judge_claim_support.py --self-test` | 验证的是**判定链路与输出 schema**，不是语义判定质量 |
| 78 → 54、-30.8%、6/6 | `eval/results/citation_guard/summary.json` | `python eval/scripts/eval_citation_guard.py --no-write` | 过滤的是**非断言**（标题 / 元陈述 / 过渡句），不是把 54 条无支撑结论都修好了 |
| 100% / 100%、176 claims、172 引用 | `eval/results/report_quality/summary.json` | 产物已入库；生成脚本 `eval/scripts/report_quality.py` | **引用格式与时间戳结构校验**，不等于「证据语义支持结论」；这 5 份样本 `conflicts` 全为 0，跑在冲突检测上线前，只用于结构校验与 guard 回放 |
| YouTube 元数据 / 字幕链路 9/9 | `eval/results/youtube_smoke/verify.json` | `python scripts/verify_youtube.py --proxy <代理地址>` | 仅 **元数据与字幕层实机验收**；不等于「已能用 YouTube 视频跑完整研报」，未覆盖下载 / ASR / 研报 / DB |
| e2e 401 契约回归 5/5 | `services/executor/tests/test_e2e_pipeline_auth.py` | `pytest services/executor/tests/test_e2e_pipeline_auth.py -q` | **离线 mock 验证脚本可在 401 后刷新重试并产出 `ok=true`**，不等于实机端到端通过 |
| P95 296.38 ms / P50 192.48 ms | `eval/results/bench_10k.json`、`.md` | `python eval/scripts/bench_retrieval_10k.py`（需测试数据库） | 10,000 chunks / 40 queries / top_k 10；**chunk 向量是随机归一化向量**，只测 pgvector HNSW + BM25 + RRF 的检索延迟，query 用真实 `bge-small-zh-v1.5` embedding。是延迟基线，不是召回 / 排序质量 |
| 231 个测试 | 本地收集结果 | `bash scripts/test.sh fast`、`cd services/web && npm test`、`cd services/governor && mvn test` | 207 / 16 / 8 分属三层；`fast` 不含 `integration` tier（需 Postgres） |
| 5 个 CI job | `.github/workflows/ci.yml` | push 到 master 触发 | executor / integration / web / governor / eval-gate |
| 23 个 OpenAPI 端点 | `docs/openapi.json`、`services/web/src/openapi.d.ts` | 治理层导出 + `npm run gen:api` | 契约端点数，不是功能数 |
| 28,154 行 / 371 文件 / 50 提交 | git 与本地 LOC 统计 | `git ls-files`、`git rev-list --count HEAD` | 工程量描述（Python 20,245 / TS 4,641 / Java 1,618 / SQL 349 / Shell 1,301），非性能指标 |

---

## 3. 明确不能写进简历的数字

这些是最容易被追问穿帮的一批，现状必须如实隔离。`docs/简历项目定位与演示脚本.md` 第 6 节提出的目标指标目前**均未实测达标**。

| 想写的话 | 为什么现在不能写 | 补齐条件 |
|---|---|---|
| 「快模式端到端 ≤ 3 分钟」 | `eval/results/e2e/run.json` 与 `summary.json` 唯一一次**实机**记录仍为 `ok=false`：SSE `stream_status=401`、`report_sections=0`、`elapsed_seconds=295.2`；401 契约已由 P9-015 修复并离线回归 5/5，但未在完整栈重跑 | 起完整栈重跑 `e2e_pipeline.py --base-url <governor>`，拿到 `ok=true` 与分阶段耗时 |
| 「Claim Support Rate ≥ 70%」 | `--backend mock` 算出的是**词面重叠代理值**，README 已明确「不是研报质量指标，不参与门禁、不写入指标表」 | `python eval/scripts/judge_claim_support.py --backend llm`（需 LLM 配置）+ 人工复核 |
| 「3 个真人试用，2 分钟内说出双方分歧」 | 无任何试用记录 | 组织试用并留记录 |
| 「30 组人工标注冲突」 | `conflict_pairs.json` 现为 **8 组**（5 正 3 负），距 30 组差 22 组，且未覆盖真实视频 / YouTube 实机标注 | 补标注 22 组 + 实机 gold case 验收 |
| 「ASR 字错率 / 单份研报成本」 | 无产物文件 | 采样脚本 + token / 账单记录 |
| 「语义级判定准确率」 | 离线不可复现，需 LLM 配置 | `--backend llm` |
| 「系统检出 N 个真实视频冲突」 | 历史 5 份研报 `conflicts` 全为 0，样本生成于冲突检测上线前 | 人工验片构造 `demo_cases.json`，逐 case 验收 |
| 「YouTube 视频已能跑完整研报」 | 实机验收仅覆盖元数据 / 字幕链路（9/9），本机无 ffmpeg，未验证下载 / ASR / 研报 / DB | 完整栈 + ffmpeg + 一次 `ok=true` 的 e2e |
| 「Discovery Top-10 Recall」 | 简历定位文档明确「不再作为主指标」 | 不写；价值主张是冲突裁决而非视频搜索 |

---

## 4. 面试追问预案

**「P95 296 ms 怎么测的？向量是真实数据吗？」**
> 10,000 个分块、40 条查询、top_k 10。chunk 向量是随机归一化向量，目的是把 pgvector HNSW + BM25 + RRF 的**检索延迟**单独隔离出来；query embedding 用的是真实的 `bge-small-zh-v1.5`。所以这是延迟基线，不能拿来证明召回或排序质量 —— 那部分另有 `retrieval_grid.csv`、`best_retrieval_config.json` 等调参产物。

**「引用有效率 100% 是不是自己给自己打的分？」**
> 是**格式与时间戳结构校验**：citation id 是否存在、时间戳能否解析、能否回链原片。它不等于「证据在语义上支持结论」。语义层由 LLM-as-judge 与人工标注基准集承担，README 指标表下方专门写了这段口径边界。

**「冲突检测 P/R 都是 1.0，为什么历史研报样本里 conflicts 全是 0？」**
> 那 5 份是冲突检测功能上线**之前**的历史回归样本，当初只用来做结构校验和 guard 回放，不能代表当前系统的冲突能力。当前能力是在 8 组离线人工标注基准上验证的；真实视频 gold case 的实机验收还没做完，这也是我把它明确列在待办里的原因 —— 我不会用一个跑在旧链路上的样本去充数。

**「9/9 门禁说明什么？」**
> 说明评测链路与阈值契约在 master 上可复现、产物无缺失，四个 feature 分支合并后所有硬检查都生效，CI 用同一份脚本和 `--strict`。它是**回归门禁**，不是质量评分；语义质量必须靠 LLM-as-judge 和人工标注，离线 mock 只用来验证判定链路。

**「--backend mock 的 support rate 为什么不算指标？」**
> 词面重叠代理值，和语义支持没有可靠相关性；当初 7.27% 这个数一度被当成质量信号，后来改成用 10 条人工标注 golden fixture 做判定链路回归，语义指标留给 `--backend llm`。写进简历会误导，所以明确排除。

---

## 5. 使用建议

1. 简历只放 3–4 条，按岗位裁剪：算法岗突出冲突基准与检索融合，后端岗突出双栈 / 门禁 / 231 测试，全栈岗突出可溯源输出与 OpenAPI 契约。
2. 演示按 `docs/简历项目定位与演示脚本.md` 的 3 分钟流程走；`docs/assets/gether-demo.gif` 是**离线 UI 演示动画，不是实机录屏**，仅用于 README 首屏，不要在面试里称之为真实录屏。
3. 每讲一个数字，能当场说出它来自哪个产物文件、怎么复现、口径限制在哪里。第 3 节里那些数字，宁可不写也不要含糊带过。
4. 第 3 节任何一项补齐后，先更新产物文件与 README 指标表，再回来改这份 bullet，保证「产物 → 指标表 → 简历」三者同源。
