#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ingest_segment.py - layout-aware document ingester & deterministic paragraph segmenter
for scientific literature translation.

Supports: PDF (PyMuPDF -> pdfplumber -> pdftotext; 12pt-gutter two-column safe + OCR fallback),
Markdown (.md), plain text (.txt), and JSON (.json).

Outputs in --out DIR (default ./work/ingest):
    segments.json   ordered list of segments S001..Snnn with page, anchor [pN-bM], type,
                    section, source text, protected entities (numbers, citations, fig_refs,
                    formulas, negations), and cross-page continuation flags
    chunks/         translation-ready batch JSON files sized to --max-chars (default 3200)
                    carrying previous-segment context and chunk manifest
    quality.json    per-page diagnostics, warnings, and flagged page PNG paths (if scanned/garbled)

Exit codes: 0 ok; 2 input missing or encrypted PDF; 3 no backend; 4 no extractable text.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict

VERSION = "7.1.0"

BANNER_WORDS = {
    "article", "research article", "letter", "review", "review article",
    "brief communication", "communication", "open", "open access",
    "nature communications", "nature immunology", "cellular & molecular immunology",
}
AXIS_TICK_RE = re.compile(r"^[\d\.\-\+%eE\s/,]+$")
GENOTYPE_RE = re.compile(r"\^\{?[+\-–/]+\}?")
URL_HEADER_RE = re.compile(r"^(?:https?://|www\.)\S+$", re.I)

LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\ufb05": "st", "\ufb06": "st", "\u00ad": "",
}
CAPTION_RE = re.compile(
    r"^\s*(Figure|Fig\.?|FIGURE|FIG\.?|Table|TABLE|Tab\.|Scheme|Algorithm|Chart|"
    r"Supplementary\s+(?:Figure|Table|Fig\.?)|Extended\s+Data\s+(?:Fig\.?|Table)|图|表)\s*"
    r"(S?\d+[A-Za-z]?|[IVX]+)\s*[\.:：\|]?", re.U)
INLINE_FIG_REF_RE = re.compile(
    r"^\s*(?:Figure|Fig\.?|FIGURE|FIG\.?|Table|TABLE|Tab\.|Supplementary\s+(?:Figure|Table|Fig\.?)|"
    r"Extended\s+Data\s+(?:Fig\.?|Table))\s*S?\d+[A-Za-z0-9,\s\-–—]*\)", re.U)
METHOD_NARRATIVE_RE = re.compile(
    r"\b(?:were\s+(?:cross-linked|lysed|incubated|washed|centrifuged|cultured|harvested|stained|injected|extracted|analyzed)|"
    r"we\s+(?:performed|used|analyzed|isolated|collected))\b", re.I)


def is_caption_start(t: str) -> bool:
    return bool(CAPTION_RE.match(t)) and not bool(INLINE_FIG_REF_RE.match(t))


def classify_caption_block(t: str) -> str:
    if not is_caption_start(t):
        return "paragraph"
    m = CAPTION_RE.match(t)
    rest = t[m.end():].strip() if m else ""
    if len(t) <= 14 or len(re.findall(r"[A-Za-z\u4e00-\u9fff]", rest)) < 4:
        return "figure_label"
    if len(t) > 400 and re.match(r"^\s*(?:Table|TABLE|Tab\.)", t) and METHOD_NARRATIVE_RE.search(t):
        return "paragraph"
    # Allow long multi-panel captions (e.g., 2,200-4,000 chars); only reject extreme prose lacking caption cues
    if len(t) > 4500 and not re.search(r"\([a-h]\)|\b[a-h]\s+[A-Z]|Scale bar|Data are|[\|\.:：]", t[:250]):
        return "paragraph"
    return "caption"


def parse_page_spec(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    pages = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            if lo.strip().isdigit() and hi.strip().isdigit():
                pages.update(range(int(lo), int(hi) + 1))
        elif part.isdigit():
            pages.add(int(part))
    return pages or None
HEADING_RE = re.compile(r"^\s*((?:\d+\.)*\d+\.?|[IVXLC]+\.|[A-H]\.|第[一二三四五六七八九十\d]+[章节部分])\s+\S")
KNOWN_HEADINGS = {
    "abstract", "introduction", "background", "related work", "method", "methods",
    "methodology", "materials and methods", "online methods", "star methods",
    "supplementary methods", "experimental procedures", "experimental", "experiments",
    "results", "results and discussion", "discussion", "conclusion", "conclusions",
    "summary", "acknowledgments", "acknowledgements", "references", "bibliography",
    "appendix", "keywords", "data availability", "code availability", "author contributions",
    "competing interests", "reporting summary", "extended data",
    "摘要", "关键词", "引言", "方法", "材料与方法", "结果", "讨论", "结论", "参考文献", "致谢", "附录",
}
METHOD_SPLIT_RE = re.compile(r"\b(ONLINE\s+METHODS|STAR\s+METHODS|SUPPLEMENTARY\s+METHODS|MATERIALS\s+AND\s+METHODS)\b")
REF_HEADINGS = {"references", "bibliography", "参考文献", "literature cited"}

# Protected entity extractors for downstream translation QA
NUM_RE = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?%?")
FIG_REF_RE = re.compile(
    r"\b(?:Fig(?:ure)?s?\.?|Table|Tab\.?|Eq(?:uation)?s?\.?|Scheme|Algorithm|Supplementary\s+(?:Fig\.?|Table))"
    r"\s*\(?\s*S?\d+[A-Za-z]?(?:[\-–—]\d+[A-Za-z]?)?\s*\)?", re.I)
CITE_BRACKET_RE = re.compile(r"\[\s*\d+(?:\s*[-–—,]\s*\d+)*\s*\]")
FORMULA_INLINE_RE = re.compile(r"\$\$[^$]+\$\$|\$[^$\n]+\$")
NEGATION_EN_RE = re.compile(
    r"\b(not|no|never|neither|nor|none|nothing|without|cannot|can't|couldn't|didn't|doesn't|don't|"
    r"won't|wouldn't|isn't|aren't|wasn't|weren't|fail(?:s|ed|ing)?\s+to|lack(?:s|ed|ing)?|"
    r"absence\s+of|unable\s+to|unlikely|rarely|seldom|hardly|scarcely|except|unless)\b", re.I)
LIMIT_EN_RE = re.compile(
    r"\b(only|solely|merely|at\s+least|at\s+most|no\s+more\s+than|no\s+less\s+than|"
    r"although|though|however|whereas|nevertheless|nonetheless|despite|in\s+spite\s+of|"
    r"if\s+and\s+only\s+if|provided\s+that)\b", re.I)


def norm_text(s: str) -> str:
    if not s:
        return ""
    for k, v in LIGATURES.items():
        s = s.replace(k, v)
    s = s.replace("\u00a0", " ").replace("\u2009", " ").replace("\u200b", "")
    return "".join(ch for ch in s if ch in "\t\n" or unicodedata.category(ch)[0] != "C" or (0xE000 <= ord(ch) <= 0xF8FF))


def is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF)


