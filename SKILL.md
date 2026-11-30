---
name: weekly-skill
description: Terminology-locked, segment-aligned scientific literature translation skill with deterministic QA verification. Use whenever a task requires translating academic papers or technical sections (PDF, Markdown, or text) into faithful bilingual outputs while enforcing consistent terminology, preserving numbers/units/formulas/figure labels/citations/negation polarity, and providing segment-level evidence and uncertainty records.
---

# 文献翻译 Skill（Terminology-Locked Scientific Translation）

本 Skill 用于科研文献的高保真翻译与双语对照生成，围绕**术语稳、段落全、关系准、可核验**四个核心目标，将大模型翻译包裹在零模型请求的确定性护栏之中：
1. **版面感知分段与区间裁剪**（`ingest_segment.py`）：支持 12 pt 窄栏缝双栏 PDF / Markdown / TXT，生成全局段号 `S001..Snnn` + 页码 + 区块锚点 `[pN-bM]`，支持 `--pages` / `--sections` 精准选定翻译区间与 `--skip-refs` 跳过参考文献，自动按句边界切分超长段（`split_from`）并过滤图内面板标签，携带前文语境切分翻译批次（`chunks/`）。
2. **术语抽取与首字母对齐锁定**（`term_extract.py`）：按首字母对齐裁剪精准抽取缩写词对（剥除前导动词/介词）与高频领域术语，合并输入自带术语表生成 `glossary.json`。
3. **公式与引文占位符保护**（`protect_restore.py`）：将 `$...$`、`$$...$$`、代码、URL、`[12]` 引文锁成不可变占位符 `⟦P001⟧`，译后原样回填。
4. **7 维机器译文核验**（`qa_verify.py`）：确定性检查**段落完整性、术语一致性、双向独立数字保真（防 `5→15` 篡改与编造数字，豁免 `C57BL/6` 等品系标识符）、图表号/公式/引文保真、否定极性保留、强限定词（`only`/`unless`/`at least`）漏译提醒、未译残留与占位符泄漏**，不合格直接报错并输出违约段号与人工复核清单 `review_queue`。
5. **双语产物与诚实状态机**（`make_result.py`）：先 `init` 落盘 `partial` 骨架防超时，再 `finalize` 生成 `bilingual.md`、`bilingual.json`、`glossary.json`、`qa_report.json` 与符合 `/input/case.json` 全部 `output_contract` 字段的 `/app/output/result.json`（未跑 `--qa` 严禁升级 `success`；QA 通过且已诚实声明 `uncertainty` 时收敛 `success` 并在 `status_reason` 注明不确定项条数）。

## 路径与预算原则（64 请求 / 900 秒 / 16384 token）

- Skill 目录：`SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}`
- 输入目录：`/input/case.json`、`/input/task.md` 及实际文献文件（**始终以实际文件为准，不按标签臆测**）
- 工作目录：`/app/work`；最终输出目录：`/app/output`
- **先落盘、再完善**：第 1 步即写入合法 `status: "partial"` 骨架，防止长文超时交白卷。
- **诚实声明**：扫不清、原文残缺、术语多义拿不准的段落，在该段写入 `"uncertain": true` 及 `"uncertainty_note"`，自动归入 `review_queue` 与 `uncertainty`，绝不含混或编造。

## 7 步执行流程

### 第 1 步：读取任务边界并初始化骨架（预算 ≤ 4 次请求）
1. 读取 `/input/task.md` 与 `/input/case.json`，确认：`case_id`、待译文件与段落区间、目标语言、是否附带术语表、`output_contract` 字段。
2. 探测环境并初始化 `/app/output/result.json` 骨架：
```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
mkdir -p /app/work /app/output
python3 "$SKILL_DIR/scripts/ingest_segment.py" --probe > /app/work/env_probe.json
python3 "$SKILL_DIR/scripts/make_result.py" init --case /input/case.json --out /app/output/result.json
```

### 第 2 步：版面感知分段与术语表初始化（预算 ≤ 4 次请求）
```bash
# 常规整篇翻译（不要求译参考文献时加 --skip-refs；长文建议 --max-chars 4500 减少批次轮数）
python3 "$SKILL_DIR/scripts/ingest_segment.py" <INPUT_FILE> --out /app/work/ingest --max-chars 4500 --skip-refs
# 若任务仅要求翻译指定页码或章节区间，务必加 --pages 或 --sections 精准裁剪，绝不浪费预算：
# python3 "$SKILL_DIR/scripts/ingest_segment.py" <INPUT_FILE> --out /app/work/ingest --sections "Abstract,Introduction,Methods" --skip-refs
python3 "$SKILL_DIR/scripts/term_extract.py" /app/work/ingest/segments.json \
  --case /input/case.json --out /app/work/glossary.json
```
阅读 `/app/work/glossary.json`，为关键领域术语补全标准中文译名并将 `"locked": true`，保证全篇（标题、摘要、正文、图注、结论）统一执行；若某术语带英文缩写（如 `acronym: "ILC3"`）且后文允许保留缩写，可保持 `acronym` 字段或写入 `target_aliases: ["ILC3"]`，`qa_verify.py` 将自动放行该缩写而不误报。

