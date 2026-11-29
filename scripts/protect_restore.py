#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
protect_restore.py - lock formulas, inline code, URLs, and citation brackets into
immutable placeholders `⟦P001⟧` before translation, and restore them verbatim afterward.

Subcommands:
    protect  TEXT_OR_JSON --out MASKED_JSON --map MAP_JSON
    restore  TRANSLATED_JSON --map MAP_JSON --out RESTORED_JSON [--strict]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

# Order matters: display math -> inline math -> code spans -> URLs -> citation brackets
PROTECT_PATTERNS = [
    ("FORMULA_BLOCK", re.compile(r"\$\$[^$]+\$\$")),
    ("FORMULA_INLINE", re.compile(r"\$[^$\n]+\$")),
    ("CODE", re.compile(r"`[^`\n]+`")),
    ("URL", re.compile(r"https?://[^\s\)\]]+")),
    ("CITE", re.compile(r"\[\s*\d+(?:\s*[-–—,]\s*\d+)*\s*\]")),
]


def protect_text(text: str, counter: list[int], mapping: dict[str, dict]) -> str:
    def repl(kind):
        def _inner(m):
            counter[0] += 1
            tok = f"⟦P{counter[0]:03d}⟧"
            mapping[tok] = {"kind": kind, "raw": m.group(0)}
            return tok
        return _inner

    out = text
    for kind, pat in PROTECT_PATTERNS:
        out = pat.sub(repl(kind), out)
    return out


def restore_text(text: str, mapping: dict[str, dict]) -> tuple[str, list[str]]:
    missing = []
    out = text
    for tok, info in mapping.items():
        if tok in out:
            out = out.replace(tok, info["raw"])
        else:
            missing.append(tok)
    return out, missing


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_p = sub.add_parser("protect")
    p_p.add_argument("input_json", help="segments.json or chunk JSON")
    p_p.add_argument("--out", required=True)
    p_p.add_argument("--map", dest="map_out", required=True)

    p_r = sub.add_parser("restore")
    p_r.add_argument("translated_json", help="JSON with translations list [{seg_id, target_text}]")
    p_r.add_argument("--map", dest="map_in", required=True)
    p_r.add_argument("--out", required=True)
    p_r.add_argument("--strict", action="store_true")

    a = ap.parse_args(argv)
    if a.cmd == "protect":
        data = json.load(open(a.input_json, encoding="utf-8"))
        segs = data.get("segments", [])
        counter = [0]
        per_seg_map = {}
        for s in segs:
            m = {}
            s["protected_source"] = protect_text(s.get("source_text", ""), counter, m)
            if m:
                per_seg_map[s["seg_id"]] = m
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        os.makedirs(os.path.dirname(os.path.abspath(a.map_out)), exist_ok=True)
        json.dump(data, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        json.dump(per_seg_map, open(a.map_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps({"protected_segments": len(per_seg_map), "total_placeholders": counter[0]}, ensure_ascii=False))
        return 0

    if a.cmd == "restore":
        trans = json.load(open(a.translated_json, encoding="utf-8"))
        pmap = json.load(open(a.map_in, encoding="utf-8"))
        items = trans.get("translations", trans if isinstance(trans, list) else [])
        issues = []
        for it in items:
            sid = it.get("seg_id")
            if sid in pmap:
                restored, missing = restore_text(it.get("target_text", ""), pmap[sid])
                it["target_text"] = restored
                if missing:
                    issues.append({"seg_id": sid, "missing_placeholders": missing})
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(trans, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps({"restored": len(items), "placeholder_issues": issues}, ensure_ascii=False, indent=2))
        return 1 if (a.strict and issues) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
