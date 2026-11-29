#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_result.py - initialize, assemble bilingual outputs + /app/output/result.json, and validate
against /input/case.json's output_contract.

Subcommands:
    init     --case CASE_JSON --out RESULT_JSON
    finalize --case CASE_JSON --segments SEGMENTS_JSON --translations TRANS_JSON
             --out RESULT_JSON [--glossary GLOSSARY_JSON] [--qa QA_JSON]
             [--answers ANSWERS_JSON] [--out-dir OUTPUT_DIR]
    validate --case CASE_JSON --result RESULT_JSON
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

VALID_STATUSES = {"success", "partial", "undeterminable", "refused", "failed"}
PLACEHOLDER_RE = re.compile(r"⟦P\d+⟧|\b(TODO|TBD|FIXME|PLACEHOLDER|INSERT_HERE)\b", re.I)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def extract_contract_keys(case: dict) -> list[str]:
    oc = case.get("output_contract")
    if oc is None:
        return []
    if isinstance(oc, list):
        out = []
        for it in oc:
            if isinstance(it, str):
                out.append(it)
            elif isinstance(it, dict) and (it.get("name") or it.get("field") or it.get("key")):
                out.append(str(it.get("name") or it.get("field") or it.get("key")))
        return out
    if isinstance(oc, dict):
        if isinstance(oc.get("properties"), dict):
            return list(oc["properties"].keys())
        if isinstance(oc.get("required_fields"), list):
            return [str(x) for x in oc["required_fields"]]
        if isinstance(oc.get("fields"), list):
            return extract_contract_keys({"output_contract": oc["fields"]})
        if isinstance(oc.get("fields"), dict):
            return list(oc["fields"].keys())
        meta = {"schema", "description", "version", "format"}
        return [k for k in oc.keys() if k not in meta]
    return []


def case_id_of(case: dict) -> str:
    return str(case.get("case_id") or case.get("id") or "unknown_case")


def base_skeleton(case: dict) -> dict:
    res = {
        "case_id": case_id_of(case),
        "status": "partial",
        "status_reason": "initialized partial skeleton before translation completes",
        "sources": [],
        "evidence": [],
        "uncertainty": [],
        "not_reported": [],
        "conflicts": [],
        "artifacts": {},
        "qa_summary": {},
        "change_log": [],
    }
    for k in extract_contract_keys(case):
        res.setdefault(k, None)
    return res


def render_bilingual_md(segments: list[dict], trans_by_id: dict, glossary: dict | None, skip_refs: bool = False) -> str:
    lines = ["# 双语对照译文（Bilingual Aligned Translation）", ""]
    if glossary and glossary.get("terms"):
        locked = [t for t in glossary["terms"] if t.get("locked") and t.get("target")]
        if locked:
            lines.extend(["## 锁定术语表（Locked Glossary）", "", "| 原文术语 | 锁定译名 | 备注 |", "|-|-|-|"])
            for t in locked:
                lines.append(f"| {t['source']} | {t['target']} | {t.get('origin', '')} |")
            lines.append("")
    lines.append("## 逐段双语对照（Segment-by-Segment Alignment）\n")
    skipped_fig_labels = 0
    skipped_refs = 0
    skipped_out_of_scope = 0
    for s in segments:
        if not s.get("in_scope", True):
            skipped_out_of_scope += 1
            continue
        if s.get("type") == "figure_label":
            skipped_fig_labels += 1
            continue
        if skip_refs and s.get("type") == "reference":
            skipped_refs += 1
            continue
        sid = s["seg_id"]
        it = trans_by_id.get(sid)
        tgt = (it.get("target_text") or "").strip() if it else "[未译 / MISSING]"
        note = (it.get("note") or it.get("rationale") or "").strip() if it else ""
        split_tag = f" · 分片 {s['split_part']}" if s.get("split_part") else ""
        lines.append(f"### {sid} · Page {s['page']} · `{s['anchor']}` ({s['type']}{split_tag})")
        lines.append(f"- **原文**：{s['source_text']}")
        lines.append(f"- **译文**：{tgt}")
        if note:
            lines.append(f"- **译法依据/说明**：{note}")
        lines.append("")
    if skipped_fig_labels or skipped_refs or skipped_out_of_scope:
        notes = []
        if skipped_fig_labels:
            notes.append(f"{skipped_fig_labels} 个图内标签（`figure_label`）")
        if skipped_refs:
            notes.append(f"{skipped_refs} 条参考文献（`--skip-refs` 模式）")
        if skipped_out_of_scope:
            notes.append(f"{skipped_out_of_scope} 段非选定区间内容（`selected_scope`）")
        lines.append(f"> 注：已自动过滤 {'、'.join(notes)}，不参与正文翻译。\n")
    return "\n".join(lines)


