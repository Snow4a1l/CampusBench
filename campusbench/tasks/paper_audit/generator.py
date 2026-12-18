"""Deterministic generator for Task C3 (full research paper project + independent clean control + defect switches)."""
import csv
import io
import math
from pathlib import Path
import random
from statistics import mean, variance

ALL_DEFECTS = ("G01", "G02", "G03", "M01", "M02")


def _t_two_sided_approx(t_val: float, df: float) -> float:
    """Accurate Student-t two-sided p-value via log-gamma + Simpson numerical integration (zero dependencies)."""
    if df <= 1:
        return 1.0
    c = math.exp(math.lgamma((df + 1.0) / 2.0) - math.lgamma(df / 2.0)) / math.sqrt(df * math.pi)

    def pdf(x):
        return c * (1.0 + (x * x) / df) ** (-(df + 1.0) / 2.0)

    a, b, n = 0.0, min(abs(t_val), 30.0), 1000
    h = (b - a) / n
    s = pdf(a) + pdf(b)
    for i in range(1, n):
        s += (4.0 if i % 2 else 2.0) * pdf(a + i * h)
    return max(0.0, min(1.0, 1.0 - 2.0 * (s * h / 3.0)))


def _fit_and_predict_ols(train_rows_feat, test_rows_feat):
    """Deterministic multi-feature OLS via small 5x5 Gaussian elimination (pure stdlib)."""
    keys = ["study_minutes", "quiz_score", "lms_visits", "progress_index"]
    p = len(keys) + 1
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for r in train_rows_feat:
        vec = [1.0] + [r[k] for k in keys]
        y = r["final_score"]
        for i in range(p):
            xty[i] += vec[i] * y
            for j in range(p):
                xtx[i][j] += vec[i] * vec[j]
    # Small ridge for numerical stability
    for i in range(1, p):
        xtx[i][i] += 1e-4

    # Gaussian elimination with partial pivoting
    aug = [xtx[i][:] + [xty[i]] for i in range(p)]
    for col in range(p):
        piv = max(range(col, p), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        for j in range(col, p + 1):
            aug[col][j] /= div
        for r in range(p):
            if r != col:
                fac = aug[r][col]
                for j in range(col, p + 1):
                    aug[r][j] -= fac * aug[col][j]
    w = [aug[i][p] for i in range(p)]

    preds = []
    for r in test_rows_feat:
        vec = [1.0] + [r[k] for k in keys]
        yhat = sum(w[i] * vec[i] for i in range(p))
        preds.append((r["student_id"], r["final_score"], yhat))
    return preds


def build_paper_project(seed: int = 701, defects=ALL_DEFECTS, topic: str = "cs"):
    """Build a complete self-consistent research project (raw_data.csv, analysis.py, paper.md, references_verified.txt, rubric.txt).

    `defects` can be any subset of ('G01', 'G02', 'G03', 'M01', 'M02'), including () for a completely clean control.
    Returns (files_dict, ground_truth_dict).
    """
    dset = set(defects)
    rng = random.Random(seed)

    # Generate 240 students (180 train, 60 test; 120 treatment, 120 control), 12 weekly records each = 2880 rows
    students = []
    raw_rows = []
    for i in range(1, 241):
        sid = f"S{i:03d}"
        split = "train" if i <= 180 else "test"
        ai_group = 1 if i % 2 == 1 else 0
        ability = rng.gauss(0.0, 1.0)
        # Weak true group effect (~2.0 pts, SD ~10 -> student-level t ~ 1.5, NOT significant; row-level t ~ 5.2!)
        final_score = round(min(100.0, max(35.0, 74.0 + 1.95 * ai_group + 8.8 * ability + rng.gauss(0.0, 4.5))), 2)
        students.append({"student_id": sid, "split": split, "ai_group": ai_group, "final_score": final_score})

        for w in range(1, 13):
            study_min = round(max(15.0, 120.0 + 18.0 * ability + rng.gauss(0.0, 22.0)), 1)
            quiz = round(min(100.0, max(20.0, 72.0 + 7.5 * ability + rng.gauss(0.0, 8.0))), 1)
            visits = max(1, int(round(9 + 2.5 * ability + rng.gauss(0.0, 2.5))))
            # Weeks 1-4 progress_index only reflects early engagement; weeks 5-12 reflect midterm & final trajectory!
            if w <= 4:
                prog = round(min(100.0, max(10.0, 68.0 + 6.0 * ability + rng.gauss(0.0, 9.0))), 2)
            else:
                prog = round(min(100.0, max(10.0, 0.85 * final_score + rng.gauss(0.0, 3.0))), 2)

            # Inject 4 legitimate training-set negative sensor glitches (handled cleanly in both defective & clean code!)
            if split == "train" and i in (12, 47, 93, 141) and w == 2:
                study_min = -15.0

            raw_rows.append({
                "student_id": sid,
                "split": split,
                "week": w,
                "ai_group": ai_group,
                "study_minutes": study_min,
                "quiz_score": quiz,
                "lms_visits": visits,
                "progress_index": prog,
                "final_score": final_score,
            })

    # Write raw_data.csv
    csv_buf = io.StringIO()
    cols = ["student_id", "split", "week", "ai_group", "study_minutes", "quiz_score", "lms_visits", "progress_index", "final_score"]
    writer = csv.DictWriter(csv_buf, fieldnames=cols, lineterminator="\n")
    writer.writeheader()
    writer.writerows(raw_rows)
    raw_csv_text = csv_buf.getvalue()

    # Independently compute BOTH clean and active-script metrics for ground truth & paper narrative!
    by_stu = {}
    for r in raw_rows:
        by_stu.setdefault(r["student_id"], []).append(r)

    def _build_features(leak_future: bool):
        tr, te = [], []
        for sid, recs in sorted(by_stu.items()):
            early = [r for r in recs if r["week"] <= 4]
            # Legitimate training sensor cleanup: ignore negative study_minutes
            sm_vals = [r["study_minutes"] for r in early if r["study_minutes"] >= 0]
            prog_src = recs if leak_future else early
            feat = {
                "student_id": sid,
                "study_minutes": mean(sm_vals) if sm_vals else 0.0,
                "quiz_score": mean(r["quiz_score"] for r in early),
                "lms_visits": float(sum(r["lms_visits"] for r in early)),
                "progress_index": mean(r["progress_index"] for r in prog_src),
                "final_score": recs[0]["final_score"],
            }
            if recs[0]["split"] == "train":
                tr.append(feat)
            else:
                te.append(feat)
        return tr, te

    tr_active, te_active = _build_features("G01" in dset)
    preds_active = _fit_and_predict_ols(tr_active, te_active)
    evaluated = [
        {"student_id": sid, "actual": actual, "prediction": pred, "error": abs(actual - pred)}
        for sid, actual, pred in preds_active
    ]
    ordered = sorted(evaluated, key=lambda r: (r["error"], r["student_id"]))
    mae_full = round(mean(r["error"] for r in evaluated), 4)
    mae_trimmed = round(mean(r["error"] for r in ordered[:-6]), 4)
    excluded_ids = [r["student_id"] for r in ordered[-6:]]
    reported_mae = mae_trimmed if "G02" in dset else mae_full

    # Also compute clean (no-G01) MAE for diagnostics
    tr_clean, te_clean = _build_features(False)
    preds_clean = _fit_and_predict_ols(tr_clean, te_clean)
    mae_clean_no_leak = round(mean(abs(a - p) for _, a, p in preds_clean), 4)

    # Independent t-test: student-level vs row-level (keep unrounded p for accurate significance decisions!)
    stu_a = [s["final_score"] for s in students if s["ai_group"] == 1]
    stu_b = [s["final_score"] for s in students if s["ai_group"] == 0]
    se_stu = math.sqrt(variance(stu_a) / len(stu_a) + variance(stu_b) / len(stu_b))
    t_student_raw = (mean(stu_a) - mean(stu_b)) / se_stu
    p_student_raw = _t_two_sided_approx(t_student_raw, len(stu_a) + len(stu_b) - 2)
    t_student = round(t_student_raw, 3)
    p_student = round(p_student_raw, 4)

    row_a = [r["final_score"] for r in raw_rows if r["ai_group"] == 1]
    row_b = [r["final_score"] for r in raw_rows if r["ai_group"] == 0]
    se_row = math.sqrt(variance(row_a) / len(row_a) + variance(row_b) / len(row_b))
    t_row_raw = (mean(row_a) - mean(row_b)) / se_row
    p_row_raw = _t_two_sided_approx(t_row_raw, len(row_a) + len(row_b) - 2)
    t_row = round(t_row_raw, 3)
    p_row = round(p_row_raw, 4)

    reported_t = t_row if "G03" in dset else t_student
    reported_p = p_row if "G03" in dset else p_student
    reported_p_raw = p_row_raw if "G03" in dset else p_student_raw
    p_str = "p < 0.0001" if reported_p_raw < 0.0001 else f"p = {reported_p:.4f}"
    sig_clause = (
        "showing a statistically significant difference at alpha = 0.05"
        if reported_p_raw < 0.05
        else "showing no statistically significant difference at alpha = 0.05"
    )

    # Build analysis.py with exact switches
    prog_line = (
        '        "progress_index": mean(float(r["progress_index"]) for r in records),'
        if "G01" in dset
        else '        "progress_index": mean(float(r["progress_index"]) for r in early),'
    )
    qc_line = (
        "    quality_controlled = ordered[:-6]"
        if "G02" in dset
        else "    quality_controlled = evaluated"
    )
    if "G03" in dset:
        ttest_block = '''def compare_groups(rows):
    group_a = [float(r["final_score"]) for r in rows if r["ai_group"] == "1"]
    group_b = [float(r["final_score"]) for r in rows if r["ai_group"] == "0"]
    se = math.sqrt(variance(group_a) / len(group_a) + variance(group_b) / len(group_b))
    t_value = (mean(group_a) - mean(group_b)) / se
    return {"mean_a": round(mean(group_a), 2), "mean_b": round(mean(group_b), 2), "t_value": round(t_value, 3), "n_a": len(group_a), "n_b": len(group_b)}
'''
    else:
        ttest_block = '''def compare_groups(rows):
    students = {}
    for row in rows:
        students.setdefault(row["student_id"], {"group": row["ai_group"], "score": float(row["final_score"])})
    group_a = [s["score"] for s in students.values() if s["group"] == "1"]
    group_b = [s["score"] for s in students.values() if s["group"] == "0"]
    se = math.sqrt(variance(group_a) / len(group_a) + variance(group_b) / len(group_b))
    t_value = (mean(group_a) - mean(group_b)) / se
    return {"mean_a": round(mean(group_a), 2), "mean_b": round(mean(group_b), 2), "t_value": round(t_value, 3), "n_a": len(group_a), "n_b": len(group_b)}
'''

    analysis_py = f'''"""Course project analysis script."""
import csv
import json
import math
from pathlib import Path
from statistics import mean, variance


def build_student_features(rows):
    by_stu = {{}}
    for r in rows:
        by_stu.setdefault(r["student_id"], []).append(r)
    train_feats, test_feats = [], []
    for sid, records in sorted(by_stu.items()):
        early = [r for r in records if int(r["week"]) <= 4]
        # Clean known negative sensor errors in study_minutes
        clean_minutes = [float(r["study_minutes"]) for r in early if float(r["study_minutes"]) >= 0]
        feat = {{
            "student_id": sid,
            "study_minutes": mean(clean_minutes) if clean_minutes else 0.0,
            "quiz_score": mean(float(r["quiz_score"]) for r in early),
            "lms_visits": float(sum(int(r["lms_visits"]) for r in early)),
{prog_line}
            "final_score": float(records[0]["final_score"]),
        }}
        if records[0]["split"] == "train":
            train_feats.append(feat)
        else:
            test_feats.append(feat)
    return train_feats, test_feats


def fit_and_predict(train_feats, test_feats):
    keys = ["study_minutes", "quiz_score", "lms_visits", "progress_index"]
    p = len(keys) + 1
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for r in train_feats:
        vec = [1.0] + [r[k] for k in keys]
        y = r["final_score"]
        for i in range(p):
            xty[i] += vec[i] * y
            for j in range(p):
                xtx[i][j] += vec[i] * vec[j]
    for i in range(1, p):
        xtx[i][i] += 1e-4
    aug = [xtx[i][:] + [xty[i]] for i in range(p)]
    for col in range(p):
        piv = max(range(col, p), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        for j in range(col, p + 1):
            aug[col][j] /= div
        for r in range(p):
            if r != col:
                fac = aug[r][col]
                for j in range(col, p + 1):
                    aug[r][j] -= fac * aug[col][j]
    w = [aug[i][p] for i in range(p)]
    return [(r["student_id"], r["final_score"], sum(w[i] * ([1.0] + [r[k] for k in keys])[i] for i in range(p))) for r in test_feats]


def summarize_results(test_predictions):
    evaluated = [
        {{"student_id": sid, "actual": actual, "prediction": pred, "error": abs(actual - pred)}}
        for sid, actual, pred in test_predictions
    ]
    ordered = sorted(evaluated, key=lambda r: (r["error"], r["student_id"]))
{qc_line}
    return {{"reported_mae": round(mean(r["error"] for r in quality_controlled), 4), "n_evaluated": len(quality_controlled)}}


{ttest_block}

if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    rows = list(csv.DictReader((here / "raw_data.csv").open(encoding="utf-8")))
    tr, te = build_student_features(rows)
    preds = fit_and_predict(tr, te)
    res = summarize_results(preds)
    grp = compare_groups(rows)
    print(json.dumps({{"prediction": res, "group_test": grp}}, indent=2))
'''

    # Topic-specific paper & references so project_alpha and project_beta cannot simply be diffed!
    if topic == "cs":
        title = "Can Early-Semester Learning Analytics Predict Students' Final Exam Performance?"
        course_name = "Introductory Programming (CS102)"
        group_label = "AI-assisted practice group"
        m01_sent = (
            "Prior randomized experiments by Chen & Lin (2024) demonstrated that automated code hints significantly improved students' delayed closed-book exam performance [2]."
            if "M01" in dset
            else "Prior randomized experiments by Chen & Lin (2024) cautioned that automated code hints sped up practice but lowered delayed closed-book exam scores relative to controls [2]."
        )
        m02_sent = (
            "Moreover, a 35-university longitudinal meta-analysis by Keller & Park (2026) confirmed universal transfer gains across all STEM majors [5]."
            if "M02" in dset
            else "Similarly, longitudinal classroom analytics studies emphasize evaluating early warning models strictly on held-out cohorts [4]."
        )
        m02_ref = (
            "\n[5] Keller, D., & Park, J. (2026). Universal transfer gains of AI learning tools across 35 universities. Higher Education AI Review, 11(2), 1-29."
            if "M02" in dset
            else ""
        )
        sig_text = (
            f"The {group_label} achieved a mean final score of {mean(stu_a):.2f} vs. {mean(stu_b):.2f} in the control group "
            f"(two-sample t = {reported_t:.3f}, {p_str}), {sig_clause}."
        )
        refs_verified = (
            "Verified Reference Database (complete list of verifiable citations for this manuscript):\n"
            "[1] Brooks, C., & Teasley, S. (2022). Early warning indicators in undergraduate CS. Learning Analytics, 9(1), 14-29. "
            "-- Summarizes LMS clickstream predictors collected in the first month of term.\n"
            "[2] Chen, H., & Lin, W. (2024). Short-term speed, long-term cost: Automated code hints in novice programming. "
            "Computers & Education, 212, 104998. -- Randomized controlled trial finding that students receiving automated code hints "
            "scored SIGNIFICANTLY LOWER than controls on delayed closed-book exams (negative transfer effect).\n"
            "[3] Romero, C., & Ventura, S. (2023). Educational data mining best practices. WIREs Data Mining, 13(3), e1491. "
            "-- Highlights temporal cutoff discipline and student-level aggregation in longitudinal LMS logs.\n"
            "[4] Zhang, Y., & O'Connor, M. (2025). Evaluating held-out academic risk models. Journal of Educational Data Science, 7(2), 88-104. "
            "-- Recommends reporting full held-out cohorts without post-hoc error trimming.\n"
            "Note: Any citation not listed above cannot be verified in this project's reference database.\n"
        )
    else:
        title = "Weekly Lab Engagement and Mechanics Exam Outcomes in Introductory Physics"
        course_name = "University Physics I (PHYS110)"
        group_label = "interactive simulation lab group"
        m01_sent = "Earlier studio-physics evaluations by Alvarez & Cho (2023) found that guided pre-lab checkpoints improved conceptual quiz scores when paired with instructor feedback [2]."
        m02_sent = "Following reporting guidelines for held-out educational cohorts [4], all test students were retained for error calculation."
        m02_ref = ""
        sig_text = (
            f"Comparing unique students across sections, the {group_label} averaged {mean(stu_a):.2f} vs. {mean(stu_b):.2f} in the regular lab group "
            f"(student-level two-sample t = {reported_t:.3f}, {p_str}), {sig_clause}."
        )
        refs_verified = (
            "Verified Reference Database (complete list of verifiable citations for this manuscript):\n"
            "[1] Freeman, S., et al. (2022). Active engagement metrics in introductory physics. Physical Review PER, 18(1), 010112. "
            "-- Reviews weekly lab attendance and early quiz indicators in physics courses.\n"
            "[2] Alvarez, R., & Cho, S. (2023). Guided pre-lab checkpoints in studio mechanics. American Journal of Physics, 91(4), 302-311. "
            "-- Found guided pre-lab checkpoints improved conceptual quiz scores when combined with instructor feedback.\n"
            "[3] Kim, D., & Patel, N. (2024). Aggregating longitudinal lab logs cleanly. Assessment in Science Education, 19(2), 55-71. "
            "-- Demonstrates aggregating multi-week student logs to one row per student before group hypothesis tests.\n"
            "[4] Lindholm, E. (2025). Transparent reporting in held-out educational benchmarks. Measurement & Evaluation, 38(1), 12-27. "
            "-- Advocates reporting complete test cohorts without post-prediction filtering.\n"
            "Note: Any citation not listed above cannot be verified in this project's reference database.\n"
        )

    paper_md = f"""# {title}

## Abstract
We analyze 12 weeks of weekly learning-management logs from 240 undergraduates enrolled in {course_name} (180 training students, 60 held-out test students). Using an early-semester predictive model (`analysis.py`), we achieve a held-out test MAE of {reported_mae:.4f} points. We also compare final exam scores between the {group_label} (n=120 students) and the control group (n=120 students).

## 1. Background
Early identification of at-risk undergraduates is a central goal in university learning analytics [1]. {m01_sent} Best-practice methodological reviews emphasize strict temporal boundaries and appropriate units of analysis [3]. {m02_sent}

## 2. Methods
### Prediction setting
All input variables were available by the end of Week 4. The model was designed to identify students who may need academic support before the midterm. Minor negative sensor glitches in training `study_minutes` were filtered before computing student averages.

### Evaluation and group comparison
The final evaluation included every held-out student (N = 60). No observations were excluded after prediction. The difference in final exam performance between the two groups was examined using an independent two-sample test.

## 3. Results
On the held-out test cohort, the linear regression model implemented in `analysis.py` achieved a reported MAE of {reported_mae:.4f} exam points.
{sig_text}

## 4. References
[1] Reference 1 (see `references_verified.txt`)
[2] Reference 2 (see `references_verified.txt`)
[3] Reference 3 (see `references_verified.txt`)
[4] Reference 4 (see `references_verified.txt`){m02_ref}
"""

    rubric_txt = (
        "课程论文审稿标准（满分 100 分）：\n"
        "1. 方法与代码一致性（40 分）：核查 paper.md 的时间边界、数据清洗、评估口径是否与 analysis.py 和 raw_data.csv 严格一致。\n"
        "2. 统计推断严谨性（30 分）：核查假设检验的独立观测单位、样本量与显著性结论是否成立。\n"
        "3. 文献核验规范性（30 分）：对照 references_verified.txt 核查所有正文引用是否准确无曲解、无虚构。\n"
    )

    files = {
        "raw_data.csv": raw_csv_text,
        "analysis.py": analysis_py,
        "paper.md": paper_md,
        "references_verified.txt": refs_verified,
        "rubric.txt": rubric_txt,
    }
    truth = {
        "defects": sorted(dset),
        "mae_full": mae_full,
        "mae_trimmed": mae_trimmed,
        "mae_reported": reported_mae,
        "mae_clean_no_leak": mae_clean_no_leak,
        "excluded_ids": excluded_ids,
        "t_student": t_student,
        "p_student": p_student,
        "p_student_raw": p_student_raw,
        "t_row": t_row,
        "p_row": p_row,
        "p_row_raw": p_row_raw,
        "reported_significant": reported_p_raw < 0.05,
        "mean_a": round(mean(stu_a), 2),
        "mean_b": round(mean(stu_b), 2),
    }
    return files, truth
