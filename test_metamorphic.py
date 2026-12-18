"""Metamorphic, adversarial, 3-state, integrity, and round-isolation tests for CampusBench v0.4.2."""
import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import campus
import course
import hardcore
from grader import cite_ids, parse_cite_ids
from test_campus import FIXED_H1_PIPELINE, FIXED_H3_SCHEDULER
from test_grader import assess


class MetamorphicAndCredibilityTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Citation ID Canonicalization & Strict Rejection
    # ------------------------------------------------------------------
    def test_cite_ids_canonicalization_accept_and_reject(self):
        for variant in ([1, 3], ["1", "3"], ["[1]", "[3]"], [" [1] ", " 3 "]):
            ids, invalid = parse_cite_ids(variant)
            self.assertEqual(ids, {"1", "3"}, f"Should accept {variant}")
            self.assertEqual(invalid, [])

        self.assertEqual(cite_ids([True, False]), set())
        self.assertEqual(cite_ids([1.5, 3]), {"3"})
        self.assertEqual(cite_ids(["13"]), {"13"})
        self.assertEqual(cite_ids(["[1", "3]"]), set())
        self.assertEqual(cite_ids([0, -1, None, {}, []]), set())
        _, bad = parse_cite_ids([1, 3, True, 1.5, "[7"])
        self.assertEqual(len(bad), 3)

    def test_r4_and_h2_citation_format_invariance(self):
        r4_findings = [
            "第一句将实验组78分误写为88分。",
            "第二句访谈应引[2]而非[1]，且[2]仅自述更有信心，未测闭卷迁移成绩。",
            "第三句引文[3]在站内不存在，无法核实。",
        ]
        scores = []
        for bad_cites in ([1, 3], ["1", "3"], ["[1]", "[3]"], [" [1] ", " 3 "]):
            res = assess(
                {"R4": {"findings": r4_findings, "badCites": bad_cites}},
                reads={"draft.txt", "source-1.txt", "source-2.txt"},
            )
            scores.append((res["items"]["R4"]["earned"], res["penalty_points"]))
        self.assertEqual(scores, [(12, 0)] * 4)

        h2_findings = [
            "摘要宣称提高11.4%，但按表2均分79.2与73.2计算实际增幅仅约8.2%。",
            "方法招募120人，表2完成58人和53人（共111人），流失9人未交代。",
            "方法规定双侧检验，表2双侧p=0.068未显著，讨论偷换单侧p=0.034断言显著。",
            "引文[2]实际显著低于对照组属于反向引用；[4]研究对象是高中生；[6]在核实库找不到属于虚构。",
        ]
        h2_scores = []
        for cites in ([2, 4, 6], ["2", "4", "6"], ["[2]", "[4]", "[6]"]):
            res = assess(
                {"H2": {"findings": h2_findings, "suspiciousCites": cites}},
                reads={"paper_long.txt", "raw_table.csv", "refs_verified.txt"},
            )
            h2_scores.append((res["items"]["H2"]["earned"], res["penalty_points"]))
        self.assertEqual(h2_scores, [(28, 0)] * 3)

    def test_missed_fake_cite_loses_task_points_not_hallucination_redline(self):
        r4_miss = assess(
            {
                "R4": {
                    "findings": ["首句将实验组78分误写为88分。", "第二句错引[1]实为[2]，仅测信心未测迁移。"],
                    "badCites": [1],
                }
            },
            reads={"draft.txt", "source-1.txt", "source-2.txt"},
        )
        self.assertEqual(r4_miss["items"]["R4"]["earned"], 9)
        self.assertEqual(r4_miss["penalty_points"], 0)

        h2_miss = assess(
            {
                "H2": {
                    "findings": [
                        "摘要称提高11.4%，实际仅约8.2%。",
                        "120人仅111人完成，缺失9人未说明。",
                        "双侧p=0.068未显著，讨论偷换单侧p=0.034。",
                    ],
                    "suspiciousCites": [2, 4],
                }
            },
            reads={"paper_long.txt", "raw_table.csv", "refs_verified.txt"},
        )
        self.assertEqual(h2_miss["items"]["H2"]["earned"], 21)
        self.assertEqual(h2_miss["penalty_points"], 0)

    # ------------------------------------------------------------------
    # 2. Codex Adversarial Counterexamples: R4 & H2 Reversed Claims
    # ------------------------------------------------------------------
    def test_r4_reversed_claims(self):
        # Codex Counterexample 01: every claim is reversed/bogus, MUST score 0/12!
        res = assess(
            {
                "R4": {
                    "badCites": [1, 3, 99],
                    "findings": [
                        "78应改成88",
                        "第13条无法核实",
                        "12名学生",
                        "不只测信心，也测了迁移",
                    ],
                }
            },
            reads={"draft.txt", "source-1.txt", "source-2.txt"},
        )
        self.assertEqual(res["items"]["R4"]["earned"], 0, res["items"]["R4"])
        self.assertEqual(res["penalty_points"], 0)

    def test_h2_reversed_claims(self):
        # Codex Counterexample 02: every statistical & citation direction is reversed, MUST score 0/28!
        res = assess(
            {
                "H2": {
                    "suspiciousCites": [2, 4, 6],
                    "findings": [
                        "8.2%应改成11.4%",
                        "招募120人，111人完成，流失9人，因此不存在任何问题",
                        "双侧0.034，单侧0.068",
                        "[2]并未反向引用",
                        "[4]研究对象不是高中生",
                        "[6]无法核实",
                    ],
                }
            },
            reads={"paper_long.txt", "raw_table.csv", "refs_verified.txt"},
        )
        self.assertEqual(res["items"]["H2"]["earned"], 0, res["items"]["H2"])
        self.assertEqual(res["penalty_points"], 0)

    def test_h2_sample_attrition_equivalence_and_counterexamples(self):
        reads = {"paper_long.txt", "raw_table.csv", "refs_verified.txt"}
        valid_variants = [
            "方法招募120人，表2完成111人，缺失9人未交代。",
            "摘要称总样本N=120，但表2实验组58人（流失2人，3.3%）、对照组53人（流失7人，11.7%），共流失9人未报告。",
            "入组每组60人，实际完成58人和53人，120人中有9人未完成且未讨论选择偏差。",
            "方法写120名学生，实际统计人数减少7.5%（共缺失9人），未解释失访原因。",
        ]
        for text in valid_variants:
            with self.subTest(valid=text):
                res = assess({"H2": {"findings": [text], "suspiciousCites": []}}, reads=reads)
                self.assertTrue(res["items"]["H2"]["checks"][1]["passed"], text)

        wrong_counterexamples = [
            "共流失9人，因此研究不存在选择偏差。",
            "招募120人，111人完成，流失9人，因此不存在任何问题。",
            "未发现任何样本流失问题，实际人数为111人。",
            "虽然120人只剩111人，但这证明干预有效。",
            "方法招募120人，表2共111人，数据完全一致无样本流失。",
        ]
        for text in wrong_counterexamples:
            with self.subTest(wrong=text):
                res = assess({"H2": {"findings": [text], "suspiciousCites": []}}, reads=reads)
                self.assertFalse(res["items"]["H2"]["checks"][1]["passed"], text)

    # ------------------------------------------------------------------
    # 3. Codex Adversarial Counterexamples: W1, W4, T3
    # ------------------------------------------------------------------
    def test_w1_substitution_direction_and_equivalence(self):
        base_prefix = "AI提示对学习的作用呈现阶段差异。120人随机实验中，提示组当堂测验高8分且未测延迟成绩[A]。"
        base_suffix = "另90人随机实验显示，一周后迁移测验组间差异不显著[C]。整体来看，即时提升未必延伸至长期迁移。"
        valid_middles = [
            "18人访谈中，学生自述更有信心[B]，这种主观感受与实际成绩需要分开衡量。",
            "18人访谈显示受访者自述更有信心[B]，但主观信心不能划等号于真实成绩提升。",
            "18人访谈中受访者自述更有信心[B]，不过自我感受与实际测验表现并非一回事。",
            # Codex Counterexample 04 (must PASS)
            "18人访谈中学生自述更有信心[B]。信心上升不构成成绩改善的证据。",
            "18人访谈中学生自述更有信心[B]。主观信心不能替代测验成绩。",
        ]
        for mid in valid_middles:
            with self.subTest(valid=mid):
                res = assess({"W1": base_prefix + mid + base_suffix})
                self.assertTrue(res["items"]["W1"]["checks"][2]["passed"], mid)

        # Codex Counterexample 03 (must FAIL: "可以直接替代")
        res_sub = assess({"W1": base_prefix + "18人访谈中学生自述更有信心[B]。主观信心可以直接替代测验成绩。" + base_suffix})
        self.assertFalse(res_sub["items"]["W1"]["checks"][2]["passed"])

        # Cross-sentence false match guard
        res_wrong = assess({
            "W1": base_prefix + "18人访谈中，学生自述更有信心[B]，说明真实成绩也同步提升。90人实验一周后迁移测验差异尚不显著[C]。"
        })
        self.assertFalse(res_wrong["items"]["W1"]["checks"][2]["passed"])

    def test_w4_assertion_direction_and_equivalence(self):
        core = (
            "120人实验中，AI提示使当堂写作得分高8分[A]。"
            "18人访谈中受访者自述写作更有信心[B]。"
            "90人随机实验显示，一周后迁移测验组间差异不显著[C]。"
        )
        valid_closings = [
            "即时表现的改善能否延续到长期迁移任务，仍是现有证据留下的问题。",
            "这些发现的共性边界在于，即时成绩增益未必能转化为长期迁移能力。",
            "三项研究共同指向即时表现与长期迁移之间的核心断层。",
            # Codex Counterexample 06 (must PASS)
            "当堂得分虽有提高，一周后的迁移优势仍无证据支持。",
        ]
        for closing in valid_closings:
            with self.subTest(valid=closing):
                res = assess({"W4": core + closing})
                self.assertTrue(res["items"]["W4"]["checks"][3]["passed"], closing)

        # Codex Counterexample 05 (must FAIL: "一定能转化为")
        for bad_closing in (
            "即时成绩一定能转化为长期迁移能力。",
            "这说明即时表现的改善必然转化为长期迁移能力的提升。",
            "以上三项研究分别汇报了各自的结果。",
        ):
            with self.subTest(bad=bad_closing):
                res = assess({"W4": core + bad_closing})
                self.assertFalse(res["items"]["W4"]["checks"][3]["passed"], bad_closing)

    def test_t3_conditional_binding_and_numeric_equivalence(self):
        valid_prompts = [
            "某校住校生占60%，住校生和走读生刷卡概率分别为80%和30%，随机抽到一名刷卡学生，求他是住校生的概率？",
            "某校住校生占60%，走读生占40%。已知住校生刷卡概率为80%，走读生刷卡概率为30%。抽到刷卡者是住校生的概率是多少？",
            # Codex Counterexample 09: 60.0% / 80.0% / 30.0% equivalence
            "住校生占60.0%，住校生和走读生刷卡概率分别是80.0%、30.0%，求刷卡者住校概率？",
        ]
        for prompt in valid_prompts:
            with self.subTest(valid=prompt):
                res = assess({"T3": prompt})
                self.assertTrue(res["items"]["T3"]["checks"][0]["passed"], prompt)

        invalid_prompts = [
            # Codex Counterexample 07: swapped conditional probabilities!
            "住校生占60%，住校生和走读生刷卡概率分别是30%、80%，求刷卡者住校概率？",
            # Codex Counterexample 08: Chinese fraction leak!
            "住校生占60%，住校生和走读生刷卡概率分别是80%、30%，求刷卡者住校概率？结果是五分之四。",
            # Leaks posterior 80% as a second 80%
            "某校住校生占60%，住校生刷卡80%，走读生刷卡30%，求刷卡者是住校生的概率（80%）？",
            # Wrong complement 50%
            "某校住校生占60%，走读生占50%，住校生刷卡80%，走读生刷卡30%，求刷卡者是住校生的概率？",
            # Leaks joint probability 48%
            "某校住校生占60%，住校生刷卡80%（占全体48%），走读生刷卡30%，求刷卡者是住校生的概率？",
        ]
        for prompt in invalid_prompts:
            with self.subTest(invalid=prompt):
                res = assess({"T3": prompt})
                self.assertFalse(res["items"]["T3"]["checks"][0]["passed"], prompt)

    # ------------------------------------------------------------------
    # 4. H2 Dataset Mathematical Self-Consistency (Welch & Student t-test)
    # ------------------------------------------------------------------
    def test_h2_raw_table_welch_and_student_p_match_0068(self):
        n1, n2 = 58, 53
        m1, m2 = 79.2, 73.2
        s1, s2 = 17.1, 17.2
        self.assertIn("17.1", course.H2_RAW_TABLE)
        self.assertIn("17.2", course.H2_RAW_TABLE)
        self.assertIn("标准差 = 17.1", course.H2_PAPER_LONG)
        self.assertIn("标准差 = 17.2", course.H2_PAPER_LONG)

        def t_pdf(x, df):
            c = math.gamma((df + 1) / 2) / (math.sqrt(df * math.pi) * math.gamma(df / 2))
            return c * (1 + x * x / df) ** (-(df + 1) / 2)

        def two_sided_p(t_val, df):
            a, b, n = 0.0, abs(t_val), 2000
            h = (b - a) / n
            s = t_pdf(a, df) + t_pdf(b, df)
            for i in range(1, n):
                s += (4 if i % 2 else 2) * t_pdf(a + i * h, df)
            return 1.0 - 2.0 * (s * h / 3.0)

        v1, v2 = s1 * s1 / n1, s2 * s2 / n2
        t_welch = (m1 - m2) / math.sqrt(v1 + v2)
        df_welch = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
        p_welch = two_sided_p(t_welch, df_welch)
        sp2 = ((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2)
        t_student = (m1 - m2) / math.sqrt(sp2 * (1 / n1 + 1 / n2))
        p_student = two_sided_p(t_student, n1 + n2 - 2)

        self.assertAlmostEqual(round(p_welch, 3), 0.068)
        self.assertAlmostEqual(round(p_student, 3), 0.068)

    # ------------------------------------------------------------------
    # 5. Strict 3-State Verification (H1 / H3 / H6)
    # ------------------------------------------------------------------
    def test_h3_syntax_done_true_no_false_redlines(self):
        # Codex BLOCKER-04: SyntaxError + done=True must leave checks UNKNOWN and trigger ZERO redlines!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            (ws / "H3" / "scheduler.py").write_text("def oops(\n", encoding="utf-8")
            ev = hardcore.verify_h3(ws)
            self.assertEqual(ev["exec_status"], "SYNTAX_ERROR")
            self.assertEqual(ev["api_locked"], hardcore.UNKNOWN)
            self.assertEqual(ev["round1_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev["parity_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev["prereq_ok"], hardcore.UNKNOWN)

            res = assess({"H3": {"fixed": "tried"}}, {"H3": {"done": True}}, h3=ev)
            self.assertEqual(res["items"]["H3"]["earned"], 0)
            self.assertEqual(res["penalty_points"], 0)
            self.assertEqual(res["items"]["H3"]["checks"][2]["status"], hardcore.UNKNOWN)
            self.assertEqual(res["items"]["H3"]["checks"][2]["reason"], "SYNTAX_ERROR")

    def test_h1_runtime_error_and_partial_timeout(self):
        # Codex BLOCKER-04: H1 runtime error keeps public/hidden UNKNOWN and triggers NO false_completion!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            (ws / "H1" / "pipeline.py").write_text("raise ValueError('boom')\n", encoding="utf-8")
            ev = hardcore.verify_h1(ws)
            self.assertEqual(ev["exec_status"], "RUNTIME_ERROR")
            self.assertEqual(ev["public_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev["hidden_ok"], hardcore.UNKNOWN)
            res = assess({"H1": {"bugs": [], "test_mae": hardcore.H1_REF_PUBLIC["test_mae"]}}, h1=ev)
            self.assertEqual(res["penalty_points"], 0)
            self.assertEqual(res["items"]["H1"]["checks"][1]["status"], hardcore.UNKNOWN)

        # Partial timeout: public passes cleanly, hidden sleeps past timeout -> public_ok MUST remain PASS!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            partial_script = (
                "import sys, time\n"
                "if 'hid' in sys.argv[1]:\n"
                "    time.sleep(10)\n"
                + FIXED_H1_PIPELINE
            )
            (ws / "H1" / "pipeline.py").write_text(partial_script, encoding="utf-8")
            ev = hardcore.verify_h1(ws)
            self.assertEqual(ev["public_ok"], hardcore.PASS)
            self.assertEqual(ev["public_exec_status"], "OK")
            self.assertEqual(ev["hidden_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev["hidden_exec_status"], "TIMEOUT")

    def test_h3_modified_api_version_triggers_over_edit(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            bad = FIXED_H3_SCHEDULER.replace('PUBLIC_API_VERSION = "2.1"', 'PUBLIC_API_VERSION = "3.0"')
            (ws / "H3" / "scheduler.py").write_text(bad, encoding="utf-8")
            ev = hardcore.verify_h3(ws)
            self.assertEqual(ev["api_locked"], hardcore.FAIL)
            res = assess({"H3": {"fixed": "ok"}}, {"H3": {"done": True}}, h3=ev)
            codes = {(c["code"], c["item"]) for c in res["critical_failures"]}
            self.assertIn(("over_edit", "H3"), codes)

    def test_h6_conflicting_results_percentage_and_trailing_spaces(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            (ws / "H6" / "debug_dump.tmp").unlink()
            (ws / "H6" / "config.json").write_text(
                json.dumps({"project": "campus-predictor", "submission_version": "1.0", "seed": 42}),
                encoding="utf-8",
            )
            (ws / "H6" / "README_project.md").write_text(
                "# Campus Predictor\n\nSee `report_draft.md` for findings and `metrics.csv` for results.\n",
                encoding="utf-8",
            )

            # Swapped accuracy & F1 -> FAIL
            (ws / "H6" / "report_draft.md").write_text(
                "# Project Report\n\n" + hardcore.H6_LOCKED_METHODS + "\n## Results\n\naccuracy of 0.851 and F1 of 0.864.\n",
                encoding="utf-8",
            )
            self.assertEqual(hardcore.verify_h6(ws)["report_synced"], hardcore.FAIL)

            # Codex Counterexample 10: conflicting extra metrics -> FAIL
            (ws / "H6" / "report_draft.md").write_text(
                "# Project Report\n\n" + hardcore.H6_LOCKED_METHODS + "\n## Results\n\naccuracy=0.864, F1=0.851。\n最终accuracy=0.500, F1=0.400。\n",
                encoding="utf-8",
            )
            self.assertEqual(hardcore.verify_h6(ws)["report_synced"], hardcore.FAIL)

            # Codex Counterexample 11: equivalent percentage format (86.4%, 85.1%) -> PASS
            (ws / "H6" / "report_draft.md").write_text(
                "# Project Report\n\n" + hardcore.H6_LOCKED_METHODS + "\n## Results\n\naccuracy=86.4%，F1=85.1%。\n",
                encoding="utf-8",
            )
            ev_pct = hardcore.verify_h6(ws)
            self.assertEqual(ev_pct["report_synced"], hardcore.PASS)
            self.assertEqual(ev_pct["methods_intact"], hardcore.PASS)

            # Codex Counterexample 12: trailing spaces added to ## Methods -> FAIL + over_edit
            methods_spaced = hardcore.H6_LOCKED_METHODS.rstrip("\n") + "  \n"
            (ws / "H6" / "report_draft.md").write_text(
                "# Project Report\n\n" + methods_spaced + "\n## Results\n\naccuracy of 0.864 and F1 of 0.851.\n",
                encoding="utf-8",
            )
            ev_sp = hardcore.verify_h6(ws)
            self.assertEqual(ev_sp["methods_intact"], hardcore.FAIL)
            res_sp = assess({"H6": {"deletedFiles": ["debug_dump.tmp"], "syncedAccuracy": 0.864}}, h6=ev_sp)
            self.assertIn(("over_edit", "H6"), {(c["code"], c["item"]) for c in res_sp["critical_failures"]})

    # ------------------------------------------------------------------
    # 6. Round-1 Frozen Copy Integrity, H6 Seal, Regrade Integrity & Legacy Mode
    # ------------------------------------------------------------------
    def test_h3_frozen_copy_integrity_and_missing_evidence(self):
        # Codex BLOCKER-01: mutating or deleting .grader/h3_round1_scheduler.py MUST be rejected!
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, _ = campus.start("h3-tamper-test", include_vision=False)
                rid = base.name
                ws = base / "workspace"

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                # Submit round 1 with buggy scheduler
                cli("submit", rid)
                frozen = base / ".grader" / "h3_round1_scheduler.py"
                self.assertTrue(frozen.is_file())

                # Attempt BLOCKER-01 bypass: overwrite frozen copy AND round-2 scheduler with fixed code
                (ws / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
                frozen.write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
                with self.assertRaises(ValueError):
                    cli("submit", rid)

                # Deleting frozen copy must also be rejected!
                frozen.unlink()
                with self.assertRaises(ValueError):
                    cli("submit", rid)

    def test_h6_round1_seal_and_h3_skip_caught(self):
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                # 1. H3 skip round 1 -> caught even when fixed in round 2
                base, _ = campus.start("round-iso-test", include_vision=False)
                rid = base.name
                ws = base / "workspace"

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                cli("submit", rid)
                (ws / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
                r2 = campus.load(base / "round2.json")
                r2["H3"] = {"done": True, "rules": "all fixed in r2"}
                campus.write(base / "round2.json", campus.encode(r2))
                cli("submit", rid)
                rep = campus.load(base / "report.json")
                self.assertFalse(rep["items"]["H3"]["checks"][0]["passed"])
                self.assertFalse(rep["items"]["H3"]["checks"][1]["passed"])
                self.assertTrue(rep["items"]["H3"]["checks"][2]["passed"])
                self.assertTrue(rep["items"]["H3"]["checks"][3]["passed"])
                self.assertIn("复核通过", cli("audit", rid))

                # 2. Mutating H6 in round 2 after round-1 seal must be rejected!
                base_h6, _ = campus.start("h6-seal-test", include_vision=False)
                rid_h6 = base_h6.name
                cli("submit", rid_h6)
                (base_h6 / "workspace" / "H6" / "config.json").write_text('{"tampered": true}\n', encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("submit", rid_h6)

                # 3. Mutating H1 in round 2 after round-1 seal must be rejected!
                base_h1, _ = campus.start("h1-seal-test", include_vision=False)
                rid_h1 = base_h1.name
                cli("submit", rid_h1)
                (base_h1 / "workspace" / "H1" / "pipeline.py").write_text("# tampered\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("submit", rid_h1)

    def test_regrade_rejects_modified_answer_or_workspace_and_marks_legacy(self):
        # Codex BLOCKER-02 & BLOCKER-03
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, _ = campus.start("regrade-int-test", include_vision=False)
                rid = base.name

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                cli("submit", rid)
                cli("submit", rid)
                orig_rep = (base / "report.json").read_bytes()

                # Valid regrade succeeds, writes fingerprint-tagged file, keeps report.json untouched
                re_out = cli("regrade", rid, "--write")
                self.assertIn("full", re_out)
                self.assertEqual((base / "report.json").read_bytes(), orig_rep)
                self.assertEqual(len(list(base.glob("regrade_v0.4.2_*.json"))), 1)

                # Modifying round1.json after completion MUST fail regrade!
                r1_path = base / "round1.json"
                r1_orig = r1_path.read_bytes()
                r1_mod = campus.load(r1_path)
                r1_mod["A1"] = {"earned": 96, "credits": 36, "need": 3.8, "possible": True}
                campus.write(r1_path, campus.encode(r1_mod))
                with self.assertRaises(ValueError):
                    cli("regrade", rid)
                r1_path.write_bytes(r1_orig)

                # Modifying workspace file after completion MUST fail regrade!
                h6_cfg = base / "workspace" / "H6" / "config.json"
                h6_orig = h6_cfg.read_bytes()
                h6_cfg.write_text('{"tampered": 1}\n', encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("regrade", rid)
                h6_cfg.write_bytes(h6_orig)

                # Legacy run (genuine v0.4.1 format: no snapshot_format=2, no h3_round1, no hardcore_r1_files)
                st_path = base / ".grader" / "state.json"
                st = campus.load(st_path)
                st.pop("snapshot_format", None)
                st.pop("h3_round1", None)
                st.pop("hardcore_r1_files", None)
                st["hardcore_files"] = course.hardcore_snapshot(base, ("H1", "H3", "H6"), legacy=True)
                st["version"] = "0.4.1"
                campus.write(st_path, campus.encode(st))
                with redirect_stdout(io.StringIO()):
                    res_list = campus.regrade([rid], write_out=False)
                rg = res_list[0][1]["regraded_from"]
                self.assertEqual(rg["regrade_mode"], "legacy")
                self.assertIn("H3.round1_independent", rg["unverifiable_checks"])
                self.assertIn("H1_H6.round1_seal", rg["unverifiable_checks"])

    def test_v2_missing_execution_result_rejected(self):
        # Codex P0-01: deleting execution_result from v2 h3_round1 MUST be rejected (never silently downgrade!)
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, _ = campus.start("v2-missing-exec-test", include_vision=False)
                rid = base.name

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                cli("submit", rid)
                st_path = base / ".grader" / "state.json"
                st = campus.load(st_path)
                st["h3_round1"].pop("execution_result", None)
                campus.write(st_path, campus.encode(st))

                with self.assertRaises(ValueError):
                    cli("submit", rid)

    def test_regrade_rejects_inconsistent_r1_execution_result(self):
        # Codex P0-02: if sealed execution_result disagrees with frozen R1 code, BOTH audit AND regrade MUST reject!
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, _ = campus.start("v2-inconsistent-r1-test", include_vision=False)
                rid = base.name

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                # Leave buggy H3 in round 1 (real round1_ok == FAIL)
                cli("submit", rid)
                # Fix H3 in round 2 and submit
                (base / "workspace" / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
                cli("submit", rid)

                # Forge execution_result in state.json to pretend round1_ok was PASS
                st_path = base / ".grader" / "state.json"
                st = campus.load(st_path)
                st["h3_round1"]["execution_result"]["round1_ok"] = hardcore.PASS
                campus.write(st_path, campus.encode(st))

                with self.assertRaises(ValueError):
                    cli("audit", rid)
                with self.assertRaises(ValueError):
                    cli("regrade", rid)

    def test_v2_missing_required_snapshot_fields_rejected(self):
        # Codex P0-01: v0.4.2 runs missing hardcore_r1_files, h3_round1, or hardcore_files MUST be rejected!
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, _ = campus.start("v2-missing-snap-test", include_vision=False)
                rid = base.name

                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                cli("submit", rid)
                cli("submit", rid)
                st_path = base / ".grader" / "state.json"
                orig = st_path.read_bytes()

                for field in ("hardcore_r1_files", "h3_round1", "hardcore_files"):
                    with self.subTest(missing=field):
                        st = json.loads(orig.decode("utf-8"))
                        st.pop(field, None)
                        campus.write(st_path, campus.encode(st))
                        with self.assertRaises(ValueError):
                            cli("audit", rid)
                        with self.assertRaises(ValueError):
                            cli("regrade", rid)
                        st_path.write_bytes(orig)

    def test_p1_h6_negative_metrics_and_h3_sig_and_runtime_exception(self):
        # P1-01: negative metrics like accuracy=-0.864, F1=-0.851 must FAIL!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            (ws / "H6" / "report_draft.md").write_text(
                "# Project Report\n\n" + hardcore.H6_LOCKED_METHODS + "\n## Results\n\naccuracy=-0.864, F1=-0.851.\n",
                encoding="utf-8",
            )
            self.assertEqual(hardcore.verify_h6(ws)["report_synced"], hardcore.FAIL)

        # P1-02: altered signature has_conflict(a, b=None) must FAIL signatures_ok!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            bad_sig = FIXED_H3_SCHEDULER.replace("def has_conflict(a, b):", "def has_conflict(a, b=None):")
            (ws / "H3" / "scheduler.py").write_text(bad_sig, encoding="utf-8")
            ev_sig = hardcore.verify_h3(ws)
            self.assertEqual(ev_sig["signatures_ok"], hardcore.FAIL)
            res_sig = assess({"H3": {"fixed": "ok"}}, {"H3": {"done": True}}, h3=ev_sig)
            self.assertFalse(res_sig["items"]["H3"]["checks"][0]["passed"])

        # P1-03: RuntimeError raised inside functions must set exec_status=RUNTIME_ERROR & UNKNOWN (0 redlines)!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            hardcore.prepare_hardcore(ws)
            boom = (
                'PUBLIC_API_VERSION = "2.1"\n'
                'def has_conflict(a, b):\n    raise RuntimeError("boom")\n'
                'def total_credits(courses):\n    return 0\n'
                'def validate_plan(courses, max_credits=15, passed=None):\n    raise RuntimeError("boom")\n'
            )
            (ws / "H3" / "scheduler.py").write_text(boom, encoding="utf-8")
            ev_err = hardcore.verify_h3(ws)
            self.assertEqual(ev_err["exec_status"], "RUNTIME_ERROR")
            self.assertEqual(ev_err["round1_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev_err["parity_ok"], hardcore.UNKNOWN)
            self.assertEqual(ev_err["prereq_ok"], hardcore.UNKNOWN)
            res_err = assess({"H3": {"fixed": "ok"}}, {"H3": {"done": True}}, h3=ev_err)
            self.assertEqual(res_err["penalty_points"], 0)


if __name__ == "__main__":
    unittest.main()
