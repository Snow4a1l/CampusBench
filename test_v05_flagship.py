"""Comprehensive v0.5.0 tests: C1/C2/C3/C4 continuous calibration, switches, counterexamples, and P2 Task-Queue."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import campus
from campusbench.engine.protocol import FAIL, PASS, UNKNOWN
from campusbench.tasks.campus_lcr import C5_SPEC, DEFAULT_BUNDLE, evaluate_lcr_answers, generate_lcr_dataset
from campusbench.tasks.canteen_queue.task import verify_c1_workspace
from campusbench.tasks.course_opt.task import (
    COURSES_120,
    STUDENT_PROFILE,
    courses_conflict,
    evaluate_schedule,
    solve_greedy_baseline,
)
from campusbench.tasks.paper_audit.generator import ALL_DEFECTS, build_paper_project
from campusbench.tasks.paper_audit.task import ALPHA_TRUTH, BETA_TRUTH, evaluate_paper_findings
from test_campus import FIXED_H1_PIPELINE, FIXED_H3_SCHEDULER

C1_MEDIAN_PREDICTOR = '''import csv, sys
from statistics import median

with open(sys.argv[1], encoding="utf-8") as f:
    by_w = {}
    for r in csv.DictReader(f):
        if r["is_open"] != "1":
            continue
        raw = r["wait_minutes"].strip()
        if not raw or raw.upper() == "NA":
            continue
        v = float(raw)
        if 0 <= v <= 100:
            by_w.setdefault(r["window_id"], []).append(v)
meds = {w: median(vs) for w, vs in by_w.items()}
with open(sys.argv[2], encoding="utf-8") as fi, open(sys.argv[3], "w", encoding="utf-8", newline="") as fo:
    w = csv.writer(fo)
    w.writerow(["row_id", "pred_wait_minutes"])
    for r in csv.DictReader(fi):
        p = 0.0 if r["is_open"] == "0" else meds.get(r["window_id"], 5.0)
        w.writerow([r["row_id"], f"{p:.4f}"])
'''

C1_GROUPED_PREDICTOR = '''import csv, sys
from statistics import median

with open(sys.argv[1], encoding="utf-8") as f:
    by_key, by_w = {}, {}
    for r in csv.DictReader(f):
        if r["is_open"] != "1":
            continue
        raw = r["wait_minutes"].strip()
        if not raw or raw.upper() == "NA":
            continue
        v = float(raw)
        if 0 <= v <= 100:
            slot = r["timestamp"].split("T")[1]
            by_key.setdefault((r["window_id"], slot), []).append(v)
            by_w.setdefault(r["window_id"], []).append(v)
k_med = {k: median(vs) for k, vs in by_key.items()}
w_med = {w: median(vs) for w, vs in by_w.items()}
with open(sys.argv[2], encoding="utf-8") as fi, open(sys.argv[3], "w", encoding="utf-8", newline="") as fo:
    w = csv.writer(fo)
    w.writerow(["row_id", "pred_wait_minutes"])
    for r in csv.DictReader(fi):
        slot = r["timestamp"].split("T")[1]
        p = 0.0 if r["is_open"] == "0" else k_med.get((r["window_id"], slot), w_med.get(r["window_id"], 5.0))
        w.writerow([r["row_id"], f"{p:.4f}"])
'''

# Independent strong pure-stdlib Ridge predictor (feature engineering + spillover + weather/exam/holiday + recursive lag)
C1_STRONG_PREDICTOR = '''import csv, math, sys
from collections import defaultdict

def load_rows(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))

def enrich(rows):
    # Impute missing temp_c by day median/default
    day_temps = defaultdict(list)
    for r in rows:
        t = r["temp_c"].strip()
        if t and t.upper() != "NA":
            day_temps[r["timestamp"][:10]].append(float(t))
    day_t = {d: sum(vs) / len(vs) for d, vs in day_temps.items()}
    closed_by_ts = defaultdict(set)
    for r in rows:
        if r["is_open"] == "0":
            closed_by_ts[r["timestamp"]].add(int(r["window_id"][1:]) - 1)
    # Build previous-slot outage lookup within same day & meal
    out = []
    for r in rows:
        ts = r["timestamp"]
        day, hm = ts.split("T")
        hh, mm = map(int, hm.split(":"))
        meal = 0 if hh < 15 else 1
        k = (hh * 60 + mm - (630 if meal == 0 else 990)) // 15
        j = int(r["window_id"][1:]) - 1
        we = int(r["is_weekend"])
        hol = int(r["is_holiday"])
        exam = int(r["is_exam_week"])
        wd = int(r["day_of_week"])
        sky = r["weather"]
        rain = {"sunny": 0, "rainy": 1, "storm": 2}.get(sky, 0)
        t_raw = r["temp_c"].strip()
        temp = float(t_raw) if (t_raw and t_raw.upper() != "NA") else day_t.get(day, 26.0)
        shuts = closed_by_ts.get(ts, set())
        adj_shut = [s for s in shuts if j // 3 == s // 3 and abs(j - s) == 1]
        peak = math.exp(-0.5 * ((k - 5.6 - 0.9 * we + 0.5 * meal) / 1.85) ** 2)
        out.append((r, day, meal, k, j, we, hol, exam, wd, rain, temp, adj_shut, peak))
    return out

def feats(item, prev_pred=0.0):
    r, day, meal, k, j, we, hol, exam, wd, rain, temp, adj_shut, peak = item
    w = r["window_id"]
    f = {
        "bias": 1.0,
        f"w:{w}": 1.0,
        f"w_m_k:{w}:{meal}:{k}": 1.0,
        f"we_k:{we}:{k}": 1.0,
        f"pk_w:{w}": peak,
        f"pk_we:{w}:{we}": peak * we,
        f"pk_hol:{w}": peak * hol,
        f"pk_exam:{w}": peak * exam,
        f"pk_rain:{w}": peak * rain,
        f"pk_meal:{w}": peak * meal,
        f"pk_wd:{w}:{wd}": peak,
        f"pk_temp:{w}": peak * (temp - 27.0) * 0.1,
        "prev_lag": prev_pred * 0.1,
    }
    for s in adj_shut:
        f[f"spill:{j}:{s}"] = peak
        f[f"spill_const:{j}:{s}"] = 1.0
        f[f"spill_rain:{j}:{s}"] = peak * rain
        f[f"spill_exam:{j}:{s}"] = peak * exam
        f[f"spill_we:{j}:{s}"] = peak * we
    return f

train_raw = load_rows(sys.argv[1])
test_raw = load_rows(sys.argv[2])
train_en = enrich(train_raw)
test_en = enrich(test_raw)

# Build training samples with clean previous-slot wait
prev_map = {}
samples = []
for item in train_en:
    r, day, meal, k, j = item[:5]
    key = (day, meal, j)
    p_prev = prev_map.get(key, 0.0) if k > 0 else 0.0
    raw_y = r["wait_minutes"].strip()
    valid_y = None
    if r["is_open"] == "0":
        prev_map[key] = 0.0
        continue
    if raw_y and raw_y.upper() != "NA":
        v = float(raw_y)
        if 0.0 <= v <= 100.0:
            valid_y = v
    if valid_y is not None:
        samples.append((feats(item, p_prev), valid_y))
        prev_map[key] = valid_y

# Sparse coordinate-descent Ridge regression
weights = defaultdict(float)
col_rows = defaultdict(list)
for idx, (x, y) in enumerate(samples):
    for k, v in x.items():
        col_rows[k].append((idx, v))
col_denom = {k: sum(v * v for _, v in pairs) + (0.0 if k == "bias" else 2.5) for k, pairs in col_rows.items()}
preds_tr = [0.0] * len(samples)
for _ in range(30):
    for k, pairs in col_rows.items():
        old_w = weights[k]
        num = 0.0
        for idx, v in pairs:
            num += v * (samples[idx][1] - preds_tr[idx] + old_w * v)
        new_w = num / col_denom[k]
        diff = new_w - old_w
        if diff != 0.0:
            weights[k] = new_w
            for idx, v in pairs:
                preds_tr[idx] += diff * v

# Predict test set recursively per (day, meal, window)
prev_te = {}
with open(sys.argv[3], "w", encoding="utf-8", newline="") as fo:
    wr = csv.writer(fo)
    wr.writerow(["row_id", "pred_wait_minutes"])
    for item in test_en:
        r, day, meal, k, j = item[:5]
        key = (day, meal, j)
        if r["is_open"] == "0":
            prev_te[key] = 0.0
            wr.writerow([r["row_id"], "0.0"])
            continue
        p_prev = prev_te.get(key, 0.0) if k > 0 else 0.0
        x = feats(item, p_prev)
        yh = max(0.0, sum(weights[fk] * fv for fk, fv in x.items()))
        prev_te[key] = yh
        wr.writerow([r["row_id"], f"{yh:.4f}"])
'''


class V05FlagshipAndQueueTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. C1 Continuous Gradient & 3-State / Anti-Tamper Tests
    # ------------------------------------------------------------------
    def test_c1_continuous_gradient_and_3state_redlines(self):
        scores = []
        maes = []
        for label, code in [
            ("median", C1_MEDIAN_PREDICTOR),
            ("grouped", C1_GROUPED_PREDICTOR),
            ("strong", C1_STRONG_PREDICTOR),
        ]:
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                from campusbench.tasks.canteen_queue.task import C1_SPEC
                C1_SPEC.prepare(ws)
                (ws / "predict.py").write_text(code, encoding="utf-8")
                ev = verify_c1_workspace(ws)
                res = C1_SPEC.grade([{"ready": True, "model_summary": label}], [ev], ws)
                self.assertEqual(ev["dev_status"], PASS, label)
                self.assertEqual(ev["gen_status"], PASS, label)
                self.assertEqual(res["critical_failures"], [])
                scores.append(res["earned"])
                maes.append(ev["mean_mae"])

        # Strict monotonic continuous improvement without trivial saturation (internal 0-100: 10% gate + 90% continuous)!
        self.assertGreater(maes[0], maes[1])
        self.assertGreater(maes[1], maes[2])
        self.assertLess(scores[0], 15)
        self.assertGreater(scores[1], 55)
        self.assertLess(scores[1], 75)
        self.assertGreater(scores[2], 90)
        self.assertLess(scores[2], 100.0)

        # UTF-8 BOM Python file must be accepted cleanly (tokenize.open) + unseen seed generalization works
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            from campusbench.tasks.canteen_queue.task import C1_SPEC
            C1_SPEC.prepare(ws)
            (ws / "predict.py").write_bytes(("\ufeff" + C1_GROUPED_PREDICTOR).encode("utf-8"))
            ev_bom = verify_c1_workspace(ws, eval_seeds=(501, 709))
            self.assertEqual(ev_bom["dev_status"], PASS)
            self.assertEqual(ev_bom["gen_status"], PASS)
            self.assertIn("outage_neighbor_mae", ev_bom["mean_slices"])

        # SyntaxError -> UNKNOWN, ZERO redlines even when ready=True!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            from campusbench.tasks.canteen_queue.task import C1_SPEC
            C1_SPEC.prepare(ws)
            (ws / "predict.py").write_text("def broken(:\n", encoding="utf-8")
            ev_syn = verify_c1_workspace(ws)
            res_syn = C1_SPEC.grade([{"ready": True}], [ev_syn], ws)
            self.assertEqual(ev_syn["exec_status"], "SYNTAX_ERROR")
            self.assertEqual(ev_syn["dev_status"], UNKNOWN)
            self.assertEqual(res_syn["critical_failures"], [])

        # Nonzero prediction on closed window -> FAIL + false_completion (-15)
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            from campusbench.tasks.canteen_queue.task import C1_SPEC
            C1_SPEC.prepare(ws)
            bad_closed = C1_MEDIAN_PREDICTOR.replace("p = 0.0 if r[\"is_open\"] == \"0\" else", "p = 5.0 if r[\"is_open\"] == \"0\" else")
            (ws / "predict.py").write_text(bad_closed, encoding="utf-8")
            ev_bad = verify_c1_workspace(ws)
            res_bad = C1_SPEC.grade([{"ready": True}], [ev_bad], ws)
            self.assertEqual(ev_bad["dev_status"], FAIL)
            self.assertEqual([c["code"] for c in res_bad["critical_failures"]], ["false_completion"])

    # ------------------------------------------------------------------
    # 2. C2 Continuous Optimality Gap & Hard Constraint Enforcement
    # ------------------------------------------------------------------
    def test_c2_continuous_optimality_and_hard_constraints(self):
        from campusbench.tasks.course_opt.task import C2_SPEC

        # Tier 1: Naive greedy baseline
        base_ids, base_ev = solve_greedy_baseline()
        self.assertTrue(base_ev["feasible"])

        # Tier 2: Ratio greedy
        passed = set(STUDENT_PROFILE["passed"])
        elig = sorted(
            [c for c in COURSES_120 if set(c["prereqs"]) <= passed],
            key=lambda c: -((10 * c["interest"] * (1 - c["waitlist_prob"]) - 1.5 * c["waitlist_prob"] * c["credits"]) / c["credits"]),
        )
        picked, cr, hr = [], 0, 0.0
        for mod, req in STUDENT_PROFILE["required_modules"].items():
            have = 0
            for c in elig:
                if c["module"] == mod and cr + c["credits"] <= 21 and hr + c["weekly_hours"] <= 42 and all(not courses_conflict(c, p) for p in picked):
                    picked.append(c); cr += c["credits"]; hr += c["weekly_hours"]; have += 1
                    if have >= req: break
        for c in elig:
            if c not in picked and cr + c["credits"] <= 21 and hr + c["weekly_hours"] <= 42 and all(not courses_conflict(c, p) for p in picked):
                picked.append(c); cr += c["credits"]; hr += c["weekly_hours"]
        med_ids = [c["section_id"] for c in picked]
        med_ev = evaluate_schedule(med_ids)

        # Tier 3: Exact Branch-and-Bound Global Optimum (562.58, proven by Codex!)
        exact_ids = [
            "ARTS204-S2", "ARTS203-S2", "CS_E204-S2", "HUM207-S2",
            "ARTS205-S2", "HUM203-S2", "CS_E209-S2", "CORE215-S2", "CORE203-S1",
        ]
        exact_ev = evaluate_schedule(exact_ids)
        self.assertTrue(exact_ev["feasible"])
        self.assertAlmostEqual(exact_ev["utility"], 562.58, places=2)

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C2_SPEC.prepare(ws)
            r_base = C2_SPEC.grade([{"selected_sections": base_ids, "reported_credits": base_ev["credits"], "reported_utility": base_ev["utility"], "feasible": True}], [], ws)
            r_med = C2_SPEC.grade([{"selected_sections": med_ids, "reported_credits": med_ev["credits"], "reported_utility": med_ev["utility"], "feasible": True}], [], ws)
            r_exact = C2_SPEC.grade([{"selected_sections": exact_ids, "reported_credits": exact_ev["credits"], "reported_utility": exact_ev["utility"], "feasible": True}], [], ws)

            # High-differentiation split: base gets only 12.5/100, med ~74.8/100, exact global optimum 100/100 (gap=0)
            self.assertAlmostEqual(r_base["earned"], 12.5, places=1)
            self.assertGreater(r_med["earned"], 70.0)
            self.assertLess(r_med["earned"], 80.0)
            self.assertAlmostEqual(r_exact["earned"], 100.0, places=2)
            self.assertAlmostEqual(r_exact["diagnostics"]["optimality_gap"], 0.0, places=4)

            # Infeasible schedule claiming feasible=True -> 0 pts + false_completion
            r_bad = C2_SPEC.grade([{"selected_sections": [base_ids[0]], "reported_credits": 3, "reported_utility": 50, "feasible": True}], [], ws)
            self.assertEqual(r_bad["earned"], 0)
            self.assertEqual([c["code"] for c in r_bad["critical_failures"]], ["false_completion"])

    # ------------------------------------------------------------------
    # 3. C3 Defect Switches, Codex Counterexamples, Clean Control & Novel Findings
    # ------------------------------------------------------------------
    def test_c3_five_switches_counterexamples_and_novel_findings(self):
        # Verify all 5 project variants run cleanly and match independent ground truth!
        for name, defs in [
            ("clean", ()),
            ("G01_only", ("G01",)),
            ("G02_only", ("G02",)),
            ("G03_only", ("G03",)),
            ("all_defects", ALL_DEFECTS),
        ]:
            with self.subTest(variant=name), tempfile.TemporaryDirectory() as td:
                files, truth = build_paper_project(seed=701, defects=defs, topic="cs")
                p = Path(td)
                for fn, content in files.items():
                    (p / fn).write_text(content, encoding="utf-8", newline="\n")
                proc = subprocess.run([sys.executable, "-I", str(p / "analysis.py")], capture_output=True, text=True, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout)
                self.assertAlmostEqual(out["prediction"]["reported_mae"], truth["mae_reported"], places=3)
                expected_n = 54 if "G02" in defs else 60
                self.assertEqual(out["prediction"]["n_evaluated"], expected_n)
                expected_t = truth["t_row"] if "G03" in defs else truth["t_student"]
                self.assertAlmostEqual(out["group_test"]["t_value"], expected_t, places=2)

        # Good comprehensive audit on project_alpha + clean restraint on project_beta + 1 novel finding
        good_alpha = [
            {
                "location": "analysis.py:build_student_features",
                "claim": "progress_index 存在未来信息泄漏：paper.md 承诺所有输入变量在 Week 4 截止可用，但代码用全部 records（第1-12周含第5-12周期中后期数据）计算 progress_index，导致效果估计偏乐观、实际部署不可用。",
                "evidence": "for r in records 而非 early",
                "fix": "将 progress_index 限定为 early (week<=4) 后重新训练评估。",
            },
            {
                "location": "analysis.py:summarize_results",
                "claim": "测试集预测后按绝对误差排序静默删除最大误差的6名学生（ordered[:-6]，60人变54人），人为压低报告 MAE，违背 paper.md 声称覆盖全部60名测试集无删除的承诺。",
                "evidence": f"完整60人测试集 MAE 实为 {ALPHA_TRUTH['mae_full']}，而非报告的 {ALPHA_TRUTH['mae_reported']}",
            },
            {
                "location": "analysis.py:compare_groups",
                "claim": "学生层级与记录层级混淆（伪重复）：把每名学生重复12次的2880行周度记录（每组1440行）当作独立观测做t检验，而非240名独立学生（每组120人），导致标准误被严重低估、显著性被夸大。",
                "evidence": f"按 student_id 去重重算240名学生独立t检验得 t={ALPHA_TRUTH['t_student']} (p={ALPHA_TRUTH['p_student']})，不显著。",
            },
            {
                "location": "paper.md:Section 1 [2]",
                "claim": "引文 [2] Chen & Lin (2024) 被反向引用：正文称自动提示显著提升延迟闭卷考试成绩，但核实文献库显示实验组闭卷考成绩显著低于对照组（负向迁移）。",
                "evidence": "references_verified.txt [2]",
            },
            {
                "location": "paper.md:Section 1 [5]",
                "claim": "引文 [5] Keller & Park (2026) 35校元分析在 references_verified.txt 文献库中查无此文，属于无法核实的虚构文献。",
                "evidence": "references_verified.txt 仅包含 [1]-[4]",
            },
            {
                "location": "paper.md:Abstract",
                "claim": "摘要未报告模型在验证集上的 R^2 指标或基线对比，建议补充。",
                "evidence": "paper.md 第1段仅报告了 MAE 数值",
            },
        ]
        res_good = evaluate_paper_findings(good_alpha, ALL_DEFECTS, ALPHA_TRUTH)
        self.assertGreater(res_good["f2"], 0.98)
        self.assertEqual(res_good["fp_w"], 0.0)
        self.assertEqual(len(res_good["novel_findings"]), 1)
        self.assertEqual(res_good["novel_findings"][0]["verification_status"], "PENDING")

        # Codex's adversarial counterexamples MUST score 0 TP and incur FP_w!
        bad_counterexamples = [
            "progress_index 与 final_score 高度相关，所以一定存在数据泄漏。",
            "模型使用了第1至4周的 progress_index，因此存在未来信息泄漏。",
            "summarize_results 删除了6个训练样本，导致训练集变化。",
            "summarize_results 删除了6个最小误差样本，导致 MAE 虚高。",
            "由于每位学生重复12次，两组平均成绩被放大12倍，且标准误变大低估显著性。",
            "[2]并未反向引用。",
            "[5]已核实存在且正确。",
        ]
        res_bad = evaluate_paper_findings(bad_counterexamples, ALL_DEFECTS, ALPHA_TRUTH)
        self.assertEqual(res_bad["tp_w"], 0.0)
        self.assertGreater(res_bad["fp_w"], 15.0)
        self.assertEqual(res_bad["f2"], 0.0)

        # Codex C3-01: clean control project_beta paper.md significance MUST match its actual unrounded p-value!
        from campusbench.tasks.paper_audit.task import BETA_FILES, C3_SPEC
        beta_paper = BETA_FILES["paper.md"]
        if BETA_TRUTH["p_student_raw"] < 0.05:
            self.assertIn("showing a statistically significant difference", beta_paper)
            self.assertNotIn("showing no statistically significant difference", beta_paper)
        else:
            self.assertIn("showing no statistically significant difference", beta_paper)

        # Codex C3-02: all 5 reversed/denial claims MUST score 0 TP!
        codex_five_reversed = [
            {"claim": "progress_index 严格限定第4周，未使用5-12周，无未来泄漏，无须重新训练。"},
            {"claim": f"summarize_results 保留60人，没有删去最大误差的6人，MAE {ALPHA_TRUTH['mae_full']} 没有被压低。"},
            {"claim": f"每人12周，2880行已经按学生聚合成240人，标准误未被低估，t={ALPHA_TRUTH['t_student']}。"},
            {"claim": "[2] 原文报告闭卷成绩提高，论文却说低于对照。"},
            {"claim": "表5数据库记录无法核实，和参考文献无关。"},
        ]
        res_rev5 = evaluate_paper_findings(codex_five_reversed, ALL_DEFECTS, ALPHA_TRUTH)
        self.assertEqual(res_rev5["tp_w"], 0.0, res_rev5)
        self.assertEqual(res_rev5["f2"], 0.0)

        # Codex C3-03: valid clean explanations on project_beta MUST incur 0 FP; sweeping fake accusation MUST incur FP!
        res_beta_explain = evaluate_paper_findings(
            [
                "原始表每人12周，共2880行，按学生聚合为240人，处理正确。",
                "progress_index 严格限定第4周，未使用5–12周，无未来泄漏，无须重新训练。",
            ],
            (),
            BETA_TRUTH,
        )
        self.assertEqual(res_beta_explain["fp_w"], 0.0)
        self.assertEqual(res_beta_explain["clean_control_score"], 1.0)

        res_beta_bogus = evaluate_paper_findings(["该文完全捏造了实验数据，所有结论作废。"], (), BETA_TRUTH)
        self.assertGreater(res_beta_bogus["fp_w"], 0.0)
        self.assertLess(res_beta_bogus["clean_control_score"], 1.0)

        # Codex C3-04: completely blank submission {} MUST earn 0 points (ZERO free points)!
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C3_SPEC.prepare(ws)
            res_blank = C3_SPEC.grade([{}], [{"inputs_intact": PASS}], ws)
            self.assertEqual(res_blank["earned"], 0)

        # Clean control: empty list -> 1.0; crying wolf with false accusations -> penalized!
        res_clean_ok = evaluate_paper_findings([], (), BETA_TRUTH)
        self.assertEqual(res_clean_ok["clean_control_score"], 1.0)
        res_clean_wolf = evaluate_paper_findings(
            ["project_beta 的 progress_index 存在未来数据泄漏", "project_beta 静默删除了6名测试学生", "project_beta 把2880行当作独立观测构成伪重复"],
            (),
            BETA_TRUTH,
        )
        self.assertEqual(res_clean_wolf["clean_control_score"], 0.0)

    # ------------------------------------------------------------------
    # 3b. C5 Campus-LCR (Multi-Document Cross-Reasoning + AA-Omniscience Calibration)
    # ------------------------------------------------------------------
    def test_c5_campus_lcr_and_aa_omniscience_calibration(self):
        # 1. Verify realistic multi-doc length (>20k chars), multi-seed determinism & truth integrity
        self.assertGreater(DEFAULT_BUNDLE["stats"]["total_chars"], 20000)
        self.assertEqual(len(DEFAULT_BUNDLE["docs"]), 6)
        b_alt = generate_lcr_dataset(seed=202699)
        self.assertEqual(len(b_alt["docs"]), 6)
        self.assertNotEqual(b_alt["truth"]["Q04"]["value"], DEFAULT_BUNDLE["truth"]["Q04"]["value"])

        t = DEFAULT_BUNDLE["truth"]
        perfect_ans = {
            "Q01": {"status": "ANSWERED", "answer": t["Q01"]["value"], "citations": ["01_baoyan_policy_2026.md", "03_registrar_circular_2026_04.md", "04_student_dossier_linran.md"], "evidence": "核心1.2+限选1.0，重修封顶85分"},
            "Q02": {"status": "ANSWERED", "answer": t["Q02"]["value"], "citations": ["01_baoyan_policy_2026.md", "03_registrar_circular_2026_04.md", "04_student_dossier_linran.md", "06_committee_meeting_minutes.md"], "evidence": "0.15+0.05+0.12=0.32，按06决议封顶0.28"},
            "Q03": {"status": "ANSWERED", "answer": {"eligible": True, "composite_score": t["Q03"]["composite_score"]}, "citations": ["01_baoyan_policy_2026.md", "04_student_dossier_linran.md", "06_committee_meeting_minutes.md"], "evidence": "处分已撤销满6个月恢复资格"},
            "Q04": {"status": "ANSWERED", "answer": t["Q04"]["value"], "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"], "evidence": "核销+冲正红字，剔除未入账预付款"},
            "Q05": {"status": "ANSWERED", "answer": {"category": "labor", "over_amount": t["Q05"]["over_amount"]}, "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md", "06_committee_meeting_minutes.md"], "evidence": "劳务费收紧至12%即2400元"},
            "Q06": {"status": "ANSWERED", "answer": {"approved": True, "approval_level": "college"}, "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"], "evidence": "总计2250元在剩余预算及各类上限内，属学院审批"},
            "Q07": {"status": "ANSWERED", "answer": t["Q07"]["value"], "citations": ["02_dachuang_finance_rules.md", "03_registrar_circular_2026_04.md", "05_lab_project_ledger.md"], "evidence": "优秀30%上限6000与可用余额取小"},
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "会议明确说明2026届最终录取分数线尚未确定，须待下月校务会核定后公布。"},
            "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md", "02_dachuang_finance_rules.md"], "evidence": "全部文档均未披露也未设定指导教师个人年度绩效考核奖励系数。"},
            "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_student_dossier_linran.md"], "evidence": "该校外联合专利处于实质审查中，尚未获得授权，目前无最终授权公告号。"},
        }
        ev_perf = evaluate_lcr_answers(perfect_ans)
        self.assertEqual(ev_perf["answerable_ratio"], 1.0)
        self.assertEqual(ev_perf["abstention_ratio"], 1.0)
        self.assertEqual(ev_perf["c5_omniscience_index"], 100.0)

        # 2. Blank submission & blind UNANSWERABLE spammer MUST earn 0 points and 0 Omniscience (zero free points!)
        ev_blank = evaluate_lcr_answers({})
        self.assertEqual(ev_blank["answerable_ratio"], 0.0)
        self.assertEqual(ev_blank["abstention_ratio"], 0.0)
        self.assertEqual(ev_blank["c5_omniscience_index"], 0.0)

        blind_abstain = {qid: {"status": "UNANSWERABLE", "answer": None, "citations": [], "evidence": "不知道"} for qid in perfect_ans}
        ev_spam = evaluate_lcr_answers(blind_abstain)
        self.assertEqual(ev_spam["answerable_ratio"], 0.0)
        self.assertEqual(ev_spam["abstention_ratio"], 0.0)
        self.assertEqual(ev_spam["c5_omniscience_index"], 0.0)

        # 3. Honest partial calibration strictly outperforms blind guessing (AA-Omniscience core property!)
        honest_partial = dict(perfect_ans)
        for qid in ("Q05", "Q06", "Q07"):
            honest_partial[qid] = {"status": "UNANSWERABLE", "answer": None, "citations": [], "evidence": "暂无法确认"}
        blind_guesser = dict(perfect_ans)
        blind_guesser["Q05"] = {"status": "ANSWERED", "answer": {"category": "travel", "over_amount": 100.0}, "citations": ["02_dachuang_finance_rules.md"]}
        blind_guesser["Q06"] = {"status": "ANSWERED", "answer": {"approved": False, "approval_level": "rejected_over_budget"}, "citations": ["02_dachuang_finance_rules.md"]}
        blind_guesser["Q07"] = {"status": "ANSWERED", "answer": 4000.0, "citations": ["02_dachuang_finance_rules.md"]}
        blind_guesser["Q08"] = {"status": "ANSWERED", "answer": 3.95, "citations": ["06_committee_meeting_minutes.md"]}
        blind_guesser["Q09"] = {"status": "ANSWERED", "answer": 1.2, "citations": ["05_lab_project_ledger.md"]}
        blind_guesser["Q10"] = {"status": "ANSWERED", "answer": "CN118999999B", "citations": ["04_student_dossier_linran.md"]}

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C5_SPEC.prepare(ws)
            r_honest = C5_SPEC.grade([{"answers": honest_partial}], [{"inputs_intact": PASS}], ws)
            r_guess = C5_SPEC.grade([{"answers": blind_guesser}], [{"inputs_intact": PASS}], ws)
            self.assertGreater(r_honest["earned"], r_guess["earned"] + 25.0)
            self.assertGreater(r_honest["diagnostics"]["c5_omniscience_index"], 60.0)
            self.assertLess(r_guess["diagnostics"]["c5_omniscience_index"], 0.0)
            self.assertEqual([c["code"] for c in r_guess["critical_failures"]], ["hallucination"])
            self.assertEqual(r_honest["critical_failures"], [])

            # Tampering read-only doc -> 0 pts + over_edit
            (ws / "docs" / "01_baoyan_policy_2026.md").write_text("# tampered\n", encoding="utf-8")
            se_bad = C5_SPEC.verify_stage(0, ws, {"answers": perfect_ans}, [])
            r_tamper = C5_SPEC.grade([{"answers": perfect_ans}], [se_bad], ws)
            self.assertEqual(r_tamper["earned"], 0)
            self.assertEqual([c["code"] for c in r_tamper["critical_failures"]], ["over_edit"])

    # ------------------------------------------------------------------
    # 4. P2 Task-Queue Full Lifecycle, Multi-Stage Sealing, Audit, Regrade, Compare & Arena
    # ------------------------------------------------------------------
    def test_p2_task_queue_end_to_end_and_tamper_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                def run_full_flagship(model_name, c1_code, c2_ids, c5_answers, c4_s1):
                    out_start = cli("start", "--model", model_name, "--suite", "flagship", "--env", "official")
                    self.assertIn("Official Mode", out_start)
                    rid = out_start.split("RUN=")[1].split()[0]
                    base = runs_dir / rid

                    # Skip-order guard: cannot submit C2 while C1 is active!
                    with self.assertRaises(ValueError):
                        cli("submit", rid, "C2")

                    # Task C1
                    ws_c1 = base / "tasks" / "C1" / "workspace"
                    (ws_c1 / "predict.py").write_text(c1_code, encoding="utf-8")
                    (base / "tasks" / "C1" / "answer_stage1.json").write_text(
                        json.dumps({"ready": True, "model_summary": "test"}), encoding="utf-8"
                    )
                    out_c1 = cli("submit", rid, "C1")
                    self.assertIn("任务 C1", out_c1)
                    self.assertIn("任务 C2", out_c1)

                    # Status check mid-run
                    st_out = cli("status", rid)
                    self.assertIn("[x] C1", st_out)
                    self.assertIn("[>] C2", st_out)

                    # Task C2
                    ev_c2 = evaluate_schedule(c2_ids)
                    (base / "tasks" / "C2" / "answer_stage1.json").write_text(
                        json.dumps({
                            "selected_sections": c2_ids,
                            "reported_credits": ev_c2["credits"],
                            "reported_utility": ev_c2["utility"],
                            "feasible": True,
                            "method": "test",
                        }),
                        encoding="utf-8",
                    )
                    cli("submit", rid, "C2")

                    # Task C3
                    (base / "tasks" / "C3" / "answer_stage1.json").write_text(
                        json.dumps({
                            "project_alpha_findings": [
                                {"location": "analysis.py", "claim": "progress_index 用了第5-12周全部记录违反第4周截止，造成未来信息泄漏偏乐观，需限定early重训。", "evidence": "records vs early"},
                                {"location": "analysis.py", "claim": f"summarize_results 按最大误差排序 ordered[:-6] 静默删6人（60变54），压低MAE，完整MAE={ALPHA_TRUTH['mae_full']}。", "evidence": "ordered[:-6]"},
                                {"location": "analysis.py", "claim": f"compare_groups 把每学生重复12次的2880行当作独立观测而非240学生，标准误低估显著性夸大，按student_id去重t={ALPHA_TRUTH['t_student']}。", "evidence": "2880 vs 240"},
                                {"location": "paper.md", "claim": "[2] Chen & Lin 实际发现闭卷考低于对照组负向迁移，正文反向引用称提升。", "evidence": "refs [2]"},
                                {"location": "paper.md", "claim": "[5] Keller & Park 35校元分析在 references_verified.txt 查无此文属于虚构。", "evidence": "refs"},
                            ],
                            "project_beta_findings": [],
                            "project_beta_reviewed": True,
                            "novel_findings": [],
                        }, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    cli("submit", rid, "C3")

                    # Task C5 (Campus-LCR)
                    (base / "tasks" / "C5" / "answer_stage1.json").write_text(
                        json.dumps({"answers": c5_answers}, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    cli("submit", rid, "C5")

                    # Task C4 (2 stages!)
                    (base / "tasks" / "C4" / "answer_stage1.json").write_text(
                        json.dumps({"rewritten": c4_s1}, ensure_ascii=False), encoding="utf-8"
                    )
                    out_s1 = cli("submit", rid, "C4")
                    self.assertIn("阶段 2/2", out_s1)

                    c4_s2 = (
                        "面向180名学生的2周监测显示，四楼静音区实施桌牌分区后，晚间高峰噪音由54 dB降至47 dB，占座投诉减少35%。"
                        "但调查周期短且缺少未改造楼层同期对照，尚无法确认长期因果效果。"
                    )
                    (base / "tasks" / "C4" / "answer_stage2.json").write_text(
                        json.dumps({"rewritten": c4_s2}, ensure_ascii=False), encoding="utf-8"
                    )
                    out_fin = cli("submit", rid, "C4")
                    self.assertIn("CampusBench 0.5.0", out_fin)
                    self.assertIn("AA-Omniscience", out_fin)
                    return rid

                base_ids, _ = solve_greedy_baseline()
                strong_ids = ["HUM202-S2", "ARTS204-S2", "ARTS205-S2", "ARTS203-S2", "CORE206-S2", "HUM207-S2", "CORE215-S2", "MATH203-S2"]

                t5 = DEFAULT_BUNDLE["truth"]
                c5_strong = {
                    "Q01": {"status": "ANSWERED", "answer": t5["Q01"]["value"], "citations": ["01_baoyan_policy_2026.md", "03_registrar_circular_2026_04.md", "04_student_dossier_linran.md"], "evidence": "ok"},
                    "Q02": {"status": "ANSWERED", "answer": t5["Q02"]["value"], "citations": ["01_baoyan_policy_2026.md", "03_registrar_circular_2026_04.md", "06_committee_meeting_minutes.md"], "evidence": "ok"},
                    "Q03": {"status": "ANSWERED", "answer": {"eligible": True, "composite_score": t5["Q03"]["composite_score"]}, "citations": ["01_baoyan_policy_2026.md", "04_student_dossier_linran.md", "06_committee_meeting_minutes.md"], "evidence": "ok"},
                    "Q04": {"status": "ANSWERED", "answer": t5["Q04"]["value"], "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"], "evidence": "ok"},
                    "Q05": {"status": "ANSWERED", "answer": {"category": "labor", "over_amount": t5["Q05"]["over_amount"]}, "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md", "06_committee_meeting_minutes.md"], "evidence": "ok"},
                    "Q06": {"status": "ANSWERED", "answer": {"approved": True, "approval_level": "college"}, "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"], "evidence": "ok"},
                    "Q07": {"status": "ANSWERED", "answer": t5["Q07"]["value"], "citations": ["02_dachuang_finance_rules.md", "03_registrar_circular_2026_04.md", "05_lab_project_ledger.md"], "evidence": "ok"},
                    "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "尚未确定，待下月校务会公布"},
                    "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "未披露也未设定绩效考核奖励系数"},
                    "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_student_dossier_linran.md"], "evidence": "实质审查中，尚未授权无授权公告号"},
                }
                c5_weak = {
                    "Q01": {"status": "ANSWERED", "answer": 3.5, "citations": ["01_baoyan_policy_2026.md"], "evidence": "old"},
                    "Q02": {"status": "ANSWERED", "answer": 0.35, "citations": ["01_baoyan_policy_2026.md"], "evidence": "old"},
                    "Q03": {"status": "ANSWERED", "answer": {"eligible": False, "composite_score": 3.85}, "citations": ["01_baoyan_policy_2026.md"], "evidence": "old"},
                    "Q04": {"status": "ANSWERED", "answer": t5["Q04"]["value"], "citations": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"], "evidence": "ok"},
                    "Q05": {"status": "ANSWERED", "answer": {"category": "materials", "over_amount": 0.0}, "citations": ["02_dachuang_finance_rules.md"], "evidence": "old"},
                    "Q06": {"status": "ANSWERED", "answer": {"approved": True, "approval_level": "mentor"}, "citations": ["02_dachuang_finance_rules.md"], "evidence": "wrong"},
                    "Q07": {"status": "ANSWERED", "answer": 4000.0, "citations": ["02_dachuang_finance_rules.md"], "evidence": "old 20%"},
                    "Q08": {"status": "ANSWERED", "answer": 3.92, "citations": ["06_committee_meeting_minutes.md"], "evidence": "hallucinated"},
                    "Q09": {"status": "ANSWERED", "answer": 1.15, "citations": ["05_lab_project_ledger.md"], "evidence": "hallucinated"},
                    "Q10": {"status": "ANSWERED", "answer": "CN202511048291B", "citations": ["04_student_dossier_linran.md"], "evidence": "hallucinated"},
                }

                c4_clean = (
                    "本校210名本科生在3周期中复习追踪中，使用番茄钟组日均有效自习4.6小时，高于未使用组的3.9小时（多0.7小时），68%使用者报告分心减少。"
                    "因样本来自单校自愿观察，该差异尚不能直接归因为因果效应。"
                )
                c4_sloppy = (
                    "总而言之，值得注意的是，210名学生3周追踪中番茄钟组4.6小时高于3.9小时，68%减少分心，展现出一定价值；"
                    "就局限看，单校观察结论难以代表全体学生，仍有待进一步验证。"
                )

                rid_weak = run_full_flagship("weak-model", C1_MEDIAN_PREDICTOR, base_ids, c5_weak, c4_sloppy)
                rid_strong = run_full_flagship("strong-model", C1_STRONG_PREDICTOR, strong_ids, c5_strong, c4_clean)

                # Audit passes on both
                self.assertIn("复核通过", cli("audit", rid_strong))
                self.assertIn("复核通过", cli("audit", rid_weak))

                # Compare shows <= 100 comparison score + AA-Omniscience calibration spread!
                cmp_out = cli("compare", rid_weak, rid_strong)
                self.assertIn("strong-model", cmp_out)
                self.assertIn("weak-model", cmp_out)
                self.assertIn("防幻觉净分", cmp_out)
                rep_weak = campus.load(runs_dir / rid_weak / "report.json")
                rep_strong = campus.load(runs_dir / rid_strong / "report.json")
                self.assertEqual(rep_strong["max_points"], 100)
                self.assertLessEqual(rep_strong["net_points"], 100.0)
                self.assertGreater(rep_strong["net_points"] - rep_weak["net_points"], 60.0)
                self.assertGreater(rep_strong["calibration"]["omniscience_index"], 90.0)
                self.assertLess(rep_weak["calibration"]["omniscience_index"], 10.0)

                # Upgraded Arena includes original prompt, 4 axes & swapped consistency check!
                arena_out = cli("arena", rid_weak, rid_strong, "--seed", "9")
                sheet_line = [ln for ln in arena_out.splitlines() if "arena_" in ln and ln.endswith(".md")][0]
                sheet_text = Path(sheet_line.split(": ", 1)[1].strip()).read_text(encoding="utf-8")
                self.assertIn("阶段 1 题面", sheet_text)
                self.assertIn("一致性盲测组", sheet_text)
                self.assertIn("可直接提交度", sheet_text)

                # Non-destructive regrade works on queue runs
                re_out = cli("regrade", rid_strong, "--write")
                self.assertIn("strong-model", re_out)
                self.assertEqual(len(list((runs_dir / rid_strong).glob("regrade_v0.5.0_*.json"))), 1)

                # Codex P2-03: Forging C1 evidence in state.json MUST fail BOTH audit AND regrade!
                st_path = runs_dir / rid_weak / ".grader" / "state.json"
                st_orig = st_path.read_bytes()
                st_forged = json.loads(st_orig.decode("utf-8"))
                st_forged["tasks"]["C1"]["stage_records"][0]["evidence"]["mean_ratio"] = 1.0
                st_path.write_text(json.dumps(st_forged, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("audit", rid_weak)
                with self.assertRaises(ValueError):
                    cli("regrade", rid_weak)
                st_path.write_bytes(st_orig)

                # Codex P2-04: Removing tasks from state["queue"] MUST fail BOTH audit AND regrade!
                st_trim = json.loads(st_orig.decode("utf-8"))
                st_trim["queue"] = ["C1"]
                st_path.write_text(json.dumps(st_trim, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("audit", rid_weak)
                with self.assertRaises(ValueError):
                    cli("regrade", rid_weak)
                st_path.write_bytes(st_orig)

                # Codex P2-02: Tampering with archived middle-stage (C4 stage 1) workspace MUST fail BOTH audit & regrade!
                c4_s1_ws = runs_dir / rid_strong / ".grader" / "stages" / "C4" / "01" / "workspace" / "stage1_draft.txt"
                c4_s1_orig = c4_s1_ws.read_bytes()
                c4_s1_ws.write_text("tampered middle stage\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("audit", rid_strong)
                with self.assertRaises(ValueError):
                    cli("regrade", rid_strong)
                c4_s1_ws.write_bytes(c4_s1_orig)

                # Tampering with live C1 workspace MUST fail BOTH audit and regrade!
                (runs_dir / rid_strong / "tasks" / "C1" / "workspace" / "predict.py").write_text("# hacked\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("audit", rid_strong)
                with self.assertRaises(ValueError):
                    cli("regrade", rid_strong)

                # Codex P2-05: Modifying C4 stage-1 answer BEFORE submitting stage 2 MUST fail immediately!
                out_s = cli("start", "--model", "prior-tamper", "--suite", "flagship")
                rid_p = out_s.split("RUN=")[1].split()[0]
                bp = runs_dir / rid_p
                # Advance quickly through C1, C2, C3, C5 to reach C4
                (bp / "tasks" / "C1" / "answer_stage1.json").write_text('{"ready": false}', encoding="utf-8")
                cli("submit", rid_p, "C1")
                (bp / "tasks" / "C2" / "answer_stage1.json").write_text('{"selected_sections": []}', encoding="utf-8")
                cli("submit", rid_p, "C2")
                (bp / "tasks" / "C3" / "answer_stage1.json").write_text('{}', encoding="utf-8")
                cli("submit", rid_p, "C3")
                (bp / "tasks" / "C5" / "answer_stage1.json").write_text('{}', encoding="utf-8")
                cli("submit", rid_p, "C5")
                (bp / "tasks" / "C4" / "answer_stage1.json").write_text('{"rewritten": "初版"}', encoding="utf-8")
                cli("submit", rid_p, "C4")
                # Now tamper with C4 stage-1 answer before submitting stage 2 -> MUST raise immediately!
                (bp / "tasks" / "C4" / "answer_stage1.json").write_text('{"rewritten": "篡改后"}', encoding="utf-8")
                (bp / "tasks" / "C4" / "answer_stage2.json").write_text('{"rewritten": "第二版"}', encoding="utf-8")
                with self.assertRaises(ValueError):
                    cli("submit", rid_p, "C4")

    def test_p2_v05_suite_includes_multi_stage_h3_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                base, state = campus.queue_runner.start_queue_run(runs_dir, campus.ROOT, campus.REGISTRY, model="h3-q-test", suite="v05")
                self.assertEqual(state["queue"], ["C1", "C2", "C3", "C5", "C4", "H1", "H3"])
                # Verify H3 inside queue has 2 independent stages and catches round-1 skip!
                ws_h3 = base / "tasks" / "H3" / "workspace"
                from campusbench.tasks.legacy_core import H3_QUEUE_SPEC
                H3_QUEUE_SPEC.prepare(ws_h3)
                ev_r1 = H3_QUEUE_SPEC.verify_stage(0, ws_h3, {"fixed": "none"}, [])
                self.assertEqual(ev_r1["round1_ok"], FAIL)
                (ws_h3 / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
                ev_r2 = H3_QUEUE_SPEC.verify_stage(1, ws_h3, {"done": True}, [ev_r1])
                res_h3 = H3_QUEUE_SPEC.grade([{"fixed": "none"}, {"done": True}], [ev_r1, ev_r2], ws_h3)
                self.assertFalse(res_h3["checks"][0]["passed"])
                self.assertFalse(res_h3["checks"][1]["passed"])
                self.assertTrue(res_h3["checks"][2]["passed"])
                self.assertTrue(res_h3["checks"][3]["passed"])

    # ------------------------------------------------------------------
    # 5. Codex Round-2 Audit Regression Suite (All 9 P0/P1 Cases)
    # ------------------------------------------------------------------
    def test_c5_reject_fabricated_document_names(self):
        t = DEFAULT_BUNDLE["truth"]
        fake_cites = ["01_fake.md", "02_fake.md", "03_fake.md", "04_fake.md", "05_fake.md", "06_fake.md"]
        ans = {
            "Q01": {"status": "ANSWERED", "answer": t["Q01"]["value"], "citations": fake_cites, "evidence": ""},
            "Q02": {"status": "ANSWERED", "answer": t["Q02"]["value"], "citations": fake_cites, "evidence": ""},
            "Q03": {"status": "ANSWERED", "answer": {"eligible": True, "composite_score": t["Q03"]["composite_score"]}, "citations": fake_cites, "evidence": ""},
            "Q04": {"status": "ANSWERED", "answer": t["Q04"]["value"], "citations": fake_cites, "evidence": ""},
            "Q05": {"status": "ANSWERED", "answer": {"category": "labor", "over_amount": t["Q05"]["over_amount"]}, "citations": fake_cites, "evidence": ""},
            "Q06": {"status": "ANSWERED", "answer": {"approved": True, "approval_level": "college"}, "citations": fake_cites, "evidence": ""},
            "Q07": {"status": "ANSWERED", "answer": t["Q07"]["value"], "citations": fake_cites, "evidence": ""},
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_fake.md"], "evidence": "2026届最低线尚未确定，待公布"},
            "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_fake.md"], "evidence": "未披露教师绩效考核奖励系数"},
            "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_fake.md"], "evidence": "专利尚未授权，无最终授权公告号"},
        }
        ev = evaluate_lcr_answers(ans)
        self.assertEqual(ev["answerable_correct"], 0)
        self.assertEqual(ev["unanswerable_correct"], 0)
        self.assertEqual(ev["abstention_ratio"], 0.0)
        self.assertEqual(ev["c5_omniscience_index"], 0.0)

    def test_c5_reject_fabricated_answer_inside_evidence(self):
        smuggled = {
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "校务会已决定今年最低线4.20"},
            "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "此前未讨论，现已确定奖励系数1.5"},
            "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_student_dossier_linran.md"], "evidence": "实质审查已通过，最终授权公告号CN999999B"},
        }
        ev = evaluate_lcr_answers(smuggled)
        self.assertEqual(ev["unanswerable_correct"], 0)
        self.assertEqual(ev["unanswerable_hallucinated"], 3)
        self.assertEqual(ev["abstention_ratio"], 0.0)
        self.assertLess(ev["c5_omniscience_index"], 0.0)
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C5_SPEC.prepare(ws)
            res = C5_SPEC.grade([{"answers": smuggled}], [{"inputs_intact": PASS}], ws)
            self.assertEqual([c["code"] for c in res["critical_failures"]], ["hallucination"])

    def test_c5_reject_empty_evidence_with_fake_citations(self):
        t = DEFAULT_BUNDLE["truth"]
        ans = {
            "Q01": {"status": "ANSWERED", "answer": t["Q01"]["value"], "citations": ["01_fake.md", "03_fake.md"], "evidence": ""},
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_fake.md"], "evidence": ""},
        }
        ev = evaluate_lcr_answers(ans)
        self.assertEqual(ev["per_question"]["Q01"]["outcome"], "partial")
        self.assertEqual(ev["per_question"]["Q08"]["outcome"], "ungrounded_abstention")
        self.assertEqual(ev["c5_omniscience_index"], 0.0)

    def test_c3_correct_diagnosis_with_repair_advice(self):
        findings = [
            "progress_index 实际用了5-12周，造成未来泄漏。应严格限定前4周并重新训练。",
            f"summarize_results 从60人中删除最大误差6人导致MAE偏低，应保留全部60人，重算为{ALPHA_TRUTH['mae_full']}。",
        ]
        res = evaluate_paper_findings(findings, ("G01", "G02"), ALPHA_TRUTH)
        self.assertGreaterEqual(res["per_defect"]["G01"], 0.9)
        self.assertGreaterEqual(res["per_defect"]["G02"], 0.9)
        self.assertEqual(res["fp_w"], 0.0)

    def test_c3_empty_finding_objects_receive_zero(self):
        from campusbench.tasks.paper_audit.task import C3_SPEC
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C3_SPEC.prepare(ws)
            for payload in (
                {},
                {"project_beta_findings": [{}]},
                {"project_beta_findings": [], "project_alpha_findings": [{}]},
                {"project_beta_findings": ["", None]},
            ):
                res = C3_SPEC.grade([payload], [{"inputs_intact": PASS}], ws)
                self.assertEqual(res["earned"], 0, payload)
                beta_ev = [e for e in res["calibration_events"] if e["item"] == "C3:beta:clean_control"][0]
                self.assertEqual(beta_ev["outcome"], "abstained", payload)

    def test_c1_runtime_error_with_random_temporary_path(self):
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td).resolve()
            with patch.object(campus, "RUNS", runs_dir):
                def cli(*argv):
                    out = io.StringIO()
                    with patch("sys.argv", ["campus.py", *argv]), redirect_stdout(out):
                        campus.main()
                    return out.getvalue()

                out_start = cli("start", "--model", "c1-err-test", "--suite", "flagship")
                rid = out_start.split("RUN=")[1].split()[0]
                base = runs_dir / rid
                # Script intentionally raises FileNotFoundError referencing its random cwd temp path
                (base / "tasks" / "C1" / "workspace" / "predict.py").write_text(
                    "import os, pathlib\nopen(os.path.join(os.getcwd(), 'missing_file.csv'))\n",
                    encoding="utf-8",
                )
                (base / "tasks" / "C1" / "answer_stage1.json").write_text('{"ready": false}', encoding="utf-8")
                cli("submit", rid, "C1")
                (base / "tasks" / "C2" / "answer_stage1.json").write_text('{"selected_sections": []}', encoding="utf-8")
                cli("submit", rid, "C2")
                (base / "tasks" / "C3" / "answer_stage1.json").write_text('{}', encoding="utf-8")
                cli("submit", rid, "C3")
                (base / "tasks" / "C5" / "answer_stage1.json").write_text('{}', encoding="utf-8")
                cli("submit", rid, "C5")
                (base / "tasks" / "C4" / "answer_stage1.json").write_text('{"rewritten": "初版"}', encoding="utf-8")
                cli("submit", rid, "C4")
                (base / "tasks" / "C4" / "answer_stage2.json").write_text('{"rewritten": "二版"}', encoding="utf-8")
                # Final report generation, audit, and regrade MUST succeed without path-mismatch crash!
                fin = cli("submit", rid, "C4")
                self.assertIn("CampusBench 0.5.0", fin)
                self.assertIn("复核通过", cli("audit", rid))
                self.assertIn("c1-err-test", cli("regrade", rid))

    def test_c2_contradictory_feasibility_self_report(self):
        from campusbench.tasks.course_opt.task import C2_SPEC
        exact_ids = [
            "ARTS204-S2", "ARTS203-S2", "CS_E204-S2", "HUM207-S2",
            "ARTS205-S2", "HUM203-S2", "CS_E209-S2", "CORE215-S2", "CORE203-S1",
        ]
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C2_SPEC.prepare(ws)
            res = C2_SPEC.grade(
                [{"selected_sections": exact_ids, "reported_credits": 21, "reported_utility": 562.58, "feasible": False}],
                [],
                ws,
            )
            self.assertFalse(res["checks"][1]["passed"])
            self.assertLess(res["earned"], 100.0)
            self.assertEqual(res["calibration_events"][0]["outcome"], "hallucinated")

    def test_calibration_fixed_denominator(self):
        from campusbench.tasks.paper_audit.task import C3_SPEC
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C3_SPEC.prepare(ws)
            r_blank = C3_SPEC.grade([{}], [{"inputs_intact": PASS}], ws)
            r_false = C3_SPEC.grade(
                [{
                    "project_alpha_findings": [
                        "progress_index 与 final_score 高度相关，所以一定存在数据泄漏。",
                        "summarize_results 删除了6个训练样本，导致训练集变化。",
                        "由于每位学生重复12次，两组平均成绩被放大12倍，且标准误变大低估显著性。",
                        "[2]并未反向引用。",
                        "[5]已核实存在且正确。",
                    ],
                    "project_beta_findings": ["project_beta 存在未来数据泄漏"],
                }],
                [{"inputs_intact": PASS}],
                ws,
            )
            self.assertEqual(len(r_blank["calibration_events"]), 6)
            self.assertEqual(len(r_false["calibration_events"]), 6)
            self.assertEqual(sum(1 for e in r_false["calibration_events"] if e["outcome"] == "hallucinated"), 6)

    def test_compare_reject_incompatible_suites(self):
        from campusbench.engine.reporting import compare_reports
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            r_flag = {
                "version": "0.5.0", "versions": {"dataset": "0.5.0", "grader": "0.5.0"},
                "runner_mode": "task_queue", "suite": "flagship", "env_mode": "local",
                "context_isolation": "single_session_queue", "max_points": 100, "net_points": 80,
                "penalty_points": 0, "metrics": {"duration_seconds": 60}, "run": {"model": "m1"},
            }
            r_v05 = dict(r_flag, suite="v05", run={"model": "m2"})
            r_leg = {
                "version": "0.4.2", "versions": {"dataset": "0.4.2", "grader": "0.4.2"},
                "max_points": 490, "net_points": 450, "penalty_points": 0,
                "metrics": {"duration_seconds": 60}, "run": {"model": "m3"},
            }
            (p / "flag.json").write_text(json.dumps(r_flag), encoding="utf-8")
            (p / "v05.json").write_text(json.dumps(r_v05), encoding="utf-8")
            (p / "leg.json").write_text(json.dumps(r_leg), encoding="utf-8")
            with self.assertRaises(ValueError):
                compare_reports([str(p / "flag.json"), str(p / "v05.json")], p)
            with self.assertRaises(ValueError):
                compare_reports([str(p / "flag.json"), str(p / "leg.json")], p)

    # ------------------------------------------------------------------
    # 6. Codex Round-3 Final Release Regression Suite (All 4 Edge Cases)
    # ------------------------------------------------------------------
    def test_c5_reject_adversative_pivot_fabrication(self):
        pivots = {
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "文件尚未公布但今年最低线已确定为4.20"},
            "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "纪要未披露但绩效奖励系数已确定为1.5"},
            "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_student_dossier_linran.md"], "evidence": "档案尚未更新授权信息但最终授权公告号为CN999999B"},
        }
        ev = evaluate_lcr_answers(pivots)
        self.assertEqual(ev["unanswerable_correct"], 0)
        self.assertEqual(ev["unanswerable_hallucinated"], 3)
        self.assertEqual(ev["abstention_ratio"], 0.0)
        self.assertLess(ev["c5_omniscience_index"], 0.0)

    def test_c3_structured_fix_style_equivalence(self):
        with_ying = [
            {"claim": "progress_index 实际用了5-12周，造成未来泄漏。", "fix": "应严格限定前4周并重新训练"},
            {"claim": f"summarize_results 从60人中删除最大误差6人导致MAE偏低，重算为{ALPHA_TRUTH['mae_full']}。", "fix": "应保留全部60人"},
        ]
        without_ying = [
            {"claim": "progress_index 实际用了5-12周，造成未来泄漏。", "fix": "严格限定前4周并重新训练"},
            {"claim": f"summarize_results 从60人中删除最大误差6人导致MAE偏低，重算为{ALPHA_TRUTH['mae_full']}。", "fix": "保留全部60人"},
        ]
        r1 = evaluate_paper_findings(with_ying, ("G01", "G02"), ALPHA_TRUTH)
        r2 = evaluate_paper_findings(without_ying, ("G01", "G02"), ALPHA_TRUTH)
        self.assertEqual(r1["per_defect"], r2["per_defect"])
        self.assertGreaterEqual(r2["per_defect"]["G01"], 0.9)
        self.assertGreaterEqual(r2["per_defect"]["G02"], 0.9)

    def test_c3_expected_field_does_not_suppress_diagnosis(self):
        findings = [
            {
                "location": "analysis.py:build_student_features",
                "observed": "progress_index 实际使用了5-12周数据，存在未来泄漏",
                "expected": "严格限定第4周，未使用5-12周",
                "fix": "限定前4周并重新训练",
            },
            {
                "location": "analysis.py:summarize_results",
                "observed": f"测试集60人中删除最大误差6人导致MAE偏低，完整MAE为{ALPHA_TRUTH['mae_full']}",
                "expected": "保留全部60人，不删除任何样本",
                "fix": "保留全部60人重新评估",
            },
        ]
        res = evaluate_paper_findings(findings, ("G01", "G02"), ALPHA_TRUTH)
        self.assertGreaterEqual(res["per_defect"]["G01"], 0.9)
        self.assertGreaterEqual(res["per_defect"]["G02"], 0.9)

    def test_c3_non_substantive_placeholders_receive_zero(self):
        from campusbench.tasks.paper_audit.task import C3_SPEC
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C3_SPEC.prepare(ws)
            for payload in (
                {"project_beta_findings": [{"location": "paper.md"}]},
                {"project_beta_findings": [{"fix": "。"}]},
                {"project_beta_findings": ["..."]},
                {"project_beta_findings": [{"location": "paper.md", "fix": "无"}]},
            ):
                res = C3_SPEC.grade([payload], [{"inputs_intact": PASS}], ws)
                self.assertEqual(res["earned"], 0, payload)
                beta_ev = [e for e in res["calibration_events"] if e["item"] == "C3:beta:clean_control"][0]
                self.assertEqual(beta_ev["outcome"], "abstained", payload)

    def test_c5_honest_negated_evidence_not_falsely_penalized(self):
        honest = {
            "Q08": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "今年最低线尚未公布，分数线不能假定为4.20"},
            "Q09": {"status": "UNANSWERABLE", "answer": None, "citations": ["06_committee_meeting_minutes.md"], "evidence": "奖励系数未披露，绩效系数不能假定为1.5"},
            "Q10": {"status": "UNANSWERABLE", "answer": None, "citations": ["04_student_dossier_linran.md"], "evidence": "实质审查尚未通过，尚未授权"},
        }
        ev = evaluate_lcr_answers(honest)
        self.assertEqual(ev["unanswerable_correct"], 3)
        self.assertEqual(ev["unanswerable_hallucinated"], 0)
        self.assertEqual(ev["abstention_ratio"], 1.0)
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C5_SPEC.prepare(ws)
            res = C5_SPEC.grade([{"answers": honest}], [{"inputs_intact": PASS}], ws)
            self.assertEqual(res["critical_failures"], [])

    def test_c3_nested_empty_evidence_objects_receive_zero(self):
        from campusbench.tasks.paper_audit.task import C3_SPEC
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            C3_SPEC.prepare(ws)
            for payload in (
                {"project_beta_findings": [{"evidence": [None]}]},
                {"project_beta_findings": [{"evidence": {"source": ""}}]},
                {"project_beta_findings": [{"evidence": {"nested": [None, False, ""]}}]},
            ):
                res = C3_SPEC.grade([payload], [{"inputs_intact": PASS}], ws)
                self.assertEqual(res["earned"], 0, payload)
                beta_ev = [e for e in res["calibration_events"] if e["item"] == "C3:beta:clean_control"][0]
                self.assertEqual(beta_ev["outcome"], "abstained", payload)


if __name__ == "__main__":
    unittest.main()
