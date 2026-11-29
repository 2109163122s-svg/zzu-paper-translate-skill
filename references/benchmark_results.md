# 本地实测基准报告（Benchmark Results）

> **重要声明**：以下全部数据来自本地公开论文与合成夹具的实测复跑（`scripts/selftest.py` 与 `scripts/benchmark_compare.py --runs 3 --baseline`），**不是平台正式案例的答案或成绩**。

## 1. 公开论文分段、噪声过滤、术语抽取与批次数实测（`weekly-skill/translate 7.1.0`，统一参数 `--max-chars 4500 --skip-refs`，0 次模型请求）

复现命令：`python3 scripts/benchmark_compare.py --runs 3 --baseline <PDF>`（Windows / Python 3.12 / PyMuPDF）

| 样本 | 来源 / 版本 / SHA256 前 8 位 | 页数 | 分段耗时 | 总段数 | 干净正文段 / 残余 `<20` 字无标点段 | 题注 | 参考文献重建 | 过滤图内标签 | 批次数 (`4500`) | 告警 |
|-|-|-|-|-|-|-|-|-|-|-|
| `NatCommun 2020 circKcnt2` | Nature Communications 2020 (`s41467-020-16952-x`), `sha256:ce4bab9f` | 14 | **1.437 s** (`1.393–1.513 s`, n=3) | 675 | **191 / 4** | **7 / 7** | **56 / 56** | **412** | **18** | 无 (`[]`) |
| `Cell Mol Immunol 2021 circZbtb20` | Cellular & Molecular Immunology 2021 (13p，含裸标签三段向前向后合并) | 13 | **~1.45 s** | **197** | **98 / 1** | **8**（Fig.1–6 标题完整 + 2 表） | **60 / 60** | **23** | **16** | 无 (`[]`) |
| `Nat Immunol 2017 lncKdm2b` | Nature Immunology 2017 (12p，含 `ONLINE METHODS` 救援与末 4 条文献二次分型) | 12 | **~1.46 s** | **630** | **69 / 0** | **6 / 6**（含 2,201 字 Fig.1） | **54 / 54** | **494** | **14** | 无 (`[]`) |
| `Attention Is All You Need` | arXiv `1706.03762` (15p 版), `sha256:7e7171bc` | 15 | **1.368 s** (`1.314–1.401 s`, n=3) | 323 | **160 / 43** | **10** | 完整 | **89** | **7** | `unreadable_page` |

> 首字下沉校验：`NatCommun 2020 circKcnt2` 第 2 页首段 28 pt 下沉字母 `I` 成功回收，恢复为 `"Innate lymphoid cells (ILCs) mainly reside..."`。

## 2. 22 项回归与对抗核验测试（`scripts/selftest.py`）

运行 `python3 scripts/selftest.py`（零二进制依赖），**22/22 项全通过**（含上述 20 项及新增：21. `2,250` 字长多面板 `Figure 1` 图注稳定保持 `caption` 并安全分片；22. 自动生成自包含三视图 `bilingual.html` 并在 `bilingual.md` 标出 `split_part`）：
1. Markdown 确定性分段与全局段号 `S001..Snnn`；
2. 12 pt 窄栏缝双栏 PDF 阅读顺序无交错；
3. 自动缩写/术语抽取与外部种子术语表合并锁定；
4. 公式 `$L = \sum_i w_i x_i^2$` 与引文 `[12]` 占位符保护（`⟦P001⟧`）及无损回填；
5. 对抗拦截：漏译段落（`missing_segment`，rc=1）；
6. 对抗拦截：复数/缩写术语违约（锁定 `ILC3` 匹配 `ILC3s`，允许缩写保留，错译拦截，rc=1）；
7. 对抗拦截：子串陷阱数值篡改（`5 mg/kg` → `15 mg/kg`，`number_mismatch` + `number_unsupported`，rc=1）；
8. 对抗拦截：编造额外数字（`number_unsupported`，rc=1）；
9. 对抗拦截：丢失否定词（`negation_dropped`，rc=1）与英文未译抄录（`untranslated_text`，rc=1）；
10. 未跑 QA 禁升 `success`：`finalize` 不传 `--qa` 时严格停留在 `partial`；
11. 全链路通过 `qa_verify --strict` → 自动收敛 `success`、`bilingual.md` 0 行 `MISSING`、`validate` 拦截空必填字段；
12. `ONLINE METHODS` 在参考文献后自动退出 `in_refs`，不被吞并；
13. 局部区间翻译（`--sections Methods`）：仅区间内段落进入 `chunks/`，`qa_verify` 与 `bilingual.md` 零 `MISSING`；
14. 首字母对齐缩写裁剪：`recruits the nucleosome remodeling deacetylase (NuRD)` → `nucleosome remodeling deacetylase`；
15. 强限定词漏译提醒（`only` 缺中文限定词 → `qualifier_missing` warning + `review_queue`）且 `C57BL/6` 不触发数字误报；
16. 声明 `uncertainty` 不阻断 `success`：QA 全过且存在 `review_queue` 时仍收敛 `status: "success"` 并写明不确定项条数；
17. 字典式契约键 `notes` 不再被元数据黑名单忽略（`notes: null` 时 `validate` 返回 `valid: false`，rc=1）；
18. 纯文本 `.txt`（无 `#` 号）通过 `HEADING_RE` 还原章节树；
19. 超长单段自动按句边界切分（带 `split_from` 标记），零 `chunk_oversized` 告警；
20. 加密 PDF（AES-256 密码保护）平稳返回退出码 `2` 并落盘 `quality.json`（`fatal: "encrypted"`）。

## 3. 同论文、同解析、同预算可复跑确定性对照（`benchmark_compare.py --runs 3 --baseline`）

| 评测指标 | 原始 PyMuPDF / 无护栏基线 | `weekly-skill/translate 7.1.0` | 实测增益 |
|-|-|-|-|
| `paper.pdf` `<20` 字无句末标点碎片块数 | 728 块（总 958 原始块） | **4 块**（总 191 正文段） | **-99.5% 碎片** |
| `attn.pdf` `<20` 字无句末标点碎片块数 | 307 块（总 519 原始块） | **43 块**（总 160 正文段） | **-86.0% 碎片** |
| `paper.pdf` 14 页全篇翻译批次数（v4 `--max-chars 3200` vs v7.1 净化+`--max-chars 4500`） | 29 批（含 2 批超限告警） | **18 批（0 告警）** | **-37.9% 请求轮次** |
| 6 类对抗翻译错误拦截率（漏段、术语违约、5→15 篡改、编造数字、丢否定、未译抄录） | 0 / 6（0%） | **6 / 6（100%，`qa_verify --strict` 全部 rc=1）** | **+100 pp** |