def render_bilingual_html(segments: list[dict], trans_by_id: dict, glossary: dict | None, skip_refs: bool = False) -> str:
    """Render self-contained bilingual HTML with 3-way view toggle (Bilingual / Chinese / Original)."""
    import html as _h
    rows = []
    for s in segments:
        if not s.get("in_scope", True) or s.get("type") == "figure_label":
            continue
        if skip_refs and s.get("type") == "reference":
            continue
        sid = s["seg_id"]
        it = trans_by_id.get(sid) or {}
        tgt = (it.get("target_text") or "").strip() or "[未译 / MISSING]"
        note = (it.get("note") or it.get("rationale") or "").strip()
        unc = bool(it.get("uncertain"))
        split_tag = f" · 分片 {s['split_part']}" if s.get("split_part") else ""
        cls = "seg unc" if unc else "seg"
        note_html = f'<div class="note">译法依据：{_h.escape(note)}</div>' if note else ""
        rows.append(
            f'<div class="{cls}" id="{_h.escape(sid)}">'
            f'<div class="meta"><b>{_h.escape(sid)}</b> · p.{s["page"]} · <code>{_h.escape(s["anchor"])}</code> · {_h.escape(s["type"])}{_h.escape(split_tag)}</div>'
            f'<div class="cols"><div class="src">{_h.escape(s["source_text"])}</div>'
            f'<div class="tgt">{_h.escape(tgt)}{note_html}</div></div></div>'
        )
    gl_rows = ""
    if glossary and glossary.get("terms"):
        locked = [t for t in glossary["terms"] if t.get("locked") and t.get("target")]
        if locked:
            tr_html = "".join(
                f"<tr><td>{_h.escape(t['source'])}</td><td><b>{_h.escape(t['target'])}</b></td><td>{_h.escape(t.get('origin', ''))}</td></tr>"
                for t in locked
            )
            gl_rows = f"<details class='gloss'><summary>锁定术语表（{len(locked)} 条）</summary><table><tr><th>原文术语</th><th>锁定译名</th><th>来源</th></tr>{tr_html}</table></details>"
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>Bilingual Translation</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:1160px;margin:24px auto;padding:0 16px;color:#1f2937;line-height:1.65}"
        ".bar{position:sticky;top:0;background:#fff;padding:10px 0;border-bottom:1px solid #e5e7eb;display:flex;gap:8px;align-items:center}"
        "button{padding:6px 12px;border:1px solid #d1d5db;border-radius:6px;background:#f9fafb;cursor:pointer}button.on{background:#2563eb;color:#fff;border-color:#2563eb}"
        ".seg{border:1px solid #e5e7eb;border-radius:8px;margin:12px 0;padding:12px}.seg.unc{border-color:#f59e0b;background:#fffbeb}"
        ".meta{font-size:12px;color:#6b7280;margin-bottom:8px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}"
        "body.zh .cols{grid-template-columns:1fr}body.zh .src{display:none}body.en .cols{grid-template-columns:1fr}body.en .tgt{display:none}"
        ".note{margin-top:6px;font-size:12px;color:#4b5563;background:#f3f4f6;padding:4px 8px;border-radius:4px}"
        ".gloss{margin:12px 0;padding:8px 12px;border:1px solid #e5e7eb;border-radius:8px}table{width:100%;border-collapse:collapse;margin-top:8px}"
        "th,td{border:1px solid #e5e7eb;padding:6px 8px;text-align:left;font-size:13px}</style></head>"
        "<body><div class='bar'><strong>双语对照译文</strong>"
        "<button class='on' onclick='setMode(\"bi\",this)'>双语对照</button>"
        "<button onclick='setMode(\"zh\",this)'>仅中文</button>"
        "<button onclick='setMode(\"en\",this)'>仅原文</button></div>"
        f"{gl_rows}{''.join(rows)}"
        "<script>function setMode(m,b){document.body.className=m==='bi'?'':m;document.querySelectorAll('.bar button').forEach(x=>x.className='');b.className='on';}</script>"
        "</body></html>"
    )


def cmd_init(case_path: str, out_path: str):
    case = load_json(case_path)
    sk = base_skeleton(case)
    sk["change_log"].append({"at": utc_now(), "action": "init", "detail": "wrote partial result.json skeleton"})
    save_json(out_path, sk)
    print(json.dumps({"action": "init", "out": os.path.abspath(out_path), "case_id": sk["case_id"],
                      "contract_keys": extract_contract_keys(case)}, ensure_ascii=False, indent=2))
    return 0


