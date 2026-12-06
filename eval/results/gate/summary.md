# Gether 评测门禁汇总

结论：**通过** · 通过 9 · 失败 0 · 不可用 0

## 硬门禁

| 检查项 | 状态 | 实测 | 阈值 | 说明 |
|---|:---:|---:|---:|---|
| judge-golden 判定链路一致率 | pass | 1.0 | 1.0 | 10/10；覆盖 5 种 relation |
| 引用有效率（min） | pass | 1.0 | 0.99 | 5 份历史研报 |
| 时间戳有效率（min） | pass | 1.0 | 0.99 | 5 份历史研报 |
| 冲突检出 Precision | pass | 1.0 | 0.8 |  |
| 冲突检出 Recall | pass | 1.0 | 0.8 |  |
| 冲突类型准确率 | pass | 1.0 | 0.875 | 8/8 |
| 反证落账本且证据有效 | pass | 1.0 | 0.8 | 5/5 条检出冲突 |
| 非断言过滤率 | pass | 0.3077 | 0.2 | 78 → 54 |
| guard 行为用例 | pass | 6 | 6 | 6 条；失败：无 |

## 指标（非门禁）

| 指标 | 数值 | 来源 | 口径说明 |
|---|---|---|---|
| Claim-Evidence 判定链路 | 220 条 claim / 6 份研报 | `claim_judge/judge_results.json（mock）` | mock 为词面代理值，不是质量指标；语义指标需 --backend llm |
| 10k 分块混合检索延迟 | P95 296.38 ms / P50 192.48 ms | `bench_10k.json` | 10000 chunks / 40 queries，仅延迟口径 |
| 研报样本规模 | 5 份 / 176 claims / 172 引用 | `report_quality/summary.json` | 历史回归样本，用于结构校验与 guard 回归 |

## 口径与分支说明

- 四个 feature 分支已合并到 master，全部评测产物入库；本节 9 项硬检查全部生效。产物缺失记 `n/a`，`--strict` 下视为失败（CI 与主干均使用严格模式）。
- `MockBackend` 的词面重叠结果仅用于验证判定链路与输出 schema，**不是研报质量指标**，不参与门禁、不写入 README 指标表。
- 语义级 Claim-Evidence 指标需运行 `python eval/scripts/judge_claim_support.py --backend llm`（需 LLM 配置，离线不可复现）。
- `citation_valid_rate` / `timestamp_valid_rate` 是**引用格式与时间戳结构校验**，不等于「证据在语义上支持结论」。