def join_lines(a: str, b: str) -> str:
    if not a:
        return b
    if not b:
        return a
    if a.endswith("-") and len(a) > 1 and a[-2].isalpha() and b[:1].islower():
        return a[:-1] + b
    if is_cjk(a[-1]) or is_cjk(b[0]):
        return a + b
    return a + " " + b


def extract_protected_entities(text: str) -> dict:
    """Extract verifiable facts/structures from a source segment."""
    # Exclude numbers that are strictly part of bracket citations like [12]
    no_cite = CITE_BRACKET_RE.sub(" ", text)
    nums = sorted(set(NUM_RE.findall(no_cite)))
    fig_refs = sorted(set(re.sub(r"\s+", " ", m.group(0)).strip() for m in FIG_REF_RE.finditer(text)))
    cites = sorted(set(re.sub(r"\s+", "", m.group(0)) for m in CITE_BRACKET_RE.finditer(text)))
    formulas = [m.group(0) for m in FORMULA_INLINE_RE.finditer(text)]
    negs = sorted(set(m.group(0).lower() for m in NEGATION_EN_RE.finditer(text)))
    limits = sorted(set(m.group(0).lower() for m in LIMIT_EN_RE.finditer(text)))
    return {
        "numbers": nums,
        "fig_refs": fig_refs,
        "citations": cites,
        "formulas": formulas,
        "negations": negs,
        "limiters": limits,
    }


def probe() -> dict:
    info = {"python": sys.version.split()[0], "version": VERSION, "modules": {}, "binaries": {}}
    for mod in ("pymupdf", "fitz", "pdfplumber", "pypdf", "PIL", "pytesseract"):
        try:
            m = __import__(mod)
            info["modules"][mod] = getattr(m, "__version__", None) or getattr(m, "VersionBind", None) or "present"
        except Exception:
            info["modules"][mod] = None
    for b in ("pdftotext", "pdftoppm", "tesseract"):
        info["binaries"][b] = shutil.which(b)
    return info


# ----------------------------------------------------------------------------- PDF extraction (12pt-gutter safe)

def split_spans_gutter_safe(spans, page_w, page_no):
    spans = sorted(spans, key=lambda s: s[0])
    out, cur = [], []
    for sp in spans:
        if cur:
            gap = sp[0] - cur[-1][2]
            size = max(cur[-1][5], sp[5], 1.0)
            cut_x = (cur[-1][2] + sp[0]) / 2.0
            in_mid = (0.44 * page_w <= cut_x <= 0.56 * page_w)
            in_center = (0.36 * page_w <= cut_x <= 0.64 * page_w)
            if (in_mid and gap > max(0.95 * size, 8.5)) or (in_center and gap > max(1.15 * size, 0.015 * page_w)) or gap > max(2.8 * size, 0.06 * page_w):
                out.append(cur)
                cur = []
        cur.append(sp)
    if cur:
        out.append(cur)
    lines = []
    for grp in out:
        sizes = [sp[5] for sp in grp if sp[4].strip()]
        base_size = max(sizes) if sizes else 0.0
        main_cys = [(sp[1] + sp[3]) / 2 for sp in grp if sp[4].strip() and sp[5] >= base_size * 0.85]
        base_cy = statistics.median(main_cys) if main_cys else 0.0
        text, prev_x1 = "", None
        for idx_sp, sp in enumerate(grp):
            t = sp[4]
            ts = t.strip()
            script = None
            if idx_sp > 0 and base_size > 0 and 0 < sp[5] <= base_size * 0.82 and 0 < len(ts) <= 16 and main_cys:
                cy = (sp[1] + sp[3]) / 2
                if cy < base_cy - 0.16 * base_size:
                    script = "^"
                elif cy > base_cy + 0.16 * base_size:
                    script = "_"
            if prev_x1 is not None and not script and sp[0] - prev_x1 > 0.15 * max(sp[5], 1) and not text.endswith(" ") and not t.startswith(" "):
                text += " "
            if script:
                body = ts if len(ts) == 1 else "{" + ts + "}"
                text = text.rstrip() + f"{script}{body}" + (" " if t.endswith(" ") else "")
            else:
                text += t
            prev_x1 = sp[2]
        text = re.sub(r"\s+", " ", norm_text(text)).strip()
        if not text:
            continue
        w_sizes = [sp[5] for sp in grp for _ in range(max(1, len(sp[4].strip()))) if sp[4].strip()]
        lines.append({
            "page": page_no, "x0": min(s[0] for s in grp), "y0": min(s[1] for s in grp),
            "x1": max(s[2] for s in grp), "y1": max(s[3] for s in grp), "text": text,
            "size": round(statistics.median(w_sizes), 2) if w_sizes else 0.0,
            "bold": all(s[6] for s in grp if s[4].strip()) if sizes else False, "src": "text",
        })
    return lines


def merge_same_baseline_fragments(lines, page_w):
    """Rejoin PyMuPDF justified-text word fragments on the exact same baseline without crossing the gutter."""
    lines = sorted(lines, key=lambda l: (round((l["y0"] + l["y1"]) / 2, 1), l["x0"]))
    out = []
    for l in lines:
        merged = False
        cy = (l["y0"] + l["y1"]) / 2
        lh = max(l["y1"] - l["y0"], 1.0)
        for prev in reversed(out[-6:]):
            pcy = (prev["y0"] + prev["y1"]) / 2
            plh = max(prev["y1"] - prev["y0"], 1.0)
            gap = l["x0"] - prev["x1"]
            sz = max(prev["size"], l["size"], 8.0)
            cut_x = (prev["x1"] + l["x0"]) / 2
            across_gutter = (
                (0.40 * page_w <= cut_x <= 0.60 * page_w and gap > min(1.0 * sz, 9.0))
                or (prev["x1"] <= 0.505 * page_w and l["x0"] >= 0.495 * page_w and gap > 0.75 * sz)
            )
            if (abs(cy - pcy) <= 0.30 * min(lh, plh)
                    and abs((prev["size"] or sz) - (l["size"] or sz)) <= 0.7
                    and -1.5 <= gap <= max(1.45 * sz, 11.5)
                    and not across_gutter and prev["src"] == l["src"]):
                sep = "" if (is_cjk(prev["text"][-1]) or is_cjk(l["text"][0])) else " "
                prev["text"] = prev["text"].rstrip() + sep + l["text"].lstrip()
                prev["x1"] = max(prev["x1"], l["x1"])
                prev["y0"] = min(prev["y0"], l["y0"])
                prev["y1"] = max(prev["y1"], l["y1"])
                merged = True
                break
        if not merged:
            out.append(l)
    return out


