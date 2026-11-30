#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py - 22-suite self-contained regression & adversarial verification test for
weekly-skill (文献翻译 v7.0.0).

Verifies:
  1. Markdown ingestion & deterministic segment numbering (S001..Snnn)
  2. 12pt-gutter two-column PDF ingestion without cross-column interleaving
  3. Automatic acronym & domain term extraction + seed glossary merge
  4. Formula & citation placeholder protection (`⟦P001⟧`) and lossless restoration
  5. Adversarial QA: missing segment rejected (rc=1)
  6. Adversarial QA: glossary violation (incl. plural/acronym forms) rejected (rc=1)
  7. Adversarial QA: altered number (5->15 trap) / invented number / missing Fig / citation rejected (rc=1)
  8. Adversarial QA: dropped negation & untranslated English copy rejected (rc=1)
  9. End-to-end valid translation -> qa_verify pass -> bilingual.md/html/json + strict validate
 10. Honest state machine: finalize without --qa stays 'partial'
 11. Strict null contract validation rejects null required field regardless of status
 12. ONLINE METHODS after References exits in_refs cleanly
 13. Scope filter (--sections / --pages) produces 0 MISSING on targeted sub-range
 14. Acronym initial-aligned trimming (NuRD -> nucleosome remodeling deacetylase)
 15. Strong qualifier warning (only -> qualifier_missing) + C57BL/6 no numeric false positive
 16. Declared uncertainty does NOT block status=='success' when QA passes
 17. Dict contract key 'notes' is validated and NOT swallowed by metadata blacklist
 18. Plain TXT without '#' restores section headings via HEADING_RE
 19. Oversized single paragraph auto-splits at sentence boundaries with split_from
 20. Encrypted AES-256 PDF returns rc=2 + quality.json (fatal='encrypted')
 21. Long 2,250-char multi-panel Figure 1 caption stays 'caption' (not downgraded to paragraph)
 22. Self-contained 3-view bilingual.html generated & split_part tag rendered in bilingual.md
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
        bad_d = json.load(open(res_bad, encoding="utf-8"))
        assert bad_d["unknown_required_field"] == ""
        bad_d["unknown_required_field"] = None
        json.dump(bad_d, open(res_bad, "w", encoding="utf-8"))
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

        # 13. Scope filter (--sections): only selected section enters chunks & qa_verify passes with 0 MISSING
        md_scope = os.path.join(td, "scoped.md")
        open(md_scope, "w", encoding="utf-8").write(
            "# 1 Introduction\n\nIt recruits the nucleosome remodeling deacetylase (NuRD) complex.\n\n"
            "# 2 Methods\n\nWe treated C57BL/6 mice only with 5 mg/kg daily.\n\n"
            "# 3 Results\n\nUnselected section content.\n"
        )
        ing_sc = os.path.join(td, "ingest_sc")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_scope, "--out", ing_sc, "--sections", "Methods"])
        sc_data = json.load(open(os.path.join(ing_sc, "segments.json"), encoding="utf-8"))
        in_sc = [s for s in sc_data["segments"] if s.get("in_scope")]
        assert len(in_sc) == 2 and all("Methods" in (s["section"] or "") for s in in_sc), in_sc

        # 14. Term extraction acronym trimming (NuRD -> nucleosome remodeling deacetylase)
        ing_full = os.path.join(td, "ingest_full")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_scope, "--out", ing_full])
        gl_full = os.path.join(td, "gl_full.json")
        run([sys.executable, os.path.join(SCRIPTS, "term_extract.py"), os.path.join(ing_full, "segments.json"), "--out", gl_full])
        gl_terms = json.load(open(gl_full, encoding="utf-8"))["terms"]
        nurd = next((t for t in gl_terms if t.get("acronym") == "NuRD"), None)
        assert nurd and nurd["source"].lower() == "nucleosome remodeling deacetylase", nurd

        # 15. Strong qualifier warning (only -> missing 仅/只) + C57BL/6 no false positive
        tr_sc = os.path.join(td, "tr_sc.json")
        json.dump({"translations": [
            {"seg_id": in_sc[0]["seg_id"], "target_text": "2 方法"},
            {"seg_id": in_sc[1]["seg_id"], "target_text": "我们对 C57BL/6 小鼠每日给予 5 mg/kg 处理。"},
        ]}, open(tr_sc, "w", encoding="utf-8"), ensure_ascii=False)
        qa_sc = json.loads(run([sys.executable, os.path.join(SCRIPTS, "qa_verify.py"),
                                os.path.join(ing_sc, "segments.json"), tr_sc, "--strict"]))
        assert qa_sc["all_passed"] is True, qa_sc
        assert any(w["code"] == "qualifier_missing" for w in qa_sc["warnings"]), qa_sc["warnings"]

        # 16. Uncertainty does NOT block success when QA passes
        qa_sc_p = os.path.join(td, "qa_sc.json")
        json.dump(qa_sc, open(qa_sc_p, "w", encoding="utf-8"), ensure_ascii=False)
        res_unc = os.path.join(td, "out_unc", "result.json")
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_path, "--segments", os.path.join(ing_sc, "segments.json"),
             "--translations", tr_sc, "--qa", qa_sc_p, "--out", res_unc])
        res_unc_data = json.load(open(res_unc, encoding="utf-8"))
        assert res_unc_data["status"] == "success" and "uncertainty" in res_unc_data["status_reason"], res_unc_data
        bi_md = open(os.path.join(td, "out_unc", "bilingual.md"), encoding="utf-8").read()
        assert "[未译 / MISSING]" not in bi_md

        # 17. Dict contract 'notes' key is NOT ignored by validate, while init skeleton has zero nulls
        case_notes = os.path.join(td, "case_notes.json")
        res_notes = os.path.join(td, "out_notes", "result.json")
        json.dump({"case_id": "tr-notes", "output_contract": {"translation": "str", "notes": "str"}}, open(case_notes, "w", encoding="utf-8"))
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "init", "--case", case_notes, "--out", res_notes])
        init_d = json.load(open(res_notes, encoding="utf-8"))
        assert init_d["notes"] == "" and init_d["translation"] == ""
        val_init = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate", "--case", case_notes, "--result", res_notes]))
        assert val_init["valid"] is True, val_init
        init_d["notes"] = None
        json.dump(init_d, open(res_notes, "w", encoding="utf-8"))
        val_notes = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate",
                                    "--case", case_notes, "--result", res_notes], expect_rc=1))
        assert val_notes["valid"] is False and any("'notes'" in e for e in val_notes["errors"]), val_notes

        # 18. Plain TXT without '#' restores sections via HEADING_RE
        txt_p = os.path.join(td, "plain.txt")
        open(txt_p, "w", encoding="utf-8").write("1 Introduction\n\nText A.\n\n2 Methods\n\nText B.\n")
        ing_txt = os.path.join(td, "ing_txt")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), txt_p, "--out", ing_txt])
        txt_segs = json.load(open(os.path.join(ing_txt, "segments.json"), encoding="utf-8"))["segments"]
        assert sum(1 for s in txt_segs if s["type"] == "heading") == 2, txt_segs

        # 19. Oversized single paragraph is auto-split at sentence boundaries with split_from
        md_big = os.path.join(td, "big.md")
        open(md_big, "w", encoding="utf-8").write("# Results\n\n" + ("This is a long sentence for testing automatic splitting. " * 25) + "\n")
        ing_big = os.path.join(td, "ing_big")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_big, "--out", ing_big, "--max-chars", "400"])
        big_data = json.load(open(os.path.join(ing_big, "segments.json"), encoding="utf-8"))
        assert any(s.get("split_from") for s in big_data["segments"]), big_data["segments"]
        assert not any(w["code"] == "chunk_oversized" for w in big_data["quality"]["warnings"]), big_data["quality"]["warnings"]

        # 20. Encrypted PDF returns exit code 2 + quality.json with fatal='encrypted'
        try:
            import pymupdf as fitz  # noqa
            enc_pdf = os.path.join(td, "enc.pdf")
            doc = fitz.open()
            doc.new_page().insert_text((72, 72), "Secret")
            doc.save(enc_pdf, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw123", owner_pw="own123")
            doc.close()
            enc_out = os.path.join(td, "enc_out")
            enc_st = run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), enc_pdf, "--out", enc_out], expect_rc=2)
            assert json.loads(enc_st)["fatal"] == "encrypted"
            assert json.load(open(os.path.join(enc_out, "quality.json"), encoding="utf-8"))["fatal"] == "encrypted"
        except ImportError:
            pass

        # 21. Long 2,250-char multi-panel Figure 1 caption stays 'caption' (not downgraded)
        md_cap = os.path.join(td, "longcap.md")
        long_cap = "Figure 1 CircKcnt2 regulates ILC3 activation (a) Heatmap analysis " + ("of differentially expressed genes in WT mice. " * 50)
        open(md_cap, "w", encoding="utf-8").write("# Results\n\n" + long_cap + "\n")
        ing_cap = os.path.join(td, "ing_cap")
        run([sys.executable, os.path.join(SCRIPTS, "ingest_segment.py"), md_cap, "--out", ing_cap, "--max-chars", "1200"])
        cap_segs = json.load(open(os.path.join(ing_cap, "segments.json"), encoding="utf-8"))["segments"]
        cap_parts = [s for s in cap_segs if s["type"] == "caption"]
        assert len(cap_parts) >= 2 and all(s.get("split_part") for s in cap_parts), cap_segs

        # 22. Self-contained 3-view bilingual.html generated & split_part rendered in bilingual.md
        bi_html_p = os.path.join(td, "out_unc", "bilingual.html")
        assert os.path.exists(bi_html_p), "bilingual.html missing"
        bi_html = open(bi_html_p, encoding="utf-8").read()
        assert "setMode" in bi_html and "双语对照" in bi_html and "仅中文" in bi_html

        # 23. Evidence uses exact full-segment quote (never prefix_160), 4-state verification.checks & list artifacts
        assert all(ev.get("match_mode") == "exact" for ev in res_unc_data["evidence"]), res_unc_data["evidence"]
        assert isinstance(res_unc_data.get("artifacts"), list) and res_unc_data["artifacts"][0]["name"] == "result.json"
        assert len(res_unc_data["verification"]["checks"]) == 6
        assert any(c["name"] == "qualifier_and_uncertainty_audited" and c["status"] == "warn" for c in res_unc_data["verification"]["checks"])

        # 24. Unseen output_contract keys fall back via coerce_by_type (no nulls) and downgrade status to partial
        case_unseen = os.path.join(td, "case_unseen.json")
        json.dump({"case_id": "tr-unseen", "output_contract": {"translation": "str", "zzz_list": "array", "zzz_obj": "object", "zzz_num": "number"}}, open(case_unseen, "w", encoding="utf-8"))
        res_unseen = os.path.join(td, "out_unseen", "result.json")
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_unseen, "--segments", os.path.join(ing_sc, "segments.json"),
             "--translations", tr_sc, "--qa", qa_sc_p, "--out", res_unseen])
        un_d = json.load(open(res_unseen, encoding="utf-8"))
        assert un_d["zzz_list"] == [] and un_d["zzz_obj"] == {} and un_d["zzz_num"] == 0.0
        assert un_d["status"] == "partial" and "zzz_list" in un_d["unanswered_parts"]

        # 25. examples/result.example.json schema sync guard
        ex_p = os.path.join(os.path.dirname(SCRIPTS), "examples", "result.example.json")
        if os.path.exists(ex_p):
            ex_d = json.load(open(ex_p, encoding="utf-8"))
            assert "_example_notice" in ex_d and ex_d["artifacts"][0]["name"] == "result.json"
            assert all(ev.get("match_mode") == "exact" for ev in ex_d["evidence"])
            assert {c["name"] for c in ex_d["verification"]["checks"]} == {c["name"] for c in res_unc_data["verification"]["checks"]}

    print("ALL 25 TRANSLATION REGRESSION & ADVERSARIAL SUITES PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
