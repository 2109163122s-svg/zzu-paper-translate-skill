# 方法与技术说明（Terminology-Locked Scientific Translation）

## 1. 解决科研文献翻译的四个核心痛点

| 痛点 | 基础 Agent 常见失败 | 本 Skill 的确定性护栏 |
|-|-|-|
| **术语稳** | 术语表仅写在提示词里，长文后半段译名漂移（如 `ILC` 一会“固有淋巴细胞”一会“先天性淋巴细胞”） | `term_extract.py` 自动抽取缩写词对与高频术语生成 `glossary.json`；`qa_verify.py` 逐段正则核查所有锁定术语是否精确命中译名，违约直接报错 |
| **段落全** | 长文跨页/跨栏翻译容易跳段、合段、重复或错位 | `ingest_segment.py` 采用 12 pt 窄栏缝安全的双栏排序与全局段号 `S001..Snnn` + `[pN-bM]` 锚点，按字符上限切分携带前文语境的 `chunks/`；`qa_verify.py` 强校验段号 1:1 完整集合 |
| **关系准** | 翻译中改写小数/百分比、漏掉 `Fig. 1a` / `[12]`、公式语法损坏、丢掉 `not`/`without`/`fail to` 导致完全反义 | `protect_restore.py` 将公式/引文锁成 `⟦P001⟧` 译后原样回填；`qa_verify.py` 逐段比对数值集合、图表编号、引文编号与中英文否定极性信号 |
| **可核验** | 只交一段“看起来通顺”的译文，无法回查原文，译不准的地方含混带过 | `make_result.py` 自动输出逐段双语对照 `bilingual.md` / `bilingual.json`、段级证据 `evidence[]`、`qa_report.json` 与人工复核队列 `review_queue` |

## 2. 相对通用翻译方案的边界对比

- **对比通用机器翻译（Google/DeepL）**：通用翻译无法按论文自定义术语表强制锁定、难以保留 LaTeX 公式与双栏阅读顺序，也无法输出机器核验报告与段级溯源证据。
- **对比不加载 Skill 的基础 Agent**：基础 Agent 一次性译长文容易在后半段丢段、漂移术语、漏否定词且无自检闭环；本 Skill 通过 0 次模型请求的确定性分段、占位符锁与 7 维 QA 核验，把模型预算集中在高质量学术表达与精准纠错上。
- **已知边界**：机器否定极性检查通过“英文否定词 ↔ 中文否定/排除信号”拦截漏译，对极少数双重否定转肯定的地道意译可能触发误报——此时译者可在该段添加 `rationale` 并在人工复核队列中确认，而非关闭核验。

## 3. 与 GitHub 开源科研翻译 Skill 的对比与借鉴

| 参考项目 | 开源亮点 | 本 Skill 的吸收与进一步增强 |
|-|-|-|
| `dptech-corp/bohrium-skills` | CLI 原生结构、环境自检（`doctor`）与渐进式 `SKILL.md` 规范 | 统一 `--probe` 环境探测、确定性退出码（`0/2/3/4`）与 `quality.json` 结构化诊断 |
| `Zaious/translate-academic-paper` | 文档预检（Document Triage）与**自包含三视图双语对照 HTML**（双语/纯中文/纯原文） | 在 `make_result.py` 中原生生成零外部依赖的 `bilingual.html`，并叠加上下文批次切片与 7 维机器 QA |
| `mylc2010/sci-translation-skill` | 全篇扫描锁定术语/缩写表、译法依据与公式引文保护 | 引入首字母对齐缩写裁剪（精度 95%+）、`⟦Pxxx⟧` 占位符无损回填、印刷编号参考文献重建与 `ONLINE METHODS` 防吞并 |