def detect_columns(lines, page_w, body_size):
    body = [l for l in lines if len(l["text"]) >= 16 and body_size * 0.72 <= (l["size"] or body_size) <= body_size * 1.35]
    if len(body) < 6:
        return []
    xmin, xmax = min(l["x0"] for l in body), max(l["x1"] for l in body)
    span = xmax - xmin
    if span < 0.4 * page_w:
        return []
    narrow = [l for l in body if (l["x1"] - l["x0"]) < 0.56 * span]
    if len(narrow) < max(6, 0.30 * len(body)):
        return []
    bins = int(span) + 1
    occ = [0] * bins
    for l in narrow:
        for x in range(max(0, int(l["x0"] - xmin)), min(bins - 1, int(l["x1"] - xmin)) + 1):
            occ[x] += 1
    max_cross = max(1, int(0.08 * len(narrow)))
    gaps, x = [], 0
    while x < bins:
        if occ[x] <= max_cross:
            s = x
            while x < bins and occ[x] <= max_cross:
                x += 1
            if s > 0.22 * span and x < 0.78 * span and (x - s) >= 6:
                gaps.append((x - s, (s + x) / 2 + xmin))
        else:
            x += 1
    gaps.sort(key=lambda t: -t[0])
    chosen = []
    for _, g in gaps:
        if any(abs(g - p) < 0.25 * span for p in chosen):
            continue
        left_ls = [l for l in narrow if l["x1"] <= g]
        right_ls = [l for l in narrow if l["x0"] >= g]
        if len(left_ls) >= 3 and len(right_ls) >= 3:
            ly0, ly1 = min(l["y0"] for l in left_ls), max(l["y1"] for l in left_ls)
            ry0, ry1 = min(l["y0"] for l in right_ls), max(l["y1"] for l in right_ls)
            if min(ly1, ry1) - max(ly0, ry0) > 18:
                chosen.append(g)
                if len(chosen) == 2:
                    break
    return sorted(chosen)


def order_page(lines, page_w, body_size):
    gutters = detect_columns(lines, page_w, body_size)
    lines = sorted(lines, key=lambda l: (l["y0"], l["x0"]))
    if not gutters:
        for l in lines:
            l["col"] = 0
        return lines, 1
    out, region = [], []

    def col_of(l):
        for g in gutters:
            if l["x0"] < g - 2 and l["x1"] > g + 2:
                return -1
        return sum(1 for g in gutters if (l["x0"] + l["x1"]) / 2 > g)

    def flush():
        for c in range(len(gutters) + 1):
            out.extend(sorted([l for l in region if l["col"] == c], key=lambda l: (l["y0"], l["x0"])))
        region.clear()

    for l in lines:
        l["col"] = col_of(l)
        if l["col"] == -1:
            flush()
            out.append(l)
        else:
            region.append(l)
    flush()
    return out, len(gutters) + 1


