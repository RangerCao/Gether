# Claim-Evidence 判定（离线可复现）

后端：`mock`。

> **口径说明**：`mock` 是确定性词面规则，只用于验证判定链路与输出 schema；下面的 support rate 是**词面重叠代理值，不是研报质量指标**，不参与门禁、不写入 README 指标表。语义级质量指标请运行 `--backend llm`。

| task | claims | supported | partial | unsupported | contradicted | no evidence | support rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| 059254f0 | 4 | 0 | 0 | 2 | 0 | 2 | 0.00% |
| 15cfa81d | 44 | 0 | 5 | 22 | 13 | 4 | 11.36% |
| 18f0ad2f | 43 | 1 | 3 | 19 | 6 | 14 | 9.30% |
| 4233f903 | 44 | 0 | 1 | 26 | 0 | 17 | 2.27% |
| bf850d3f | 2 | 0 | 0 | 1 | 0 | 1 | 0.00% |
| dc931998 | 83 | 0 | 6 | 28 | 9 | 40 | 7.23% |

合计 220 条 claim，词面重叠代理 support rate 7.27%（非质量指标）