### 第 3 步：占位符保护（预算 ≤ 2 次请求）
若文献含大量 LaTeX 公式或 `[N]` 引文，先用 `protect_restore.py` 锁定不可变片段：
```bash
python3 "$SKILL_DIR/scripts/protect_restore.py" protect /app/work/ingest/segments.json \
  --out /app/work/segments_masked.json --map /app/work/placeholder_map.json
```

### 第 4 步：按批次逐段翻译（预算 ≤ 28 次请求）
依次读取 `/app/work/ingest/chunks/C01.json` …（携带前文语境 `prev_context` 与已锁定的 `glossary.json`），将译文写入 `/app/work/translations_raw.json`，格式为：
```json
{
  "translations": [
    {"seg_id": "S001", "target_text": "...", "rationale": "可选译法依据"},
    {"seg_id": "S002", "target_text": "...", "uncertain": false}
  ]
}
```
翻译硬约束（全部为可判定规则，不得违背）：
- 严格 1:1 保持 `seg_id`，不合并、不跳段、不重复；
- 严格使用 `glossary.json` 中已锁定译名，保留所有 `⟦Pxxx⟧` 占位符、独立数字（严禁 `5 mg` 截断自 `15 mg`）、比较符方向（`p < 0.05` 不得翻转为 `p > 0.05`）、单位、图表号（`Fig. 1a` → `图 1a`）与否定极性；
- `evidence[].quote` 必须为原文完整片段（`match_mode: "exact"`），严禁按字符数硬截断。

### 第 5 步：占位符回填与 7 维机器核验（预算 ≤ 12 次请求，最多回炉 2 轮）
```bash
python3 "$SKILL_DIR/scripts/protect_restore.py" restore /app/work/translations_raw.json \
  --map /app/work/placeholder_map.json --out /app/work/translations.json --strict

python3 "$SKILL_DIR/scripts/qa_verify.py" /app/work/ingest/segments.json /app/work/translations.json \
  --glossary /app/work/glossary.json --out /app/work/qa_report.json --strict
```
若 `qa_verify.py --strict` 返回退出码 1，按 `qa_report.json` 中的 `errors[]`（`missing_segment` / `glossary_violation` / `number_mismatch` / `number_unsupported` / `citation_missing` / `figure_ref_missing` / `negation_dropped` / `untranslated_text` / `placeholder_leak`）精准定向修正对应 `seg_id`，然后重跑核验；对 `warnings[]` 中的 `qualifier_missing` 按需人工复核强限定词译法。

### 第 6 步：组装双语产物、最终 `result.json` 并校验（预算 ≤ 4 次请求）
```bash
python3 "$SKILL_DIR/scripts/make_result.py" finalize \
  --case /input/case.json \
  --segments /app/work/ingest/segments.json \
  --translations /app/work/translations.json \
  --glossary /app/work/glossary.json \
  --qa /app/work/qa_report.json \
  --answers /app/work/answers.json \
  --out /app/output/result.json

python3 "$SKILL_DIR/scripts/make_result.py" validate \
  --case /input/case.json --result /app/output/result.json
```
若 `/input/case.json` 包含自定义 `output_contract` 字段（如 `review_notes`），在 `/app/work/answers.json` 中如实填充，或若原文未报告则将该字段名列入 `not_reported`，确保 `validate` 返回 `valid: true`。

### 第 7 步：交付前自查清单
- `/app/output/result.json` 合法 JSON，含 `case_id`、全部 `output_contract` 字段（未知字段按类型安全兜底并记入 `unanswered_parts[]`）以及交付物清单 `artifacts[]`，`validate` 返回 `valid: true`；
- `/app/output/bilingual.md`、`bilingual.html`（三视图交互对照）与 `bilingual.json` 段号与原文 1:1 对齐；
- `verification.checks[].status` 四态取值图例：`pass`（通过）、`warn`（有疑点但不阻断，已在 `uncertainty` 留痕）、`fail`（硬错误阻断）、`skipped`（前置条件缺失，非本项失败）；
- `qa_report.json` 中 7 维指标达标（已诚实声明 `uncertainty` 时仍收敛 `success` 并在 `status_reason` 注明条数）。

## 参考文档与示例
- 核心方法与边界对比：`references/method.md`
- 异常识别与处置手册：`references/failure_modes.md`
- 数据契约说明：`references/result_schema.md`
- 本地实测基准：`references/benchmark_results.md`
- 最小调用示例（示意输出）：`examples/minimal_example.md`、`examples/result.example.json`
