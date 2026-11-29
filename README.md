# 阅读03｜文献翻译 Skill（weekly-skill）

面向科研文献高保真翻译与双语段落对照的 Agent Skill，适用于玻尔产品周赛「阅读03｜文献翻译」（`product-arena-01-5a9928c1`）及通用学术文献翻译与核验流水线。

## 1. 目录结构

```text
submission/
├── SKILL.md                      # Agent 入口：YAML frontmatter、7 步流程、预算控制与自查清单
├── README.md                     # 本说明文档
├── environment/
│   └── resources.yaml            # 评测环境依赖与文件清单（遵循 Harbor 资源约定）
├── scripts/
│   ├── ingest_segment.py         # 12pt窄栏双栏PDF/MD/TXT分段器 + 批次切片 + 受保护实体抽取
│   ├── term_extract.py           # 领域缩写/高频术语抽取 + 外部术语表合并锁定
│   ├── protect_restore.py        # 公式/代码/URL/引文占位符保护（⟦P001⟧）与无损回填
│   ├── qa_verify.py              # 7维确定性译文核验器（漏段/术语/双向数值/图号/引文/否定极性/强限定词/未译）
│   ├── make_result.py            # 双语对照导出（bilingual.md/html/json）+ 自适应 output_contract 校验与诚实状态机
│   ├── selftest.py               # 22项自动化回归与对抗核验测试（零二进制依赖）
│   └── benchmark_compare.py      # 本地分段/术语/受保护实体基准测试脚本
├── references/
│   ├── method.md                 # 核心方法与通用翻译方案边界对比
│   ├── failure_modes.md          # 扫描件/加密/图片表格/残缺/术语冲突/超时处置手册
│   ├── result_schema.md          # segments.json、glossary.json、qa_report.json 与 result.json 契约
│   └── benchmark_results.md      # 本地公开论文实测数据（非平台正式案例）
└── examples/
    └── minimal_example.md        # 最小调用示例（明确标明为示意输出）
```

## 2. 依赖与快速自查

- **Python 3.9+**（纯标准库即可运行 Markdown/TXT 翻译流程与全部 QA 核验脚本）
- **PDF 输入可选后端**：`PyMuPDF`（推荐）→ `pdftotext`；扫描页可选 `tesseract` OCR。
- 一键运行 22 项回归与对抗测试：
```bash
python3 scripts/selftest.py
```

## 3. 维护信息

- 协议版本：`weekly-skill/translate 7.1.0`
- 自动化自测：`python3 scripts/selftest.py`（22 项回归与对抗测试，含 `5→15` 独立数字 token 检查、品系标识符 `C57BL/6` 防误报、强限定词 `only` 提醒、`--sections`/`--pages` 局部区间裁剪、`uncertainty` 不阻断 `success`、超长段 `split_from` 句边界切分、长图注保型、自包含三视图 `bilingual.html`、加密 PDF `rc=2` 与 `ONLINE METHODS` 救援）
- 本地实测基准：见 `references/benchmark_results.md`
- 提交合规：全部为 UTF-8 纯文本文件，无软链、无二进制文件、无预制正式案例答案。
