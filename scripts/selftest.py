#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py - 9-suite self-contained regression & adversarial verification test for
weekly-skill (文献翻译).

Verifies:
  1. Markdown ingestion & deterministic segment numbering (S001..Snnn)
  2. 12pt-gutter two-column PDF ingestion without cross-column interleaving
  3. Automatic acronym & domain term extraction + seed glossary merge
  4. Formula & citation placeholder protection (`⟦P001⟧`) and lossless restoration
  5. Adversarial QA: missing segment rejected (rc=1)
  6. Adversarial QA: glossary violation rejected (rc=1)
  7. Adversarial QA: altered number / missing Fig ref / missing citation rejected (rc=1)
  8. Adversarial QA: dropped negation (polarity flip) & untranslated English rejected (rc=1)
  9. End-to-end valid translation -> qa_verify pass -> make_result bilingual.md + strict validate
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def run(cmd, expect_rc=0):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != expect_rc:
        print(f"ASSERT FAIL rc={r.returncode} (expected {expect_rc}): {cmd}")
        print("STDOUT:", r.stdout[:1000])
        print("STDERR:", r.stderr[:1000])
        sys.exit(1)
    return r.stdout


def build_narrow_gutter_pdf(path: str):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    w, h = letter
    c = canvas.Canvas(path, pagesize=letter)
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(w / 2, h - 60, "Regulation of Innate Lymphoid Cells in Colitis")
    c.setFont("Helvetica", 9.5)
    # Left column up to ~292pt; Right column starts at 304pt (12pt narrow journal gutter)
    y = h - 105
    for ln in [
        "Innate lymphoid cells (ILCs) mainly reside",
        "in mucosal surfaces and maintain homeostasis",
        "during intestinal inflammation [1].",
        "Knockout mice did not show recovery (Fig. 1a).",
    ]:
        c.drawString(54, y, ln)
        y -= 13
    y = h - 105
    for ln in [
        "Treatment reduced colitis score by 42.5%",
        "with p < 0.001 compared to vehicle controls.",
        "This effect was observed without toxicity [2].",
        "See Table 1 for detailed cohort statistics.",
    ]:
        c.drawString(304, y, ln)
        y -= 13
    c.showPage()
    c.save()


