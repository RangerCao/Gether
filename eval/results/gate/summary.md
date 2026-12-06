# Gether 评测门禁汇总

结论：**通过** · 通过 3 · 失败 0 · 不可用 6

## 硬门禁

| 检查项 | 状态 | 实测 | 阈值 | 说明 |
|---|:---:|---:|---:|---|
| judge-golden 判定链路一致率 | pass | 1.0 | 1.0 | 10/10；覆盖 5 种 relation |
| 引用有效率（min） | pass | 1.0 | 0.99 | 5 份历史研报 |
| 时间戳有效率（min） | pass | 1.0 | 0.99 | 5 份历史研报 |
| 冲突检出 Precision | n/a | — | 0.8 | conflicts/summary.json 缺失（合并分支后生效） |
| 冲突检出 Recall | n/a | — | 0.8 | conflicts/summary.json 缺失（合并分支后生效） |
| 冲突类型准确率 | n/a | — | 0.875 | conflicts/summary.json 缺失（合并分支后生效） |
| 反证落账本且证据有效 | n/a | — | 0.8 | conflicts/summary.json 缺失（合并分支后生效） |
| 非断言过滤率 | n/a | — | 0.2 | citation_guard/summary.json 缺失（合并分支后生效） |
| guard 行为用例 | n/a | — | 0 | 产物缺失 |

## 指标（非门禁）

| 指标 | 数值 | 来源 | 口径说明 |
|---|---|---|---|
| Claim-Evidence 判定链路 | 220 条 claim / 6 份研报 | `claim_judge/judge_results.json（mock）` | mock 为词面代理值，不是质量指标；语义指标需 --backend llm |
| 10k 分块混合检索延迟 | P95 296.38 ms / P50 192.48 ms | `bench_10k.json` | 10000 chunks / 40 queries，仅延迟口径 |
| 研报样本规模 | 5 份 / 176 claims / 172 引用 | `report_quality/summary.json` | 历史回归样本，用于结构校验与 guard 回归 |

## 口径与分支说明

- 四个 feature 分支独立开出、互不包含评测产物；产物缺失记 `n/a`，不算失败。合并到主干后本节所有检查自动生效。
- `MockBackend` 的词面重叠结果仅用于验证判定链路与输出 schema，**不是研报质量指标**，不参与门禁、不写入 README 指标表。
- 语义级 Claim-Evidence 指标需运行 `python eval/scripts/judge_claim_support.py --backend llm`（需 LLM 配置，离线不可复现）。
- `citation_valid_rate` / `timestamp_valid_rate` 是**引用格式与时间戳结构校验**，不等于「证据在语义上支持结论」。
