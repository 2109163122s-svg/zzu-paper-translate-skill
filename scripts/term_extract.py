#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
term_extract.py - extract domain terminology & acronym pairs from segments.json and merge
with any user/case-supplied glossary to produce a machine-enforced glossary.json.

Usage:
    python3 term_extract.py SEGMENTS_JSON [--seed SEED_GLOSSARY_JSON] [--case CASE_JSON]
                            [--out glossary.json] [--top 60]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter

# Match "Full Term Name (ACR)" e.g. "innate lymphoid cells (ILCs)"
ACRONYM_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,5})\s*\(([A-Z][A-Za-z0-9\-]{1,10}s?)\)")
STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those", "were", "was",
    "are", "been", "have", "has", "had", "into", "over", "under", "between", "through",
    "during", "after", "before", "such", "also", "more", "most", "other", "their", "which",
    "while", "where", "when", "using", "used", "based", "shown", "table", "figure", "results",
}


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def extract_seed_glossary(case: dict | None, seed: dict | list | None) -> list[dict]:
    entries = []
    sources = []
    if isinstance(case, dict):
        for k in ("glossary", "terminology", "terms", "term_table"):
            if k in case and case[k]:
                sources.append(case[k])
    if seed:
        sources.append(seed)
    for src in sources:
        if isinstance(src, dict):
            if "terms" in src and isinstance(src["terms"], list):
                for item in src["terms"]:
                    if isinstance(item, dict) and item.get("source"):
                        entries.append({
                            "source": str(item["source"]).strip(),
                            "target": str(item.get("target") or "").strip(),
                            "aliases": list(item.get("aliases") or []),
                            "locked": True,
                            "origin": "provided",
                        })
            else:
                for k, v in src.items():
                    if isinstance(v, str) and k.strip():
                        entries.append({"source": k.strip(), "target": v.strip(), "aliases": [], "locked": True, "origin": "provided"})
        elif isinstance(src, list):
            for item in src:
                if isinstance(item, dict) and (item.get("source") or item.get("en") or item.get("term")):
                    s = str(item.get("source") or item.get("en") or item.get("term")).strip()
                    t = str(item.get("target") or item.get("zh") or item.get("translation") or "").strip()
                    entries.append({"source": s, "target": t, "aliases": list(item.get("aliases") or []), "locked": bool(t), "origin": "provided"})
    return entries


def extract_candidates(segments: list[dict], top_n: int = 60) -> list[dict]:
    acronyms = {}
    ngram_counts = Counter()
    first_seen = {}

    for seg in segments:
        if seg.get("type") == "reference":
            continue
        txt = seg.get("source_text", "")
        sid = seg["seg_id"]
        for m in ACRONYM_RE.finditer(txt):
            full, acr = m.group(1).strip(), m.group(2).strip()
            # Filter noisy leading stopwords
            words = full.split()
            while words and words[0].lower() in STOP_WORDS:
                words.pop(0)
            full_clean = " ".join(words)
            if len(full_clean) >= 4 and acr not in acronyms:
                acronyms[acr] = {"source": full_clean, "acronym": acr, "first_seg": sid}

        # Multi-word domain noun phrases (2-3 word lowercase or Title/hyphenated tokens)
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", txt)
        for n in (2, 3):
            for i in range(len(tokens) - n + 1):
                gram = tokens[i:i + n]
                if gram[0].lower() in STOP_WORDS or gram[-1].lower() in STOP_WORDS:
                    continue
                if all(w.lower() in STOP_WORDS for w in gram):
                    continue
                key = " ".join(gram).lower()
                ngram_counts[key] += 1
                first_seen.setdefault(key, sid)

    out = []
    seen_low = set()
    for acr, info in acronyms.items():
        low = info["source"].lower()
        seen_low.add(low)
        out.append({
            "source": info["source"],
            "acronym": acr,
            "target": "",
            "aliases": [acr],
            "count": sum(1 for s in segments if re.search(rf"\b{re.escape(acr)}\b", s.get("source_text", ""))),
            "first_seg": info["first_seg"],
            "locked": False,
            "origin": "auto_acronym",
        })
    for key, cnt in ngram_counts.most_common(top_n * 3):
        if cnt < 2 or key in seen_low:
            continue
        if any(key in s for s in seen_low):
            continue
        seen_low.add(key)
        out.append({
            "source": key,
            "acronym": None,
            "target": "",
            "aliases": [],
            "count": cnt,
            "first_seg": first_seen[key],
            "locked": False,
            "origin": "auto_ngram",
        })
        if len(out) >= top_n:
            break
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("segments_json")
    ap.add_argument("--seed", default=None, help="optional seed glossary JSON")
    ap.add_argument("--case", default=None, help="optional case.json to import provided glossary")
    ap.add_argument("--out", default="work/glossary.json")
    ap.add_argument("--top", type=int, default=50)
    a = ap.parse_args(argv)

    data = load_json(a.segments_json)
    segments = data.get("segments", [])
    case = load_json(a.case) if a.case and os.path.exists(a.case) else None
    seed = load_json(a.seed) if a.seed and os.path.exists(a.seed) else None

    provided = extract_seed_glossary(case, seed)
    cands = extract_candidates(segments, a.top)
    merged, seen = [], set()
    for e in provided:
        k = e["source"].lower()
        if k not in seen:
            seen.add(k)
            merged.append(e)
    for c in cands:
        k = c["source"].lower()
        if k not in seen:
            seen.add(k)
            merged.append(c)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    payload = {
        "schema": "weekly-skill.glossary/1",
        "total_terms": len(merged),
        "locked_terms": sum(1 for t in merged if t.get("locked") and t.get("target")),
        "terms": merged,
    }
    with open(os.path.join(a.out), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(json.dumps({"out": os.path.abspath(a.out), "total_terms": payload["total_terms"], "locked_terms": payload["locked_terms"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