def main():
    with tempfile.TemporaryDirectory() as td:
        # 1. Markdown sample with formula, citation, figure ref, negation, dose (5 mg/kg), plural term (ILC3s)
        md_path = os.path.join(td, "sample.md")
        open(md_path, "w", encoding="utf-8").write(
            "# 1 Introduction\n\n"
            "Innate lymphoid cells (ILC3s) do not require adaptive receptors at 5 mg/kg and reduce score by 42.5% (Fig. 1a) [12].\n\n"
            "The loss is defined as $L = \\sum_i w_i x_i^2$ without regularization in Table 1.\n"
        )
        ing_dir = os.path.join(td, "ingest_md")
        s_md = json.loads(run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_path, "--out", ing_dir]))
        assert s_md["segments"] == 3, s_md

        # 2. 12pt-gutter two-column PDF check (if reportlab + pymupdf installed)
        try:
            import reportlab  # noqa
            import pymupdf  # noqa
            pdf_path = os.path.join(td, "narrow.pdf")
            build_narrow_gutter_pdf(pdf_path)
            ing_pdf = os.path.join(td, "ingest_pdf")
            run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), pdf_path, "--out", ing_pdf])
            pdoc = json.load(open(os.path.join(ing_pdf, "segments.json"), encoding="utf-8"))
            assert pdoc["quality"]["pages"][0]["columns"] == 2, pdoc["quality"]
            joined = "\n".join(s["source_text"] for s in pdoc["segments"])
            assert joined.index("mucosal surfaces") < joined.index("42.5%"), "Two-column order broken!"
        except ImportError:
            pass

        # 3. Term extraction + seed glossary merge (singular ILC3 must match plural ILC3s!)
        seed_path = os.path.join(td, "seed.json")
        json.dump({"innate lymphoid cells": "固有淋巴细胞", "ILC3": "ILC3"}, open(seed_path, "w", encoding="utf-8"))
        gloss_path = os.path.join(td, "glossary.json")
        run([sys.executable, os.path.join(SCRIPTS, "term_extract.py"),
             os.path.join(ing_dir, "segments.json"), "--seed", seed_path, "--out", gloss_path])
        gloss = json.load(open(gloss_path, encoding="utf-8"))
        assert gloss["locked_terms"] >= 1

        # 4. Placeholder protection & restoration
        masked = os.path.join(td, "masked.json")
        pmap = os.path.join(td, "pmap.json")
        p_out = json.loads(run([sys.executable, os.path.join(SCRIPTS, "protect_restore.py"), "protect",
                                os.path.join(ing_dir, "segments.json"), "--out", masked, "--map", pmap]))
        assert p_out["total_placeholders"] >= 2, p_out  # [12] and $L = ...$

        masked_data = json.load(open(masked, encoding="utf-8"))
        # Build a valid translation using protected placeholders
        p_s2 = [k for k in json.load(open(pmap, encoding="utf-8")).get("S002", {}).keys()][0]
        p_s3 = [k for k in json.load(open(pmap, encoding="utf-8")).get("S003", {}).keys()][0]
        raw_trans = os.path.join(td, "raw_trans.json")
        restored_trans = os.path.join(td, "restored_trans.json")
        json.dump({"translations": [
            {"seg_id": "S001", "target_text": "1 引言"},
            {"seg_id": "S002", "target_text": f"固有淋巴细胞（ILC3）在 5 mg/kg 下不需要适应性受体，并将评分降低了 42.5%（图 1a）{p_s2}。"},
            {"seg_id": "S003", "target_text": f"表 1 中该损失定义为 {p_s3}，不含正则项。"},
        ]}, open(raw_trans, "w", encoding="utf-8"), ensure_ascii=False)
        run([sys.executable, os.path.join(SCRIPTS, "protect_restore.py"), "restore",
             raw_trans, "--map", pmap, "--out", restored_trans, "--strict"])
        rt_data = json.load(open(restored_trans, encoding="utf-8"))
        assert "$L = \\sum_i w_i x_i^2$" in rt_data["translations"][2]["target_text"]
        assert "[12]" in rt_data["translations"][1]["target_text"]

        # 5-8. Adversarial QA checks (each MUST fail with rc=1 under --strict)
        seg_json = os.path.join(ing_dir, "segments.json")
        bad_cases = [
            # 5. Missing segment S003
            ("missing_segment", rt_data["translations"][:2]),
            # 6. Glossary violation on plural form ("ILC3s" in source, "ILC3" locked, missing in target)
            ("glossary_violation", [
                rt_data["translations"][0],
                {"seg_id": "S002", "target_text": "固有淋巴细胞在 5 mg/kg 下不需要适应性受体，并将评分降低了 42.5%（图 1a）[12]。"},
                rt_data["translations"][2],
            ]),
            # 7a. Substring trap: 5 mg/kg altered to 15 mg/kg MUST fail (number_mismatch + number_unsupported)
            ("number_mismatch", [
                rt_data["translations"][0],
                {"seg_id": "S002", "target_text": "固有淋巴细胞（ILC3）在 15 mg/kg 下不需要适应性受体，并将评分降低了 42.5%（图 1a）[12]。"},
                rt_data["translations"][2],
            ]),
            # 7b. Fabricated extra number (50) MUST fail with number_unsupported
            ("number_unsupported", [
                rt_data["translations"][0],
                {"seg_id": "S002", "target_text": "固有淋巴细胞（ILC3）在 5 mg/kg（共 50 例）下不需要适应性受体，并将评分降低了 42.5%（图 1a）[12]。"},
                rt_data["translations"][2],
            ]),
            # 8. Dropped negation (polarity flip!) & untranslated English
            ("negation_dropped", [
                rt_data["translations"][0],
                {"seg_id": "S002", "target_text": "固有淋巴细胞（ILC3）在 5 mg/kg 下需要适应性受体，并将评分降低了 42.5%（图 1a）[12]。"},
                {"seg_id": "S003", "target_text": "The loss is defined as $L = \\sum_i w_i x_i^2$ without regularization in Table 1."},
            ]),
        ]
        for expected_code, bad_list in bad_cases:
            bp = os.path.join(td, f"bad_{expected_code}.json")
            json.dump({"translations": bad_list}, open(bp, "w", encoding="utf-8"), ensure_ascii=False)
            rep = json.loads(run([sys.executable, os.path.join(SCRIPTS, "qa_verify.py"),
                                  seg_json, bp, "--glossary", gloss_path, "--strict"], expect_rc=1))
            codes = {e["code"] for e in rep["errors"]}
            assert expected_code in codes, f"Expected {expected_code}, got {codes}"

        # 9. Valid translation -> qa_verify pass -> make_result finalize + strict validate
        qa_path = os.path.join(td, "qa.json")
        qa_ok = json.loads(run([sys.executable, os.path.join(SCRIPTS, "qa_verify.py"),
                                seg_json, restored_trans, "--glossary", gloss_path, "--out", qa_path, "--strict"]))
        assert qa_ok["all_passed"] is True

        # 9. Valid translation -> auto-promote partial->success (even without answers.json!) + strict validate
        case_path = os.path.join(td, "case.json")
        res_path = os.path.join(td, "output", "result.json")
        json.dump({"case_id": "tr-001", "output_contract": {"translation": "str", "bilingual_pairs": "list", "glossary": "list", "qa": "dict"}},
                  open(case_path, "w", encoding="utf-8"))
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "init", "--case", case_path, "--out", res_path])
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_path, "--segments", seg_json, "--translations", restored_trans,
             "--glossary", gloss_path, "--qa", qa_path, "--out", res_path])
        final_res = json.load(open(res_path, encoding="utf-8"))
        assert final_res["status"] == "success", f"Expected auto-promoted status=='success', got {final_res['status']}"
        val = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate",
                              "--case", case_path, "--result", res_path]))
        assert val["valid"] is True
        assert os.path.exists(os.path.join(td, "output", "bilingual.md"))

        # 10. Null required contract field MUST fail validate even when status=='partial'
        case_bad = os.path.join(td, "case_bad.json")
        res_bad = os.path.join(td, "output_bad", "result.json")
        json.dump({"case_id": "tr-002", "output_contract": {"translation": "str", "unknown_required_field": "str"}},
                  open(case_bad, "w", encoding="utf-8"))
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "init", "--case", case_bad, "--out", res_bad])
        val_bad = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate",
                                  "--case", case_bad, "--result", res_bad], expect_rc=1))
        assert val_bad["valid"] is False

        # 11. Finalize WITHOUT --qa MUST stay 'partial' (never claim 'verified by QA')
        res_noqa = os.path.join(td, "output_noqa", "result.json")
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_path, "--segments", seg_json, "--translations", restored_trans, "--out", res_noqa])
        noqa_data = json.load(open(res_noqa, encoding="utf-8"))
        assert noqa_data["status"] == "partial", f"Expected partial without --qa, got {noqa_data['status']}"

        # 12. References followed by ONLINE METHODS must exit in_refs (never swallow Methods into refs)
        md_meth = os.path.join(td, "refs_then_methods.md")
        open(md_meth, "w", encoding="utf-8").write(
            "# References\n\n"
            "1. Smith, J. et al. Study A. Nature 12, 1-10 (2020).\n\n"
            "# ONLINE METHODS\n\n"
            "Antibodies and reagents were purchased from BioLegend.\n"
        )
        ing_rm = os.path.join(td, "ingest_rm")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_meth, "--out", ing_rm, "--skip-refs"])
        rm_segs = json.load(open(os.path.join(ing_rm, "segments.json"), encoding="utf-8"))["segments"]
        meth_para = [s for s in rm_segs if s["type"] == "paragraph" and "Antibodies and reagents" in s["source_text"]]
        assert len(meth_para) == 1, f"ONLINE METHODS swallowed into references: {rm_segs}"

    print("ALL 12 TRANSLATION REGRESSION & ADVERSARIAL SUITES PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
