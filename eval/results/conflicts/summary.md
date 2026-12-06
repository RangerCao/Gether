# 主动反证检索 / 冲突裁决基准评测

数据集：`eval/datasets/conflict_pairs.json` v1，8 组标注配对。
纯离线确定性评测：不调用 LLM / 向量索引 / 运行中服务。
正向 case 除检出冲突外，还要求 `type` 与标注一致。

| case | topic | 期望 | 检出 | 冲突数 | 类型 | 期望类型 | 账本 rebut/mixed | 正确 |
|---|---|---|---:|---:|---|---|---|---|
| numeric-01 | 新能源车销量增速 | 是 | 是 | 1 | numeric_mismatch | numeric_mismatch | 是 | ✓ |
| stance-01 | AI 编程工具效率 | 是 | 是 | 1 | direct_contradiction | direct_contradiction | 是 | ✓ |
| negation-01 | 远程办公满意度 | 是 | 是 | 1 | direct_contradiction | direct_contradiction | 是 | ✓ |
| qualifier-01 | 产能提升时间 | 是 | 是 | 1 | time_diff | time_diff | 是 | ✓ |
| negative-same-video-01 | 同视频内不构成跨来源冲突 | 否 | 否 | 0 | - | - | 否 | ✓ |
| negative-unrelated-01 | 主题不相干的负面句不算反证 | 否 | 否 | 0 | - | - | 否 | ✓ |
| negative-same-stance-01 | 同立场的补充证据不算反证 | 否 | 否 | 0 | - | - | 否 | ✓ |
| multi-rebut-01 | 一段支持对应多个反驳来源 | 是 | 是 | 1 | numeric_mismatch | numeric_mismatch | 是 | ✓ |

## 汇总

| 指标 | 值 |
|---|---:|
| TP / FP / FN / TN | 5 / 0 / 0 / 3 |
| Precision | 100.0% |
| Recall | 100.0% |
| Accuracy | 100.0% |
| 冲突类型准确率 | 8/8 |
| 检出冲突的 case 中账本含 rebut/mixed | 5/5 |
| 反方 claim 引用真实证据 | 5/5 |

门禁：precision >= 75%，recall >= 75%。
