#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qa_verify.py - deterministic machine quality verifier for scientific literature translation.

Checks 6 verifiable dimensions (zero LLM calls):
  1. Segment completeness & alignment: missing segments, duplicate seg_ids, unknown seg_ids
  2. Glossary enforcement: every locked source term appearing in source_text must use its
     locked target translation in target_text (reports violating seg_id & term)
  3. Numeric fidelity: numbers/percentages/scientific notation preserved without alteration
  4. Figure/table/equation/citation preservation: Fig./Table/Eq. labels and [N] citations kept
  5. Negation & polarity preservation: explicit English negations (not/never/without/fail to/
     absence of/cannot/unlikely/rarely...) must correspond to Chinese negation/exclusion cues
  6. Untranslated copy / placeholder leak detection: catches raw English copy-paste or TODO/TBD

Usage:
    python3 qa_verify.py SEGMENTS_JSON TRANSLATIONS_JSON [--glossary GLOSSARY_JSON]
                         [--out qa_report.json] [--strict] [--skip-refs]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from collections import Counter

NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?%?(?![\d.])")
CITE_BRACKET_RE = re.compile(r"\[\s*\d+(?:\s*[-–—,]\s*\d+)*\s*\]")
FIG_NUM_RE = re.compile(
    r"(?:Fig(?:ure)?s?\.?|Table|Tab\.?|Eq(?:uation)?s?\.?|Scheme|Algorithm|图|表|公式|式)"
    r"\s*\(?\s*(S?\d+[A-Za-z]?)\s*\)?", re.I)
FORMULA_RE = re.compile(r"\$\$[^$]+\$\$|\$[^$\n]+\$")
PLACEHOLDER_LEAK_RE = re.compile(r"⟦P\d+⟧|\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b", re.I)

ZH_NEG_RE = re.compile(
    r"(不|未|无|非|并非|并未|没有|缺乏|缺少|缺失|未能|无法|不能|不可|免于|不含|绝非|极少|罕见|鲜见|"
    r"不太可能|几乎不|除外|除非|而非|而不是|否定|排除|抑制|阻止|消除|消失|阴性|难以|难于|尚未|不再|"
    r"并不|毫不|绝不|零|缺如|阻断|拮抗|失活|敲除|敲低|下调)"
)
STRONG_QUAL_EN_RE = re.compile(
    r"\b(only|solely|exclusively|unless|if\s+and\s+only\s+if|at\s+least|at\s+most|no\s+more\s+than|no\s+less\s+than)\b", re.I)
ZH_QUAL_RE = re.compile(
    r"(仅|只|唯有|唯一|单纯|专门|除非|当且仅当|至少|至多|不少于|不超过|限于|局限|仅限|唯独)")
BIO_ID_RE = re.compile(
    r"\b[A-Za-z][A-Za-z0-9\-]*/\d+[A-Za-z0-9\-]*\b|"
    r"\b(?:HEK)?293[A-Za-z0-9\-]*\b|\b(?:3T3|4T1|129[A-Za-z0-9/\-]*)\b|"
    r"\b(?:C57BL|BALB|NOD|SCID|Rag|IL|CD|CCR|CXCR|TLR|H3K|H2B|p53|HepG|A549|MCF|HCT|SW|U87|PC12|B16|CT26|EL4|RAW264)[A-Za-z0-9/\-\.]*\b",
    re.I,
)


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm_num(s: str) -> str:
    return s.replace(",", "").strip()


def extract_num_counter(text: str) -> Counter:
    # Strip citations [12], figure/table labels, and bio strain/cell-line identifiers
    cleaned = CITE_BRACKET_RE.sub(" ", text or "")
    cleaned = FIG_NUM_RE.sub(" ", cleaned)
    cleaned = BIO_ID_RE.sub(" ", cleaned)
    return Counter(norm_num(x) for x in NUM_TOKEN_RE.findall(cleaned))


def build_term_pattern(term_str: str) -> re.Pattern:
    """Match source term allowing English plural/inflection suffixes (e.g. ILC3 -> ILC3s, cell -> cells)."""
    t = term_str.strip()
    if t.endswith("y") and len(t) > 3 and t[-2].lower() not in "aeiou":
        stem = re.escape(t[:-1]) + "(?:y|ies)"
    else:
        stem = re.escape(t) + "(?:s|es|'s)?"
    return re.compile(rf"(?<![A-Za-z0-9_]){stem}(?![A-Za-z0-9_])", re.I)


def extract_cites(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0)) for m in CITE_BRACKET_RE.finditer(text or "")}


def extract_fig_nums(text: str) -> set[str]:
    return {m.group(1).upper() for m in FIG_NUM_RE.finditer(text or "")}


