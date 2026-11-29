# 最小调用示例（示意输出，非正式案例结果）

> **声明**：以下输入、命令与输出均为**虚构的最小示意示例**，仅用于演示接口与完整调用流程，不代表平台任何正式测试案例或成绩。

## 1. 示意输入

- `/input/case.json`：
```json
{
  "case_id": "demo-translate-001",
  "input_file": "/input/excerpt.md",
  "glossary": {"innate lymphoid cells": "固有淋巴细胞"},
  "output_contract": {"translation": "str", "bilingual_pairs": "list", "glossary": "list"}
}
```

## 2. 调用命令

```bash
SKILL=/skills/weekly-skill

python3 "$SKILL/scripts/make_result.py" init --case /input/case.json --out /app/output/result.json
python3 "$SKILL/scripts/ingest_segment.py" /input/excerpt.md --out /app/work/ingest
python3 "$SKILL/scripts/term_extract.py" /app/work/ingest/segments.json --case /input/case.json --out /app/work/glossary.json
python3 "$SKILL/scripts/protect_restore.py" protect /app/work/ingest/segments.json \
  --out /app/work/segments_masked.json --map /app/work/placeholder_map.json
# (Agent translates chunks into /app/work/translations_raw.json)
python3 "$SKILL/scripts/protect_restore.py" restore /app/work/translations_raw.json \
  --map /app/work/placeholder_map.json --out /app/work/translations.json --strict
python3 "$SKILL/scripts/qa_verify.py" /app/work/ingest/segments.json /app/work/translations.json \
  --glossary /app/work/glossary.json --out /app/work/qa_report.json --strict
python3 "$SKILL/scripts/make_result.py" finalize --case /input/case.json \
  --segments /app/work/ingest/segments.json --translations /app/work/translations.json \
  --glossary /app/work/glossary.json --qa /app/work/qa_report.json \
  --answers /app/work/answers.json --out /app/output/result.json
python3 "$SKILL/scripts/make_result.py" validate --case /input/case.json --result /app/output/result.json
```

## 3. 示意输出（`/app/output/bilingual.md` 节选，非正式案例结果）

```markdown
### S002 · Page 1 · `p1-b2` (paragraph)
- **原文**：Innate lymphoid cells (ILCs) do not require adaptive receptors and reduce score by 42.5% (Fig. 1a) [12].
- **译文**：固有淋巴细胞（ILCs）不需要适应性受体，并将评分降低了 42.5%（图 1a）[12]。
```
