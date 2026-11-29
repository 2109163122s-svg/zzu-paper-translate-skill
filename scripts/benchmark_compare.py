#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
benchmark_compare.py - measure deterministic ingestion, terminology extraction,
and baseline-ablation metrics on local scientific PDFs or Markdown papers.

Usage:
    python3 benchmark_compare.py INPUT_FILE [INPUT_FILE ...] [--runs 3] [--baseline] [--max-chars 4500]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def raw_pdf_baseline(path: str) -> dict:
    try:
        import pymupdf as fitz
    except Exception:
        return {}
    doc = fitz.open(path)
    raw_blocks = short_noise = 0
    for page in doc:
        for b in page.get_text("blocks"):
            if b[6] != 0:
                continue
            t = re.sub(r"\s+", " ", (b[4] or "")).strip()
            if not t:
                continue
            raw_blocks += 1
            if len(t) < 20 and not re.search(r"[\.\?!。？！]$", t):
                short_noise += 1
    doc.close()
    return {"raw_fitz_blocks": raw_blocks, "raw_short_noise_blocks_lt20": short_noise}


def run_one(path: str, runs: int = 1, baseline: bool = False, max_chars: int = 4500) -> dict:
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()[:8]
    times = []
    with tempfile.TemporaryDirectory() as td:
        ing = os.path.join(td, "ingest")
        for _ in range(max(1, runs)):
            t0 = time.time()
            r = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), path,
                 "--out", ing, "--skip-refs", "--max-chars", str(max_chars)],
                capture_output=True, text=True,
            )
            dt = round(time.time() - t0, 3)
            if r.returncode != 0:
                return {"file": os.path.basename(path), "sha256_8": sha, "rc": r.returncode}
            times.append(dt)
        seg_json = os.path.join(ing, "segments.json")
        data = json.load(open(seg_json, encoding="utf-8"))
        gloss_json = os.path.join(td, "glossary.json")
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "term_extract.py"), seg_json, "--out", gloss_json],
                       capture_output=True, check=True)
        gloss = json.load(open(gloss_json, encoding="utf-8"))
        segs = data["segments"]
        paras = [s for s in segs if s["type"] == "paragraph"]
        out = {
            "file": os.path.basename(path),
            "sha256_8": sha,
            "pages": data["meta"]["pages"],
            "ingest_s_median": round(statistics.median(times), 3),
            "ingest_s_range": [min(times), max(times)],
            "runs": len(times),
            "segments": len(segs),
            "paragraphs": len(paras),
            "paragraphs_lt20_no_punct": sum(1 for s in paras if len(s["source_text"]) < 20 and not re.search(r"[\.\?!。？！]$", s["source_text"])),
            "captions": sum(1 for s in segs if s["type"] == "caption"),
            "figure_labels_filtered": sum(1 for s in segs if s["type"] == "figure_label"),
            "chunks": data["meta"]["chunks"],
            "auto_acronyms": sum(1 for t in gloss["terms"] if t.get("origin") == "auto_acronym"),
            "auto_terms": gloss["total_terms"],
            "protected_numbers": sum(len(s["entities"]["numbers"]) for s in segs),
            "protected_fig_refs": sum(len(s["entities"]["fig_refs"]) for s in segs),
            "protected_citations": sum(len(s["entities"]["citations"]) for s in segs),
            "negation_segments": sum(1 for s in segs if s["entities"]["negations"]),
            "warnings": [w["code"] for w in data["quality"]["warnings"]],
        }
        if baseline and path.lower().endswith(".pdf"):
            out["baseline"] = raw_pdf_baseline(path)
        return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--max-chars", type=int, default=4500)
    a = ap.parse_args(argv)
    print(json.dumps([run_one(p, runs=a.runs, baseline=a.baseline, max_chars=a.max_chars) for p in a.files], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