def cjk_ratio(text: str) -> float:
    clean = re.sub(r"\s+", "", text or "")
    if not clean:
        return 0.0
    cjk = sum(1 for c in clean if 0x4E00 <= ord(c) <= 0x9FFF)
    return cjk / len(clean)


def ascii_word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z]{3,}", text or ""))


def verify(segments_data: dict, trans_data, glossary_data: dict | None, skip_refs: bool = False) -> dict:
    segs = [
        s for s in segments_data.get("segments", [])
        if s.get("in_scope", True) and s.get("type") != "figure_label" and not (skip_refs and s.get("type") == "reference")
    ]
    expected_ids = [s["seg_id"] for s in segs]
    seg_by_id = {s["seg_id"]: s for s in segs}

    raw_items = trans_data.get("translations", trans_data if isinstance(trans_data, list) else [])
    trans_by_id = {}
    duplicates, unknown_ids = [], []
    for it in raw_items:
        sid = it.get("seg_id")
        if sid not in seg_by_id:
            if not (skip_refs and sid):
                unknown_ids.append(sid)
            continue
        if sid in trans_by_id:
            duplicates.append(sid)
        trans_by_id[sid] = it

    missing_ids = [sid for sid in expected_ids if sid not in trans_by_id]

    locked_terms = []
    if glossary_data:
        for t in glossary_data.get("terms", []):
            if t.get("locked") and t.get("source") and t.get("target"):
                locked_terms.append(t)

    errors, warnings, review_queue = [], [], []
    term_checks = term_hits = 0
    num_checks = num_hits = 0
    cite_checks = cite_hits = 0
    fig_checks = fig_hits = 0
    neg_checks = neg_hits = 0

    for sid in expected_ids:
        if sid not in trans_by_id:
            errors.append({"seg_id": sid, "code": "missing_segment", "detail": f"segment {sid} has no translation"})
            continue
        seg = seg_by_id[sid]
        src = seg.get("source_text", "")
        tgt = (trans_by_id[sid].get("target_text") or "").strip()
        anchor = seg.get("anchor")
        page = seg.get("page")

        if not tgt:
            errors.append({"seg_id": sid, "page": page, "anchor": anchor, "code": "empty_translation", "detail": "target_text is empty"})
            continue

        if PLACEHOLDER_LEAK_RE.search(tgt):
            errors.append({"seg_id": sid, "page": page, "anchor": anchor, "code": "placeholder_leak",
                           "detail": f"unrestored placeholder or TODO/TBD found in {sid}"})

        # Untranslated English copy check (for prose paragraphs/captions with >= 10 English words)
        if seg.get("type") in ("paragraph", "caption", "heading") and ascii_word_count(src) >= 10:
            if cjk_ratio(tgt) < 0.12 and ascii_word_count(tgt) >= 8:
                errors.append({"seg_id": sid, "page": page, "anchor": anchor, "code": "untranslated_text",
                               "detail": f"target_text has very low CJK ratio ({cjk_ratio(tgt):.2f}); looks untranslated"})

        # Glossary enforcement (supports plural/inflection forms like ILC3 -> ILC3s)
        for term in locked_terms:
            s_term = term["source"]
            t_term = term["target"]
            src_forms = [s_term] + [a for a in (term.get("aliases") or []) if a]
            matched_form = None
            for sf in src_forms:
                if build_term_pattern(sf).search(src):
                    matched_form = sf
                    break
            if matched_form:
                term_checks += 1
                allowed = [t_term] + [a for a in (term.get("target_aliases") or []) if a]
                # If source only used the acronym form (e.g. ILC3/ILC3s), allow keeping that acronym in Chinese prose
                acr = term.get("acronym")
                if acr and matched_form.lower() == acr.lower() and acr not in allowed:
                    allowed.append(acr)
                if any(a in tgt for a in allowed):
                    term_hits += 1
                else:
                    errors.append({
                        "seg_id": sid, "page": page, "anchor": anchor, "code": "glossary_violation",
                        "source_term": s_term, "matched_form": matched_form, "expected_target": t_term,
                        "detail": f"locked term '{s_term}' (matched '{matched_form}') -> '{t_term}' missing in {sid}",
                    })

        # Strict standalone numeric token fidelity + reverse check against fabricated numbers
        src_nums = extract_num_counter(src)
        tgt_nums = extract_num_counter(tgt)
        for num, cnt in sorted(src_nums.items()):
            num_checks += cnt
            matched_cnt = min(cnt, tgt_nums.get(num, 0))
            num_hits += matched_cnt
            if matched_cnt < cnt:
                errors.append({
                    "seg_id": sid, "page": page, "anchor": anchor, "code": "number_mismatch",
                    "missing_number": num,
                    "detail": f"source number token '{num}' (x{cnt}) only found x{tgt_nums.get(num, 0)} in {sid}",
                })
        # Reverse check: flag numbers invented in target that do not exist in source
        for num, cnt in sorted(tgt_nums.items()):
            if cnt > src_nums.get(num, 0):
                errors.append({
                    "seg_id": sid, "page": page, "anchor": anchor, "code": "number_unsupported",
                    "unsupported_number": num,
                    "detail": f"target contains unsupported number token '{num}' not present in source of {sid}",
                })

        # Citation preservation
        src_cites = extract_cites(src)
        tgt_cites = extract_cites(tgt)
        for c in sorted(src_cites):
            cite_checks += 1
            if c in tgt_cites or c in tgt:
                cite_hits += 1
            else:
                errors.append({
                    "seg_id": sid, "page": page, "anchor": anchor, "code": "citation_missing",
                    "missing_citation": c, "detail": f"citation '{c}' missing in {sid}",
                })

        # Figure / Table / Equation number preservation
        src_figs = extract_fig_nums(src)
        tgt_figs = extract_fig_nums(tgt)
        for fnum in sorted(src_figs):
            fig_checks += 1
            if fnum in tgt_figs or fnum in tgt.upper():
                fig_hits += 1
            else:
                errors.append({
                    "seg_id": sid, "page": page, "anchor": anchor, "code": "figure_ref_missing",
                    "missing_ref": fnum, "detail": f"figure/table/equation index '{fnum}' missing in {sid}",
                })

        # Negation polarity check
        negs = seg.get("entities", {}).get("negations") or []
        if negs:
            neg_checks += 1
            if ZH_NEG_RE.search(tgt):
                neg_hits += 1
            else:
                errors.append({
                    "seg_id": sid, "page": page, "anchor": anchor, "code": "negation_dropped",
                    "source_negations": negs,
                    "detail": f"source contains negation {negs} but target lacks Chinese negation cue in {sid}",
                })

        # Strong qualifier / restriction check (warning + review_queue, non-blocking)
        quals = sorted(set(m.group(0).lower() for m in STRONG_QUAL_EN_RE.finditer(src)))
        if quals and not ZH_QUAL_RE.search(tgt):
            warnings.append({
                "seg_id": sid, "page": page, "anchor": anchor, "code": "qualifier_missing",
                "source_qualifiers": quals,
                "detail": f"source contains strong qualifier {quals} without clear Chinese restriction cue in {sid}",
            })
            review_queue.append({
                "seg_id": sid, "page": page, "anchor": anchor,
                "reason": f"verify strong qualifier translation ({', '.join(quals)})",
            })

        # Flag explicit translator uncertainty notes or OCR segments into review_queue
        if seg.get("source_origin") == "ocr" or trans_by_id[sid].get("uncertain"):
            review_queue.append({
                "seg_id": sid, "page": page, "anchor": anchor,
                "reason": trans_by_id[sid].get("uncertainty_note") or "OCR source segment; verify wording",
            })

    if duplicates:
        errors.append({"code": "duplicate_seg_ids", "detail": f"duplicate seg_ids: {duplicates}"})
    if unknown_ids:
        warnings.append({"code": "unknown_seg_ids", "detail": f"unknown seg_ids ignored: {unknown_ids}"})

    rate = lambda h, c: round(h / c, 4) if c else 1.0
    metrics = {
        "segment_completeness": rate(len(expected_ids) - len(missing_ids), len(expected_ids)),
        "glossary_consistency": rate(term_hits, term_checks),
        "numeric_fidelity": rate(num_hits, num_checks),
        "citation_preservation": rate(cite_hits, cite_checks),
        "figure_ref_preservation": rate(fig_hits, fig_checks),
        "negation_preservation": rate(neg_hits, neg_checks),
        "counts": {
            "expected_segments": len(expected_ids),
            "translated_segments": len(expected_ids) - len(missing_ids),
            "term_checks": term_checks,
            "num_checks": num_checks,
            "cite_checks": cite_checks,
            "fig_checks": fig_checks,
            "neg_checks": neg_checks,
        },
    }
    return {
        "schema": "weekly-skill.qa_report/1",
        "all_passed": len(errors) == 0 and len(expected_ids) > 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "metrics": metrics,
        "errors": errors,
        "warnings": warnings,
        "review_queue": review_queue,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("segments_json")
    ap.add_argument("translations_json")
    ap.add_argument("--glossary", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--skip-refs", action="store_true")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args(argv)

    segs = load_json(a.segments_json)
    trans = load_json(a.translations_json)
    gloss = load_json(a.glossary) if a.glossary and os.path.exists(a.glossary) else None
    rep = verify(segs, trans, gloss, skip_refs=a.skip_refs)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 1 if (a.strict and not rep["all_passed"]) else 0


if __name__ == "__main__":
    sys.exit(main())