def cmd_finalize(a):
    case = load_json(a.case)
    segs_data = load_json(a.segments)
    trans_data = load_json(a.translations)
    gloss = load_json(a.glossary) if a.glossary and os.path.exists(a.glossary) else None
    qa = load_json(a.qa) if a.qa and os.path.exists(a.qa) else None
    ans = load_json(a.answers) if a.answers and os.path.exists(a.answers) else {}

    prev = load_json(a.out) if os.path.exists(a.out) else base_skeleton(case)
    res = base_skeleton(case)
    if isinstance(prev.get("change_log"), list):
        res["change_log"] = list(prev["change_log"])

    segs = segs_data.get("segments", [])
    skip_refs = bool(getattr(a, "skip_refs", False) or segs_data.get("meta", {}).get("skip_refs", False))
    raw_items = trans_data.get("translations", trans_data if isinstance(trans_data, list) else [])
    trans_by_id = {it["seg_id"]: it for it in raw_items if isinstance(it, dict) and it.get("seg_id")}

    # Write bilingual artifacts to out_dir
    out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.out))
    os.makedirs(out_dir, exist_ok=True)
    bi_pairs = []
    for s in segs:
        sid = s["seg_id"]
        it = trans_by_id.get(sid, {})
        is_tr = s.get("in_scope", True) and (s["type"] != "figure_label") and not (skip_refs and s["type"] == "reference")
        bi_pairs.append({
            "seg_id": sid, "anchor": s["anchor"], "page": s["page"], "type": s["type"],
            "translatable": is_tr,
            "section": s.get("section"), "source_text": s["source_text"],
            "target_text": it.get("target_text"), "rationale": it.get("rationale") or it.get("note"),
        })
    save_json(os.path.join(out_dir, "bilingual.json"), {"case_id": case_id_of(case), "skip_refs": skip_refs, "pairs": bi_pairs})
    with open(os.path.join(out_dir, "bilingual.md"), "w", encoding="utf-8") as f:
        f.write(render_bilingual_md(segs, trans_by_id, gloss, skip_refs=skip_refs))
    with open(os.path.join(out_dir, "bilingual.html"), "w", encoding="utf-8") as f:
        f.write(render_bilingual_html(segs, trans_by_id, gloss, skip_refs=skip_refs))
    if gloss:
        save_json(os.path.join(out_dir, "glossary.json"), gloss)
    if qa:
        save_json(os.path.join(out_dir, "qa_report.json"), qa)

    # Overlay explicit answers (for any custom output_contract fields)
    for k, v in ans.items():
        res[k] = v
    res["case_id"] = case_id_of(case)

    # Auto-populate common translation contract fields if present and still null
    full_zh = "\n\n".join((p["target_text"] or "") for p in bi_pairs if p["target_text"])
    for k in extract_contract_keys(case):
        if res.get(k) is None:
            lk = k.lower()
            if lk in ("translation", "translated_text", "chinese_translation", "full_translation", "text", "zh_text"):
                res[k] = full_zh
            elif lk in ("bilingual", "bilingual_pairs", "aligned_segments", "segments", "pairs"):
                res[k] = bi_pairs
            elif lk in ("glossary", "terminology", "terms", "term_table") and gloss:
                res[k] = [t for t in gloss.get("terms", []) if t.get("target")]
            elif lk in ("qa", "qa_report", "verification", "quality_report", "qa_summary") and qa:
                res[k] = qa

    # Auto-populate segment-level evidence if empty
    if not res.get("evidence"):
        res["evidence"] = [
            {"field": p["seg_id"], "page": p["page"], "block": p["anchor"],
             "quote": p["source_text"][:160], "match_mode": "prefix_160" if len(p["source_text"]) > 160 else "exact"}
            for p in bi_pairs if p["target_text"]
        ]
    src_name = os.path.basename(segs_data.get("meta", {}).get("source", ""))
    if src_name and src_name not in res["sources"]:
        res["sources"].append(src_name)

    if qa:
        res["qa_summary"] = {
            "all_passed": qa.get("all_passed"),
            "error_count": qa.get("error_count"),
            "metrics": qa.get("metrics"),
        }
        for rq in qa.get("review_queue", []):
            res["uncertainty"].append(rq)
    if segs_data.get("quality", {}).get("warnings"):
        for w in segs_data["quality"]["warnings"]:
            res["uncertainty"].append({"source": "ingest", **w})

    # State machine convergence: NEVER claim 'success / verified by QA' when QA was not run!
    translatable = [p for p in bi_pairs if p["translatable"]]
    all_translated = bool(translatable) and all(bool((p.get("target_text") or "").strip()) for p in translatable)
    explicit_status = ans.get("status") if isinstance(ans, dict) else None
    if explicit_status in VALID_STATUSES:
        res["status"] = explicit_status
        if ans.get("status_reason"):
            res["status_reason"] = ans["status_reason"]
    if qa is None:
        if explicit_status not in ("refused", "failed", "undeterminable"):
            res["status"] = "partial"
            res["status_reason"] = "translation assembled without deterministic QA verification (--qa not provided)"
    elif not qa.get("all_passed"):
        res["status"] = "partial"
        res["status_reason"] = f"QA reported {qa.get('error_count')} unresolved error(s)"
    elif all_translated and qa.get("all_passed"):
        if explicit_status not in ("refused", "failed", "undeterminable"):
            res["status"] = "success"
            n_unc = len(res.get("uncertainty") or [])
            if n_unc:
                res["status_reason"] = (
                    f"all {len(translatable)} translatable segments translated and verified by 7-dimension QA "
                    f"({n_unc} declared uncertainty/review item(s))"
                )
            else:
                res["status_reason"] = f"all {len(translatable)} translatable segments translated and verified by 7-dimension QA"
    elif res.get("status") not in VALID_STATUSES:
        res["status"] = "partial"
    res["artifacts"] = {
        "bilingual_md": "bilingual.md",
        "bilingual_html": "bilingual.html",
        "bilingual_json": "bilingual.json",
        **({"glossary_json": "glossary.json"} if gloss else {}),
        **({"qa_report_json": "qa_report.json"} if qa else {}),
    }
    res["change_log"].append({
        "at": utc_now(), "action": "finalize", "status": res["status"],
        "segments_translated": sum(1 for p in bi_pairs if p["target_text"]),
    })
    save_json(a.out, res)
    print(json.dumps({"action": "finalize", "out": os.path.abspath(a.out), "status": res["status"],
                      "pairs": len(bi_pairs), "qa_all_passed": qa.get("all_passed") if qa else None}, ensure_ascii=False, indent=2))
    return 0


