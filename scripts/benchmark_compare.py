#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
benchmark_compare.py - measure deterministic ingestion, terminology extraction, and
QA verification metrics on any local PDF or Markdown paper.

Usage:
    python3 benchmark_compare.py INPUT_FILE [INPUT_FILE ...]
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def run_one(path: str) -> dict:
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()[:8]
    with tempfile.TemporaryDirectory() as td:
        ing = os.path.join(td, "ingest")
        t0 = time.time()
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), path, "--out", ing, "--skip-refs"],
            capture_output=True, text=True,
        )
        ing_s = round(time.time() - t0, 3)
        if r.returncode != 0:
            return {"file": os.path.basename(path), "sha256_8": sha, "rc": r.returncode}
        seg_json = os.path.join(ing, "segments.json")
        data = json.load(open(seg_json, encoding="utf-8"))
        gloss_json = os.path.join(td, "glossary.json")
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "term_extract.py"), seg_json, "--out", gloss_json],
                       capture_output=True, check=True)
        gloss = json.load(open(gloss_json, encoding="utf-8"))
        segs = data["segments"]
        return {
            "file": os.path.basename(path),
            "sha256_8": sha,
            "pages": data["meta"]["pages"],
            "ingest_s": ing_s,
            "segments": len(segs),
            "chunks": data["meta"]["chunks"],
            "auto_terms": gloss["total_terms"],
            "protected_numbers": sum(len(s["entities"]["numbers"]) for s in segs),
            "protected_fig_refs": sum(len(s["entities"]["fig_refs"]) for s in segs),
            "protected_citations": sum(len(s["entities"]["citations"]) for s in segs),
            "negation_segments": sum(1 for s in segs if s["entities"]["negations"]),
            "warnings": [w["code"] for w in data["quality"]["warnings"]],
        }


def main(argv=None):
    files = argv or sys.argv[1:]
    if not files:
        print("Usage: python3 benchmark_compare.py INPUT_FILE [INPUT_FILE ...]")
        return 2
    print(json.dumps([run_one(p) for p in files], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
