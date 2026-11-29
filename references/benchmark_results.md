# 本地实测基准报告（Benchmark Results）

> **重要声明**：以下全部数据来自本地公开论文与合成夹具的实测复跑（`scripts/selftest.py` 与 `scripts/benchmark_compare.py`），**不是平台正式案例的答案或成绩**。

## 1. 公开论文分段、图内碎片过滤与参考文献重建实测（`weekly-skill/translate 5.0.0`，参数 `--max-chars 3200 --skip-refs`，0 次模型请求）

| 样本 | 来源 / 版本 / SHA256 前 8 位 | 页数 | 分段耗时 | 总段数 | 过滤图内标签 | 章节标题 | 可译正文段（中位） | 参考文献重建 | 批次数 (`--skip-refs`) | `bilingual.md` MISSING 行 |
|-|-|-|-|-|-|-|-|-|-|-|
| `NatCommun 2020 circKcnt2` | Nature Communications 2020 (`s41467-020-16952-x`), `sha256:ce4bab9f` | 14 | **~1.5 s** | 680 | **352** | **8**（含完整 `Results`） | 251（45 字） | **56 / 56** | 26 | **0** |
| `Attention Is All You Need` | arXiv `1706.03762` (15p 版), `sha256:7e7171bc` | 15 | **~1.4 s** | 365 | **110** | 完整 | 194 | 完整 | 10 | **0** |

> 首字下沉校验：`NatCommun 2020 circKcnt2` 第 2 页首段 28 pt 下沉字母 `I` 成功回收，恢复为 `"Innate lymphoid cells (ILCs) mainly reside..."`。

## 2. 14 项回归与对抗核验测试（`scripts/selftest.py`）

运行 `python3 scripts/selftest.py`（零二进制依赖），**14/14 项全通过**：
1. Markdown 确定性分段与全局段号 `S001..Snnn`；
2. 12 pt 窄栏缝双栏 PDF 阅读顺序无交错；
3. 自动缩写/术语抽取与外部种子术语表合并锁定；
4. 公式 `$L = \sum_i w_i x_i^2$` 与引文 `[12]` 占位符保护（`⟦P001⟧`）及无损回填；
5. 对抗拦截：漏译段落（`missing_segment`，rc=1）；
6. 对抗拦截：复数/缩写术语违约（锁定 `ILC3` 匹配 `ILC3s`，允许缩写保留，错译拦截，rc=1）；
7. 对抗拦截：子串陷阱数值篡改（`5 mg/kg` → `15 mg/kg`，`number_mismatch` + `number_unsupported`，rc=1）；
8. 对抗拦截：编造额外数字（`number_unsupported`，rc=1）；
9. 对抗拦截：丢失否定词（`negation_dropped`，rc=1）与英文未译抄录（`untranslated_text`，rc=1）；
10. 状态机收敛：全部可译段译完且 QA 全过时，自动由 `partial` 升级为 `status: "success"`；
11. 未跑 QA 禁升 `success`：`finalize` 不传 `--qa` 时严格停留在 `partial`，绝不虚称已通过 QA；
12. 双语产物完整性：`bilingual.md` / `bilingual.json` 自动跳过 `figure_label` 与 `--skip-refs` 参考文献，0 行 `MISSING`；
13. 契约空值强拦截：`output_contract` 必填字段为 `null` 且未列入 `not_reported` 时，`validate` 一律报 `valid: false`（rc=1）；
14. `not_reported` 显式申报未知契约键时 `validate` 放行。