def cmd_validate(case_path: str, result_path: str):
    case = load_json(case_path)
    res = load_json(result_path)
    errors, warnings = [], []
    if res.get("case_id") != case_id_of(case):
        errors.append(f"case_id mismatch: got {res.get('case_id')!r}, expected {case_id_of(case)!r}")
    not_rep = {str(x.get("field", x) if isinstance(x, dict) else x) for x in (res.get("not_reported") or [])}
    # Null required-field check applies regardless of status (unless explicitly listed in not_reported or refused/failed)
    for k in extract_contract_keys(case):
        if k not in res:
            errors.append(f"missing output_contract field: {k}")
        elif res[k] is None and res.get("status") not in ("refused", "failed") and k not in not_rep:
            errors.append(f"output_contract field '{k}' is null and not listed in not_reported")
    if res.get("status") not in VALID_STATUSES:
        errors.append(f"invalid status: {res.get('status')!r}")
    if res.get("status") == "success" and not res.get("evidence"):
        errors.append("status=='success' but evidence list is empty")
    if PLACEHOLDER_RE.search(json.dumps(res, ensure_ascii=False)):
        errors.append("unrestored placeholder or TODO/TBD found in result.json")
    print(json.dumps({"valid": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_i = sub.add_parser("init")
    p_i.add_argument("--case", required=True)
    p_i.add_argument("--out", required=True)

    p_f = sub.add_parser("finalize")
    p_f.add_argument("--case", required=True)
    p_f.add_argument("--segments", required=True)
    p_f.add_argument("--translations", required=True)
    p_f.add_argument("--out", required=True)
    p_f.add_argument("--glossary", default=None)
    p_f.add_argument("--qa", default=None)
    p_f.add_argument("--answers", default=None)
    p_f.add_argument("--out-dir", default=None)
    p_f.add_argument("--skip-refs", action="store_true")

    p_v = sub.add_parser("validate")
    p_v.add_argument("--case", required=True)
    p_v.add_argument("--result", required=True)

    a = ap.parse_args(argv)
    if a.cmd == "init":
        return cmd_init(a.case, a.out)
    if a.cmd == "finalize":
        return cmd_finalize(a)
    if a.cmd == "validate":
        return cmd_validate(a.case, a.result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