def ingest_pdf(path: str, out_dir: str, ocr_mode: str = "auto", lang: str = "eng", max_pages: int | None = None):
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz
        except Exception:
            fitz = None

    warnings = []
    if fitz is not None:
        doc = fitz.open(path)
        if doc.needs_pass and not doc.authenticate(""):
            doc.close()
            return None, {"fatal": "encrypted", "message": "PDF requires a password"}, 2
        n = min(doc.page_count, max_pages) if max_pages else doc.page_count
        sizes = [(doc[i].rect.width, doc[i].rect.height) for i in range(n)]
        pages_lines, page_q = [], []
        for i in range(n):
            page = doc[i]
            pw, ph = sizes[i]
            d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP)
            ls = []
            for b in d.get("blocks", []):
                if b.get("type", 0) != 0:
                    continue
                for ln in b.get("lines", []):
                    if abs(ln.get("dir", (1, 0))[1]) > 0.3:
                        continue
                    spans = []
                    for s in ln.get("spans", []):
                        t = s.get("text", "")
                        if not t.strip():
                            continue
                        x0, y0, x1, y1 = s["bbox"]
                        bold = bool(s.get("flags", 0) & 16) or "bold" in s.get("font", "").lower()
                        spans.append((x0, y0, x1, y1, t, float(s.get("size", 0)), bold))
                    if spans:
                        ls.extend(split_spans_gutter_safe(spans, pw, i + 1))
            ls = merge_same_baseline_fragments(ls, pw)
            n_chars = sum(len(l["text"].replace(" ", "")) for l in ls)
            q = {"page": i + 1, "chars": n_chars, "ocr": False}
            if n_chars < 25 and ocr_mode != "off":
                if shutil.which("tesseract"):
                    with tempfile.TemporaryDirectory() as td:
                        png = os.path.join(td, "p.png")
                        page.get_pixmap(dpi=250).save(png)
                        r = subprocess.run(["tesseract", png, "stdout", "-l", lang], capture_output=True, text=True, timeout=90)
                        if r.returncode == 0 and r.stdout.strip():
                            q["ocr"] = True
                            y_cur = 50.0
                            for oln in [x.strip() for x in r.stdout.splitlines() if x.strip()]:
                                ls.append({"page": i + 1, "x0": 50.0, "y0": y_cur, "x1": pw - 50.0, "y1": y_cur + 12.0,
                                           "text": norm_text(oln), "size": 10.0, "bold": False, "src": "ocr"})
                                y_cur += 14.0
                if not q["ocr"]:
                    warnings.append({"code": "unreadable_page", "page": i + 1, "detail": "no text layer and OCR unavailable"})
                    fdir = os.path.join(out_dir, "flagged_pages")
                    os.makedirs(fdir, exist_ok=True)
                    page.get_pixmap(dpi=150).save(os.path.join(fdir, f"page_{i+1}.png"))
            pages_lines.append(ls)
            page_q.append(q)
        doc.close()
        backend = "fitz"
    elif shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", path, "-"], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            return None, {"fatal": "extract_failed", "message": r.stderr[:300]}, 2
        pages = r.stdout.split("\f")
        pages_lines, sizes, page_q = [], [], []
        for idx, pt in enumerate(pages):
            if not pt.strip() and idx == len(pages) - 1:
                continue
            ls = []
            y = 50.0
            for ln in pt.splitlines():
                if ln.strip():
                    ls.append({"page": idx + 1, "x0": 50.0, "y0": y, "x1": 540.0, "y1": y + 12.0,
                               "text": norm_text(ln.strip()), "size": 10.0, "bold": False, "src": "text"})
                y += 14.0
            pages_lines.append(ls)
            sizes.append((612.0, 792.0))
            page_q.append({"page": idx + 1, "chars": len(pt.replace(" ", "")), "ocr": False})
        backend = "pdftotext"
    else:
        return None, {"fatal": "no_backend", "message": "PyMuPDF and pdftotext unavailable"}, 3

    # Character-weighted body font size
    weights = Counter()
    for p, ls in enumerate(pages_lines):
        h = sizes[p][1]
        for l in ls:
            if 5.5 <= (l["size"] or 0) <= 15.0 and 0.08 * h <= l["y0"] <= 0.92 * h and len(l["text"]) >= 15:
                weights[round(l["size"] * 2) / 2] += len(l["text"])
    body_size = float(weights.most_common(1)[0][0]) if weights else 10.0

    # Merge drop-cap single capital letters (e.g. 28pt 'I' + 'nnate' -> 'Innate') before HF removal
    for p, ls in enumerate(pages_lines):
        drop_idx = set()
        for idx, l in enumerate(ls):
            ts = l["text"].strip()
            lh = l["y1"] - l["y0"]
            if len(ts) == 1 and ts.isupper() and (lh > 1.6 * body_size or (l["size"] or 0) > 1.5 * body_size):
                best = None
                for j, o in enumerate(ls):
                    if j == idx:
                        continue
                    if 0 <= (o["x0"] - l["x1"]) <= 16 and l["y0"] - 4 <= o["y0"] <= l["y1"]:
                        if best is None or o["y0"] < best[0]:
                            best = (o["y0"], j)
                if best is not None:
                    o = ls[best[1]]
                    o["text"] = ts + o["text"]
                    o["x0"] = min(o["x0"], l["x0"])
                    drop_idx.add(idx)
        if drop_idx:
            pages_lines[p] = [l for idx, l in enumerate(ls) if idx not in drop_idx]

    # Header/footer removal (protect tall drop-caps)
    n = len(pages_lines)
    hf_counts = Counter()
    hf_cands = {}
    for p, ls in enumerate(pages_lines):
        h = sizes[p][1]
        seen = set()
        for k, l in enumerate(ls):
            if len(l["text"].strip()) == 1 and ((l["y1"] - l["y0"]) > 1.6 * body_size or (l["size"] or 0) > 1.5 * body_size):
                continue
            if l["y0"] < 0.07 * h or l["y1"] > 0.93 * h:
                key = re.sub(r"\d+", "#", l["text"].lower()).strip()
                hf_cands[(p, k)] = key
                if key not in seen:
                    hf_counts[key] += 1
                    seen.add(key)
    thr = max(2, int(0.3 * n + 0.5))
    hf_skip = {pk for pk, key in hf_cands.items()
               if re.fullmatch(r"(page\s*)?[#ivxlc]+(\s*(/|of)\s*#)?", key, re.I) or (n >= 2 and hf_counts[key] >= thr)}

    # Build ordered paragraph segments
    raw_blocks = []
    for p, ls in enumerate(pages_lines):
        pw, ph = sizes[p]
        body_ls = [l for k, l in enumerate(ls) if (p, k) not in hf_skip]
        ordered, ncols = order_page(body_ls, pw, body_size)
        page_q[p]["columns"] = ncols
        cur = None
        for l in ordered:
            t = l["text"]
            low = re.sub(r"^[\d\.\sIVX]+", "", t.lower()).strip(" .:")
            is_banner = low in BANNER_WORDS or t.lower().startswith("doi:")
            is_head = (not is_banner and len(t) >= 3 and len(t) <= 120 and (
                low in KNOWN_HEADINGS
                or (HEADING_RE.match(t) and (l["bold"] or (l["size"] or body_size) >= body_size * 1.12))
                or ((l["size"] or body_size) >= body_size * 1.25 and len(t.split()) <= 18 and not t.endswith("."))
            ))
            is_cap = is_caption_start(t)
            start_new = cur is None
            if cur is not None:
                prev = cur["_last"]
                lh = max(prev["y1"] - prev["y0"], body_size, 1.0)
                vgap = l["y0"] - prev["y1"]
                same_col = l.get("col") == prev.get("col")
                sz_l, sz_p = (l["size"] or body_size), (prev["size"] or body_size)
                size_jump = abs(sz_l - sz_p) > max(1.0, 0.12 * body_size)
                prev_end = bool(re.search(r"[\.\?!:。？！：]$", prev["text"]))
                prev_short = (prev["x1"] < cur["x1"] - 0.16 * max(cur["x1"] - cur["x0"], 1.0)) and prev_end
                # Keep multi-line large page-1 titles merged into one heading block
                same_title_line = (p == 0 and cur["_is_head"] and is_head and sz_l >= body_size * 1.25
                                   and not size_jump and same_col and 0 <= vgap <= 1.2 * lh and not prev_end)
                if not same_title_line and (not same_col or vgap > 0.85 * lh or vgap < -0.5 * lh or size_jump or is_head or is_cap or cur["_is_head"] or prev_short):
                    start_new = True
            if start_new:
                if cur is not None:
                    raw_blocks.append(cur)
                cur = {"page": p + 1, "x0": l["x0"], "y0": l["y0"], "x1": l["x1"], "y1": l["y1"], "text": t,
                       "size": l["size"] or body_size, "col": l.get("col", 0), "src": l["src"],
                       "_last": l, "_is_head": is_head, "_is_cap": is_cap}
            else:
                cur["text"] = join_lines(cur["text"], t)
                cur["x0"] = min(cur["x0"], l["x0"]); cur["x1"] = max(cur["x1"], l["x1"]); cur["y1"] = max(cur["y1"], l["y1"])
                cur["_last"] = l
        if cur is not None:
            raw_blocks.append(cur)

    # Identify pages/y-bands above Figure captions to isolate figure labels from translation batches
    fig_y_bands = defaultdict(list)
    fig_pages = set()
    for b in raw_blocks:
        ts = b["text"].strip()
        if b["_is_cap"] and re.match(r"^\s*(Fig|FIG|Figure|FIGURE|图|Scheme|Chart|Extended Data Fig)", ts):
            fig_pages.add(b["page"])
            fig_y_bands[b["page"]].append((0.0, b["y0"]))

    # Auto-detect unheaded bibliography run in latter half of paper (e.g. Nat Immunol)
    auto_ref_idx = None
    for bi, b in enumerate(raw_blocks):
        if b["page"] < max(2, int(n * 0.55)):
            continue
        if re.match(r"^(?:\[1\]|1\.)(?:\s|$)", b["text"].strip()):
            win = raw_blocks[bi:min(len(raw_blocks), bi + 16)]
            nh = sum(1 for x in win if re.match(r"^(?:\[\d{1,3}\]|\d{1,3}\.)(?:\s|$)", x["text"].strip()))
            yh = sum(1 for x in win if re.search(r"\b(?:19|20)\d{2}\b", x["text"]))
            if nh >= 3 and yh >= 3:
                auto_ref_idx = bi
                break

    # Assign anchors, types, sections, and cross-page continuation
    pre_segs, per_page, cur_sec = [], Counter(), None
    in_refs = False
    for bi, b in enumerate(raw_blocks):
        per_page[b["page"]] += 1
        anchor = f"p{b['page']}-b{per_page[b['page']]}"
        t = b["text"].strip()
        low = re.sub(r"^[\d\.\sIVX]+", "", t.lower()).strip(" .:")
        if auto_ref_idx is not None and bi == auto_ref_idx:
            in_refs = True
        in_fig_band = any(y0 <= b["y1"] <= y1 for (y0, y1) in fig_y_bands.get(b["page"], []))
        if low in BANNER_WORDS or t.lower().startswith("doi:") or (len(t) <= 60 and URL_HEADER_RE.match(t)):
            typ = "figure_label"
        elif low in KNOWN_HEADINGS or b["_is_head"] or (in_refs and t.isupper() and 2 <= len(t.split()) <= 5 and b["size"] >= body_size + 0.5):
            # Headings (e.g. Results, Discussion, ONLINE METHODS) ALWAYS take priority and exit in_refs
            typ = "heading"
            cur_sec = t
            if low in REF_HEADINGS:
                in_refs = True
            elif in_refs:
                in_refs = False
        elif b["_is_cap"]:
            typ = classify_caption_block(t)
        elif not in_refs and (
            (len(t) <= 2 and re.fullmatch(r"[A-Za-z0-9\+\-–%]+", t))
            or AXIS_TICK_RE.match(t)
            or (b["page"] in fig_pages and (
                (b["size"] < body_size * 0.80 and len(t) <= 80 and not re.search(r"[\.\?!。？！]$", t))
                or (in_fig_band and len(t) <= 45 and not re.search(r"[\.\?!。？！]$", t))
                or (len(t) <= 22 and not re.search(r"[\.\?!:。？！：]$", t))
                or (GENOTYPE_RE.search(t) and len(t) <= 45 and not re.search(r"[\.\?!。？！]$", t))
            ))
            or (len(t) <= 20 and b["size"] < body_size * 0.88 and not re.search(r"[\.\?!:。？！：]$", t))
        ):
            typ = "figure_label"
        elif in_refs:
            typ = "reference"
        else:
            typ = "paragraph"
        pre_segs.append({
            "anchor": anchor, "page": b["page"],
            "bbox": [round(b["x0"], 1), round(b["y0"], 1), round(b["x1"], 1), round(b["y1"], 1)],
            "size": b["size"], "type": typ, "section": cur_sec, "source_origin": b["src"], "source_text": t,
        })

    # Merge adjacent split multi-line title/heading blocks (same page, same size, tight vgap)
    merged_segs = []
    for s in pre_segs:
        if (merged_segs and s["type"] == "heading" and merged_segs[-1]["type"] == "heading"
                and s["page"] == merged_segs[-1]["page"]
                and abs(s["size"] - merged_segs[-1]["size"]) <= 0.8
                and not re.search(r"[\.\?!。？！]$", merged_segs[-1]["source_text"])):
            low_s = re.sub(r"^[\d\.\sIVX]+", "", s["source_text"].lower()).strip(" .:")
            vgap = s["bbox"][1] - merged_segs[-1]["bbox"][3]
            if low_s not in KNOWN_HEADINGS and -4 <= vgap <= 1.6 * max(s["size"], 10.0):
                prev = merged_segs[-1]
                old_sec = s["source_text"]
                prev["source_text"] = prev["source_text"].rstrip() + " " + s["source_text"].lstrip()
                prev["bbox"] = [min(prev["bbox"][0], s["bbox"][0]), min(prev["bbox"][1], s["bbox"][1]),
                                max(prev["bbox"][2], s["bbox"][2]), max(prev["bbox"][3], s["bbox"][3])]
                prev["section"] = prev["source_text"]
                # Update any subsequent segments' section if needed (handled below)
                continue
        # Merge bare caption label (e.g. 'Fig. 4') with surrounding caption title (if preceding paragraph
        # ends mid-sentence on same page) and immediately following caption body
        if (merged_segs and merged_segs[-1]["type"] == "figure_label"
                and CAPTION_RE.match(merged_segs[-1]["source_text"]) and len(merged_segs[-1]["source_text"]) <= 14
                and s["type"] == "paragraph" and s["page"] == merged_segs[-1]["page"]):
            vgap = s["bbox"][1] - merged_segs[-1]["bbox"][3]
            if -6 <= vgap <= 28 and len(s["source_text"]) >= 30:
                lbl = merged_segs[-1]
                if (len(merged_segs) >= 2 and merged_segs[-2]["type"] == "paragraph"
                        and merged_segs[-2]["page"] == lbl["page"]
                        and not re.search(r"[\.\?!。？！]$", merged_segs[-2]["source_text"])
                        and -24 <= (lbl["bbox"][1] - merged_segs[-2]["bbox"][3]) <= 28):
                    prev2 = merged_segs[-2]
                    combined = lbl["source_text"].rstrip() + " " + prev2["source_text"].rstrip() + " " + s["source_text"].lstrip()
                    prev2["type"] = classify_caption_block(combined)
                    prev2["source_text"] = combined
                    prev2["bbox"] = [min(prev2["bbox"][0], lbl["bbox"][0], s["bbox"][0]),
                                     min(prev2["bbox"][1], lbl["bbox"][1], s["bbox"][1]),
                                     max(prev2["bbox"][2], lbl["bbox"][2], s["bbox"][2]),
                                     max(prev2["bbox"][3], lbl["bbox"][3], s["bbox"][3])]
                    merged_segs.pop()
                    continue
                combined = lbl["source_text"].rstrip() + " " + s["source_text"].lstrip()
                lbl["type"] = classify_caption_block(combined)
                lbl["source_text"] = combined
                lbl["bbox"] = [min(lbl["bbox"][0], s["bbox"][0]), min(lbl["bbox"][1], s["bbox"][1]),
                               max(lbl["bbox"][2], s["bbox"][2]), max(lbl["bbox"][3], s["bbox"][3])]
                continue
        merged_segs.append(s)

    # Re-propagate clean section names after heading merge (assign unheaded refs to "References")
    cur_sec = None
    for s in merged_segs:
        if s["type"] == "heading":
            cur_sec = s["source_text"]
        elif s["type"] == "reference":
            cur_low = re.sub(r"^[\d\.\sIVX]+", "", (cur_sec or "").lower()).strip(" .:")
            if cur_low not in REF_HEADINGS:
                cur_sec = "References"
        s["section"] = cur_sec

    # Rebuild reference segments cleanly by sequential printed numbering (fixes split/merged refs)
    ref_raw = [s for s in merged_segs if s["type"] == "reference"]
    rebuilt_refs = []
    rescued_after_refs = []
    if ref_raw:
        parts, spans, pos = [], [], 0
        for r in ref_raw:
            t = r["source_text"].strip()
            if not t:
                continue
            if parts:
                parts.append(" ")
                pos += 1
            spans.append((pos, pos + len(t), r))
            parts.append(t)
            pos += len(t)
        full = "".join(parts)
        br_hits = list(re.finditer(r"(?:^|\s)\[(\d{1,3})\]\s+", full))
        dot_hits = list(re.finditer(r"(?:^|(?<=[\s\.\)\]]))(\d{1,3})\.(?:\s+(?=[A-Za-z\u4e00-\u9fff])|\s*$)", full))
        cands = [(m.start(), int(m.group(1))) for m in (br_hits if len(br_hits) >= max(2, len(dot_hits) // 2) else dot_hits)]
        cuts, expected = [], 1
        for st, num in cands:
            if expected <= num <= expected + 4:
                cuts.append((st, num))
                expected = num + 1
        raw_nums = [num for _, num in cands if 1 <= num <= 300]
        max_printed = max(raw_nums) if raw_nums else 0
        if cuts:
            for k, (st, num) in enumerate(cuts):
                en = cuts[k + 1][0] if k + 1 < len(cuts) else len(full)
                txt = full[st:en].strip()
                src_r = next((r for s0, s1, r in spans if s0 <= st < s1), spans[-1][2])
                # Safety valve: if ONLINE METHODS / STAR METHODS got swallowed into a reference entry, rescue it!
                m_meth = METHOD_SPLIT_RE.search(txt) if len(txt) > 800 else None
                if m_meth:
                    ref_part = txt[:m_meth.start()].strip()
                    meth_part = txt[m_meth.start():].strip()
                    if ref_part:
                        rebuilt_refs.append({**src_r, "source_text": ref_part, "ref_label": str(num)})
                    meth_title = m_meth.group(1)
                    meth_body = meth_part[len(meth_title):].strip()
                    rescued_after_refs.append({**src_r, "type": "heading", "section": meth_title, "source_text": meth_title})
                    if meth_body:
                        # Split rescued methods into sentence-bounded paragraphs <= 1800 chars
                        buf = ""
                        for sent in re.split(r"(?<=[\.\?!])\s+", meth_body):
                            if buf and len(buf) + len(sent) > 1600:
                                rescued_after_refs.append({**src_r, "type": "paragraph", "section": meth_title, "source_text": buf.strip()})
                                buf = sent
                            else:
                                buf = (buf + " " + sent).strip()
                        if buf:
                            rescued_after_refs.append({**src_r, "type": "paragraph", "section": meth_title, "source_text": buf.strip()})
                else:
                    rebuilt_refs.append({**src_r, "source_text": txt, "ref_label": str(num)})
            # Boundary repair: if ref N starts with "N. <lowercase>" and ref N-1 has trailing author after "(YYYY)."
            for k in range(1, len(rebuilt_refs)):
                cur_t = rebuilt_refs[k]["source_text"]
                m_low = re.match(r"^(\d{1,3}\.)\s+([a-z].*)$", cur_t)
                if m_low:
                    prev_t = rebuilt_refs[k - 1]["source_text"]
                    m_tail = re.search(r"(\((?:19|20)\d{2}\)\.?)\s+([A-Z][A-Za-z\-]+,\s+[A-Z].*)$", prev_t)
                    if m_tail:
                        rebuilt_refs[k - 1]["source_text"] = prev_t[:m_tail.end(1)].strip()
                        rebuilt_refs[k]["source_text"] = f"{m_low.group(1)} {m_tail.group(2).strip()} {m_low.group(2).strip()}"
            # Secondary reclassification: rescue trailing numbered references (e.g. 51-54) from rescued_after_refs or post-ref paragraphs
            max_rebuilt_num = max((int(r["ref_label"]) for r in rebuilt_refs if str(r.get("ref_label", "")).isdigit()), default=0)
            if max_rebuilt_num >= 5:
                next_ref_re = re.compile(r"(?:^|(?<=[\s\.\)\]]))(\d{1,3})\.\s+(?=[A-Z][A-Za-z\-]+,\s+[A-Z])")

                def split_trailing_refs(seg_list: list[dict]) -> list[dict]:
                    nonlocal max_rebuilt_num
                    kept = []
                    for item in seg_list:
                        if item["type"] != "paragraph":
                            kept.append(item)
                            continue
                        txt = item["source_text"].strip()
                        hits = [m for m in next_ref_re.finditer(txt) if max_rebuilt_num < int(m.group(1)) <= max_rebuilt_num + 15]
                        if hits and re.search(r"\b(?:19|20)\d{2}\b", txt[hits[0].start():]):
                            prefix = txt[:hits[0].start()].strip()
                            if prefix:
                                kept.append({**item, "source_text": prefix})
                            for hi, hm in enumerate(hits):
                                hen = hits[hi + 1].start() if hi + 1 < len(hits) else len(txt)
                                rtxt = txt[hm.start():hen].strip()
                                rnum = int(hm.group(1))
                                if rtxt:
                                    rebuilt_refs.append({**item, "type": "reference", "section": "References", "source_text": rtxt, "ref_label": str(rnum)})
                                    max_rebuilt_num = max(max_rebuilt_num, rnum)
                        else:
                            kept.append(item)
                    return kept

                rescued_after_refs = split_trailing_refs(rescued_after_refs)
                merged_segs = split_trailing_refs(merged_segs)

            if max_printed >= 5 and len(rebuilt_refs) < max_printed * 0.85:
                warnings.append({"code": "references_merged",
                                 "detail": f"rebuilt {len(rebuilt_refs)} references vs max printed {max_printed}"})
            ref_lens = [len(r["source_text"]) for r in rebuilt_refs]
            if ref_lens:
                med_rl = statistics.median(ref_lens)
                max_rl = max(ref_lens)
                if max_rl > 1500 and max_rl > 5 * max(med_rl, 1):
                    warnings.append({"code": "reference_entry_oversized",
                                     "detail": f"max reference length {max_rl} chars (median {int(med_rl)})"})
        else:
            rebuilt_refs = ref_raw

    # Assemble final segments preserving position of reference block run + any rescued methods
    segments = []
    refs_inserted = False
    for s in merged_segs:
        if s["type"] == "reference":
            if not refs_inserted:
                refs_inserted = True
                for r in rebuilt_refs:
                    segments.append({
                        "seg_id": f"S{len(segments)+1:03d}", "anchor": r["anchor"], "page": r["page"],
                        "bbox": r["bbox"], "type": "reference", "section": r["section"],
                        "source_origin": r["source_origin"], "source_text": r["source_text"],
                        "entities": extract_protected_entities(r["source_text"]),
                    })
                for rs in rescued_after_refs:
                    segments.append({
                        "seg_id": f"S{len(segments)+1:03d}", "anchor": rs["anchor"], "page": rs["page"],
                        "bbox": rs["bbox"], "type": rs["type"], "section": rs["section"],
                        "source_origin": rs["source_origin"], "source_text": rs["source_text"],
                        "entities": extract_protected_entities(rs["source_text"]),
                    })
            continue
        segments.append({
            "seg_id": f"S{len(segments)+1:03d}", "anchor": s["anchor"], "page": s["page"],
            "bbox": s["bbox"], "type": s["type"], "section": s["section"],
            "source_origin": s["source_origin"], "source_text": s["source_text"],
            "entities": extract_protected_entities(s["source_text"]),
        })
    # Cross-page continuation tagging
    for k in range(len(segments) - 1):
        a, b2 = segments[k], segments[k + 1]
        if a["type"] == "paragraph" and b2["type"] == "paragraph" and b2["page"] == a["page"] + 1:
            if not re.search(r"[\.\?!。？！:：;；]$", a["source_text"]) and (b2["source_text"][:1].islower() or is_cjk(b2["source_text"][:1])):
                a["continues_to"] = b2["seg_id"]
                b2["continued_from"] = a["seg_id"]

    meta = {"source": os.path.abspath(path), "format": "pdf", "backend": backend,
            "pages": n, "body_font_size": body_size, "segments": len(segments)}
    quality = {"pages": page_q, "warnings": warnings}
    return {"meta": meta, "segments": segments, "quality": quality}, quality, (0 if segments else 4)


def ingest_text_or_md(path: str):
    raw = open(path, encoding="utf-8", errors="replace").read()
    ext = os.path.splitext(path)[1].lower()
    segments, cur_sec, in_refs = [], None, False
    para_buf = []

    def flush_para():
        if not para_buf:
            return
        t = " ".join(para_buf).strip()
        para_buf.clear()
        if not t:
            return
        typ = classify_caption_block(t) if is_caption_start(t) else ("reference" if in_refs else "paragraph")
        segments.append({
            "seg_id": f"S{len(segments)+1:03d}", "anchor": f"p1-b{len(segments)+1}",
            "page": 1, "bbox": None, "type": typ, "section": cur_sec,
            "source_origin": "text", "source_text": t, "entities": extract_protected_entities(t),
        })

    for line in raw.splitlines():
        s = line.strip()
        if not s:
            flush_para()
            continue
        m_h = re.match(r"^(#{1,6})\s+(.+)$", s)
        low_s = re.sub(r"^[\d\.\sIVXLC]+", "", s.lower()).strip(" .:")
        is_plain_head = (
            not m_h and not para_buf and 3 <= len(s) <= 100 and not re.search(r"[\.\?!。？！]$", s)
            and (low_s in KNOWN_HEADINGS or (HEADING_RE.match(s) and len(s.split()) <= 12))
        )
        if m_h or is_plain_head:
            flush_para()
            ht = m_h.group(2).strip() if m_h else s
            cur_sec = ht
            low = re.sub(r"^[\d\.\sIVXLC]+", "", ht.lower()).strip(" .:")
            in_refs = low in REF_HEADINGS
            segments.append({
                "seg_id": f"S{len(segments)+1:03d}", "anchor": f"p1-b{len(segments)+1}",
                "page": 1, "bbox": None, "type": "heading", "section": cur_sec,
                "source_origin": "text", "source_text": ht, "entities": extract_protected_entities(ht),
            })
        else:
            para_buf.append(s)
    flush_para()
    meta = {"source": os.path.abspath(path), "format": ext.lstrip(".") or "txt", "backend": "text", "pages": 1, "segments": len(segments)}
    quality = {"pages": [{"page": 1, "chars": len(raw.replace(" ", "")), "ocr": False}], "warnings": []}
    return {"meta": meta, "segments": segments, "quality": quality}, quality, (0 if segments else 4)


def split_oversized_segments(segments: list[dict], max_chars: int) -> list[dict]:
    """Split any single translatable segment exceeding max_chars at sentence boundaries."""
    out = []
    for s in segments:
        if s["type"] in ("figure_label", "reference") or len(s["source_text"]) <= max_chars:
            out.append(s)
            continue
        sents = re.split(r"(?<=[\.\?!。？！])\s+", s["source_text"])
        buf, parts = "", []
        for sent in sents:
            if buf and len(buf) + len(sent) + 1 > max_chars:
                parts.append(buf.strip())
                buf = sent
            else:
                buf = (buf + " " + sent).strip() if buf else sent
        if buf:
            parts.append(buf.strip())
        if len(parts) <= 1:
            out.append(s)
            continue
        orig_anchor = s["anchor"]
        for pi, pt in enumerate(parts, 1):
            ns = dict(s)
            ns["source_text"] = pt
            ns["split_from"] = orig_anchor
            ns["split_part"] = f"{pi}/{len(parts)}"
            ns["entities"] = extract_protected_entities(pt)
            out.append(ns)
    for idx, s in enumerate(out, 1):
        s["seg_id"] = f"S{idx:03d}"
    return out


def apply_scope_filter(segments: list[dict], page_set: set[int] | None, sec_filters: list[str] | None):
    """Mark segments in_scope=True/False when --pages or --sections is specified."""
    for s in segments:
        ok = True
        if page_set is not None and s["page"] not in page_set:
            ok = False
        if ok and sec_filters:
            sec_low = (s.get("section") or "").lower()
            txt_low = (s.get("source_text") or "").lower()
            ok = any(sf in sec_low or (s["type"] == "heading" and sf in txt_low) for sf in sec_filters)
        s["in_scope"] = ok


def build_chunks(segments: list[dict], max_chars: int = 3200, skip_refs: bool = False) -> list[dict]:
    """Pack in-scope translatable segments into sequential batches (excludes figure_label so prev_context stays clean)."""
    chunks, cur, cur_len = [], [], 0
    for seg in segments:
        if not seg.get("in_scope", True):
            continue
        if seg["type"] == "figure_label":
            continue
        if skip_refs and seg["type"] == "reference":
            continue
        slen = len(seg["source_text"])
        if cur and cur_len + slen > max_chars:
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(seg)
        cur_len += slen
    if cur:
        chunks.append(cur)
    out = []
    for ci, grp in enumerate(chunks, 1):
        prev_ctx = out[-1]["segments"][-1]["source_text"][-260:] if out else ""
        out.append({
            "chunk_id": f"C{ci:02d}",
            "seg_range": [grp[0]["seg_id"], grp[-1]["seg_id"]],
            "prev_context": prev_ctx,
            "segments": [{"seg_id": s["seg_id"], "anchor": s["anchor"], "page": s["page"],
                          "type": s["type"], "section": s["section"], "source_text": s["source_text"]}
                         for s in grp],
        })
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input_file", nargs="?")
    ap.add_argument("--out", default="work/ingest")
    ap.add_argument("--ocr", default="auto", choices=["auto", "off", "force"])
    ap.add_argument("--lang", default="eng")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--max-chars", type=int, default=3200, help="max chars per translation chunk")
    ap.add_argument("--skip-refs", action="store_true", help="exclude reference entries from translation chunks")
    ap.add_argument("--pages", default=None, help="optional page range filter, e.g. '1-3,5'")
    ap.add_argument("--sections", default=None, help="optional comma-separated section name filter, e.g. 'Abstract,Methods'")
    ap.add_argument("--probe", action="store_true")
    a = ap.parse_args(argv)
    if a.probe or not a.input_file:
        print(json.dumps(probe(), ensure_ascii=False, indent=2))
        return 0
    if not os.path.exists(a.input_file):
        print(json.dumps({"fatal": "not_found", "path": a.input_file}))
        return 2
    t0 = time.time()
    os.makedirs(a.out, exist_ok=True)
    ext = os.path.splitext(a.input_file)[1].lower()
    if ext == ".pdf":
        data, quality, code = ingest_pdf(a.input_file, a.out, a.ocr, a.lang, a.max_pages)
    else:
        data, quality, code = ingest_text_or_md(a.input_file)
    if data is None:
        with open(os.path.join(a.out, "quality.json"), "w", encoding="utf-8") as f:
            json.dump(quality, f, ensure_ascii=False, indent=2)
        print(json.dumps(quality, ensure_ascii=False))
        return code
    data["segments"] = split_oversized_segments(data["segments"], a.max_chars)
    page_set = parse_page_spec(a.pages)
    sec_filters = [x.strip().lower() for x in a.sections.split(",") if x.strip()] if a.sections else None
    apply_scope_filter(data["segments"], page_set, sec_filters)
    chunks = build_chunks(data["segments"], a.max_chars, a.skip_refs)
    oversized = [c["chunk_id"] for c in chunks if sum(len(s["source_text"]) for s in c["segments"]) > a.max_chars]
    if oversized:
        quality.setdefault("warnings", []).append({
            "code": "chunk_oversized",
            "detail": f"{len(oversized)} chunk(s) exceed max_chars={a.max_chars}: {oversized[:5]}",
        })
    data["meta"]["elapsed_s"] = round(time.time() - t0, 2)
    data["meta"]["segments"] = len(data["segments"])
    data["meta"]["in_scope_segments"] = sum(1 for s in data["segments"] if s.get("in_scope", True) and s["type"] != "figure_label" and not (a.skip_refs and s["type"] == "reference"))
    data["meta"]["chunks"] = len(chunks)
    data["meta"]["skip_refs"] = bool(a.skip_refs)
    data["meta"]["max_chars"] = a.max_chars
    if a.pages or a.sections:
        data["meta"]["selected_scope"] = {"pages": a.pages, "sections": a.sections}
    with open(os.path.join(a.out, "segments.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with open(os.path.join(a.out, "quality.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": data["meta"], **quality}, f, ensure_ascii=False, indent=2)
    cdir = os.path.join(a.out, "chunks")
    os.makedirs(cdir, exist_ok=True)
    for ch in chunks:
        with open(os.path.join(cdir, f"{ch['chunk_id']}.json"), "w", encoding="utf-8") as f:
            json.dump(ch, f, ensure_ascii=False, indent=2)
    print(json.dumps({
        "out": os.path.abspath(a.out), "format": data["meta"]["format"], "pages": data["meta"]["pages"],
        "segments": len(data["segments"]), "chunks": len(chunks),
        "counts": dict(Counter(s["type"] for s in data["segments"])),
        "warnings": [w["code"] for w in quality.get("warnings", [])], "elapsed_s": data["meta"]["elapsed_s"],
    }, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
