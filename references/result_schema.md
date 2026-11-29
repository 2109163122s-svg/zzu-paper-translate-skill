# 数据契约说明（segments.json / glossary.json / qa_report.json / result.json）

## 1. `segments.json`（由 `ingest_segment.py` 生成）
每段对象包含：
- `seg_id`：全局顺序段号（`S001`, `S002`, …）
- `anchor`：页级区块锚点（`p1-b1`, `p2-b4`, …）
- `page`、`bbox`、`type`（`heading|paragraph|caption|reference`）、`section`、`source_origin`（`text|ocr`）
- `source_text`：归一化且完成断词还原的原文段落
- `entities`：`{numbers, fig_refs, citations, formulas, negations, limiters}`
- 可选：`continues_to` / `continued_from`（跨页段落续接关系）

## 2. `glossary.json`（由 `term_extract.py` 生成）
```json
{
  "schema": "weekly-skill.glossary/1",
  "total_terms": 24,
  "locked_terms": 12,
  "terms": [
    {"source": "innate lymphoid cells", "acronym": "ILCs", "target": "固有淋巴细胞", "locked": true, "origin": "provided"}
  ]
}
```

## 3. `qa_report.json`（由 `qa_verify.py` 生成）
- `all_passed`（bool）、`error_count`、`warning_count`
- `metrics`：`segment_completeness`、`glossary_consistency`、`numeric_fidelity`、`citation_preservation`、`figure_ref_preservation`、`negation_preservation`
- `errors[]`：每条含 `seg_id`、`page`、`anchor`、`code` 与具体缺失/违约细节
- `review_queue[]`：OCR 段落或译者标记 `uncertain: true` 的需人工确认清单

## 4. `/app/output/result.json`（由 `make_result.py` 生成）
- 必须包含 `case_id` 及 `/input/case.json` 中 `output_contract` 声明的全部字段；
- 通用护栏字段：`status`（`success|partial|undeterminable|refused|failed`）、`status_reason`、`sources`、`evidence[]`（每段含 `field`/`page`/`block`/`quote`）、`uncertainty[]`、`not_reported[]`、`conflicts[]`、`qa_summary`、`artifacts`（指向 `bilingual.md`、`bilingual.json`、`glossary.json`、`qa_report.json`）、`change_log`。
