# 异常识别与处置手册（Failure Modes & Fallbacks）

| 异常类型 | 识别信号 | 处置动作 | 在 `result.json` 中的声明方式 |
|-|-|-|-|
| **加密 PDF（需口令）** | `ingest_segment.py` 返回退出码 `2`，`quality.json` 含 `fatal: "encrypted"` | 不尝试破解；通过 `make_result.py finalize --answers '{"status":"refused","status_reason":"encrypted PDF requires password"}'` 落盘并终止 | `status: "refused"`，`validate` 返回 `valid: true` |
| **无文字层扫描件 / 模糊页** | `unreadable_page` 告警，生成 `flagged_pages/page_N.png` | 自动调用 `tesseract` OCR 并标记 `source_origin: "ocr"`；无 OCR 时保留未读页 PNG 并注明页码 | OCR 段与未读页自动并入 `uncertainty[]` / `review_queue`；其余已译段全过 QA 时收敛 `status: "success"` 并在 `status_reason` 写明不确定项条数 |
| **公式或表格为图片** | 原文仅有 `Table N` / `Fig. N` 题注而无对应文本 | 翻译题注并保留编号，严禁凭空编造图片内数值或公式 | 在该段写入 `"uncertain": true` 与 `uncertainty_note`，写入 `uncertainty` |
| **占位符丢失或损坏** | `protect_restore.py restore --strict` 返回退出码 `1` | 定位缺失的 `⟦Pxxx⟧` 所在 `seg_id`，对照 `placeholder_map.json` 补回原公式/引文 | 在 `change_log` 记录修复动作；未修复则不得置为 `success` |
| **术语冲突 / 多义词** | 同一英文术语在不同语境下含义不同，触发 `glossary_violation` | 若确属不同学科义项，在 `glossary.json` 补充 `target_aliases` 或在 `conflicts` 说明；否则统一改回锁定译名 | 记录在 `conflicts[]` 或该段 `rationale` 中 |
| **原文残缺或语言混杂** | 源文本截断、乱码或中英混排 | 保留原文片段与锚点，仅翻译可读部分；已有中文段落保持原样并标注 | 将残缺段写入 `uncertainty` 与 `review_queue` |
| **预算或时间临近上限** | 已消耗 >50 次模型请求或 >720 秒 | 立即停止后续批次，对已完成批次运行 `qa_verify.py` 与 `make_result.py finalize` | `status: "partial"`，在 `uncertainty` 写明已译区间（如 `S001–S080`）与待续位置 |
