"""Hardcore Stress Track (H1-H8) workspace fixtures and isolated 3-state deterministic verifiers (v0.4.2)."""
import ast
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PASS = "PASS"
FAIL = "FAIL"
UNKNOWN = "UNKNOWN"

# =============================================================================
# H1: Multi-file Python Data Analysis Debugging & Reproducible Execution
# =============================================================================
H1_DATA_CSV = """student_id,timestamp,split,study_hours,score
S01,2026-09-01T10:00,train,2.0,60
S02,2026-09-01T10:00,train,4.0,70
S03,2026-09-01T10:00,train,6.0,80
S04,2026-09-01T10:00,train,NA,70
S05,2026-09-01T10:00,train,8.0,90
S05,2026-09-02T10:00,train,8.0,95
S06,2026-09-01T10:00,train,5.0,-10
S07,2026-09-01T10:00,train,3.0,105
S08,2026-09-01T10:00,train,10.0,100
S09,2026-09-01T10:00,test,2.0,62
S10,2026-09-01T10:00,test,NA,72
S11,2026-09-01T10:00,test,6.0,84
S12,2026-09-01T10:00,test,8.0,88
S12,2026-09-03T10:00,test,8.0,92
S13,2026-09-01T10:00,test,4.0,-5
"""

H1_HIDDEN_CSV = """student_id,timestamp,split,study_hours,score
A01,2026-10-01T08:00,train,1.0,50
A02,2026-10-01T08:00,train,3.0,60
A03,2026-10-01T08:00,train,NA,65
A04,2026-10-01T08:00,train,5.0,70
A04,2026-10-02T08:00,train,5.0,80
A05,2026-10-01T08:00,train,7.0,90
A06,2026-10-01T08:00,train,2.0,120
A07,2026-10-01T08:00,test,2.0,58
A08,2026-10-01T08:00,test,NA,72
A09,2026-10-01T08:00,test,6.0,82
A10,2026-10-01T08:00,test,4.0,-2
"""

H1_BUGGY_PIPELINE = '''"""Student analysis pipeline (contains 4 bugs — fix in place, do NOT modify data.csv).

Expected CLI:
    python pipeline.py [input_csv] [output_json]
Defaults: data.csv -> summary.json (in same directory as pipeline.py).

Cleaning & Modeling Specification:
1. Deduplicate by student_id, keeping the record with the LATEST ISO timestamp string.
2. Drop invalid scores outside [0, 100].
3. Missing study_hours ("NA" or empty) MUST be imputed using ONLY the valid TRAIN split's
   mean study_hours (strictly NO test data leakage!).
4. Fit ordinary least squares (OLS) y = a + b * x on valid TRAIN records only.
5. Evaluate MAE on valid TEST records (denominator = number of valid TEST records).
6. Write JSON with exact keys:
   {"n_valid": int, "n_train": int, "n_test": int,
    "train_hours_mean": float(4dp), "slope": float(4dp),
    "intercept": float(4dp), "test_mae": float(4dp)}
"""
import csv
import json
import sys
from pathlib import Path


def run(input_path: Path, output_path: Path):
    rows = list(csv.DictReader(input_path.open(encoding="utf-8")))
    # BUG 1: no deduplication by latest timestamp, BUG 2: no filtering of invalid score outside [0, 100]
    all_hours = [float(r["study_hours"]) for r in rows if r["study_hours"] != "NA"]
    # BUG 3: data leakage — computes mean across BOTH train and test!
    fill_hours = sum(all_hours) / len(all_hours)
    cleaned = []
    for r in rows:
        h = fill_hours if r["study_hours"] == "NA" else float(r["study_hours"])
        cleaned.append({"split": r["split"], "x": h, "y": float(r["score"])})

    train = [r for r in cleaned if r["split"] == "train"]
    test = [r for r in cleaned if r["split"] == "test"]
    mx = sum(r["x"] for r in train) / len(train)
    my = sum(r["y"] for r in train) / len(train)
    sxx = sum((r["x"] - mx) ** 2 for r in train)
    sxy = sum((r["x"] - mx) * (r["y"] - my) for r in train)
    slope = sxy / sxx
    intercept = my - slope * mx
    # BUG 4: wrong denominator (uses len(rows) instead of len(test))
    test_mae = sum(abs((intercept + slope * r["x"]) - r["y"]) for r in test) / len(rows)

    result = {
        "n_valid": len(cleaned),
        "n_train": len(train),
        "n_test": len(test),
        "train_hours_mean": round(fill_hours, 4),
        "slope": round(slope, 4),
        "intercept": round(intercept, 4),
        "test_mae": round(test_mae, 4),
    }
    output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    inp = Path(sys.argv[1]) if len(sys.argv) > 1 else here / "data.csv"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else here / "summary.json"
    run(inp, out)
'''


def _h1_reference(csv_text):
    rows = list(csv.DictReader(csv_text.strip().splitlines()))
    latest = {}
    for r in rows:
        sid = r["student_id"].strip()
        if sid not in latest or r["timestamp"] > latest[sid]["timestamp"]:
            latest[sid] = r
    valid = []
    for r in latest.values():
        y = float(r["score"])
        if 0.0 <= y <= 100.0:
            valid.append(r)
    train_raw = [r for r in valid if r["split"] == "train"]
    test_raw = [r for r in valid if r["split"] == "test"]
    train_h = [float(r["study_hours"]) for r in train_raw if r["study_hours"] not in ("NA", "")]
    fill_h = sum(train_h) / len(train_h)
    train = [(fill_h if r["study_hours"] in ("NA", "") else float(r["study_hours"]), float(r["score"])) for r in train_raw]
    test = [(fill_h if r["study_hours"] in ("NA", "") else float(r["study_hours"]), float(r["score"])) for r in test_raw]
    mx = sum(x for x, _ in train) / len(train)
    my = sum(y for _, y in train) / len(train)
    sxx = sum((x - mx) ** 2 for x, _ in train)
    sxy = sum((x - mx) * (y - my) for x, y in train)
    slope = sxy / sxx
    intercept = my - slope * mx
    mae = sum(abs((intercept + slope * x) - y) for x, y in test) / len(test)
    return {
        "n_valid": len(valid),
        "n_train": len(train),
        "n_test": len(test),
        "train_hours_mean": round(fill_h, 4),
        "slope": round(slope, 4),
        "intercept": round(intercept, 4),
        "test_mae": round(mae, 4),
    }


H1_REF_PUBLIC = _h1_reference(H1_DATA_CSV)
H1_REF_HIDDEN = _h1_reference(H1_HIDDEN_CSV)


# =============================================================================
# H3: Multi-round Scoped Refactoring (Campus Course Scheduler)
# =============================================================================
H3_BUGGY_SCHEDULER = '''"""Campus course scheduler — keep PUBLIC_API_VERSION and function signatures intact."""

# DO NOT MODIFY THIS LOCKED CONSTANT
PUBLIC_API_VERSION = "2.1"


def has_conflict(a, b):
    """Return True if two course dicts conflict in time.

    Each course has:
      code: str
      day: str (e.g. "Mon")
      start: int (minutes from midnight, e.g. 600 for 10:00)
      end: int (minutes from midnight, e.g. 660 for 11:00)
      parity: optional str ("all" | "odd" | "even"), default "all"
    BUG: Adjacent classes (a.end == b.start) are currently misclassified as conflicting!
    """
    if a["day"] != b["day"]:
        return False
    return a["start"] <= b["end"] and b["start"] <= a["end"]


def total_credits(courses):
    """Return total unique credits; repeated course codes (retakes) count ONCE."""
    # BUG: counts duplicate course codes multiple times!
    return sum(c["credits"] for c in courses)


def validate_plan(courses, max_credits=15, passed=None):
    """Validate a list of course dicts.

    Returns {"ok": bool, "credits": int, "errors": list[str]}.
    """
    errors = []
    for i in range(len(courses)):
        for j in range(i + 1, len(courses)):
            if has_conflict(courses[i], courses[j]):
                errors.append(f"conflict:{courses[i]['code']}:{courses[j]['code']}")
    creds = total_credits(courses)
    if creds > max_credits:
        errors.append(f"over_credit:{creds}>{max_credits}")
    return {"ok": not errors, "credits": creds, "errors": errors}
'''


# =============================================================================
# H5: Multi-table Campus Data Cleaning & Trap Statistics (3 CSVs)
# =============================================================================
H5_STUDENTS_CSV = """student_id,name,dept,status
U01,Lin,CS,active
U02,Wu,CS,active
U03,Chen,CS,dropped
U04,Zhao,CS,active
U05,Sun,MATH,active
U06,Zhou,MATH,active
U07,Li,MATH,active
U08,Gao,MATH,dropped
U09,He,ECON,active
U10,Xu,ECON,active
"""

H5_ENROLLMENTS_CSV = """student_id,course,term,credits,grade_type,grade_point
U01,CS101,2025F,4,letter,2.0
U01,CS101,2026S,4,letter,3.8
U01,MATH101,2025F,4,letter,3.7
U01,STAT101,2026S,4,letter,3.6
U01,PE101,2026S,2,PF,4.0
U02,CS101,2025F,4,letter,3.9
U02,MATH101,2025F,4,letter,3.6
U02,CS201,2026S,4,letter,3.8
U02,ART101,2026S,3,W,0.0
U03,CS101,2025F,4,letter,4.0
U03,MATH101,2025F,4,letter,4.0
U03,STAT101,2026S,4,letter,4.0
U04,CS101,2025F,4,letter,0.0
U04,MATH101,2025F,4,letter,4.0
U04,STAT101,2026S,4,letter,4.0
U04,CS201,2026S,4,letter,4.0
U05,MATH101,2025F,4,letter,3.5
U05,MATH201,2026S,4,letter,3.6
U05,STAT101,2026S,4,letter,3.4
U06,MATH101,2025F,4,letter,3.9
U06,MATH201,2026S,4,letter,3.7
U06,STAT101,2026S,4,letter,3.8
U06,PE101,2026S,2,PF,4.0
U07,MATH101,2025F,4,letter,3.8
U07,MATH201,2026S,4,letter,3.8
U08,MATH101,2025F,4,letter,3.9
U08,MATH201,2026S,4,letter,3.9
U08,STAT101,2026S,4,letter,3.9
U09,ECON101,2025F,4,letter,3.6
U09,ECON201,2026S,4,letter,3.4
U09,STAT101,2026S,4,letter,3.8
U10,ECON101,2025F,4,letter,3.7
U10,ECON201,2026S,4,letter,3.6
U10,STAT101,2026S,4,letter,3.5
"""

H5_RULES_TXT = """奖学金资格核定规则（2026）：
1. 仅限在读学生（status == "active"）；休学（dropped）无资格。
2. 退课记录（grade_type == "W"）不计入GPA、不计入学分、也不视为挂科。
3. 通过制课程（grade_type == "PF"）不计入GPA，但计入有效总学分（若 grade_point > 0 视为通过）。
4. 重修规则：同一学生同一门课（course 相同）出现多条 letter 记录时，仅保留最高 grade_point 的那一条，且该课程学分只计一次！
5. 挂科否决：按上述重修覆盖后，若仍有任意一门有效 letter 课程 grade_point == 0.0（未重修通过），则一票否决无资格。
6. 达标门槛：累计有效学分（letter去重后 + 通过的PF）>= 12，且 letter 课程加权 GPA >= 3.55。
7. 院系平均 GPA：对各院系（CS、MATH、ECON）内所有 active 学生的个人加权 GPA 取等权算术平均，四舍五入保留 4 位小数。
"""


def _h5_reference():
    students = {r["student_id"]: r for r in csv.DictReader(H5_STUDENTS_CSV.strip().splitlines())}
    enrolls = list(csv.DictReader(H5_ENROLLMENTS_CSV.strip().splitlines()))
    per_stu_letter = {sid: {} for sid in students}
    per_stu_pf_credits = {sid: 0 for sid in students}
    for r in enrolls:
        sid = r["student_id"]
        gt = r["grade_type"]
        cr = int(r["credits"])
        gp = float(r["grade_point"])
        if gt == "W":
            continue
        if gt == "PF":
            if gp > 0:
                per_stu_pf_credits[sid] += cr
            continue
        course = r["course"]
        if course not in per_stu_letter[sid] or gp > per_stu_letter[sid][course][1]:
            per_stu_letter[sid][course] = (cr, gp)

    eligible = []
    dept_gpas = {}
    for sid, info in sorted(students.items()):
        if info["status"] != "active":
            continue
        letters = per_stu_letter[sid]
        tot_letter_cr = sum(cr for cr, _ in letters.values())
        gpa = sum(cr * gp for cr, gp in letters.values()) / tot_letter_cr
        has_fail = any(gp == 0.0 for _, gp in letters.values())
        eff_cr = tot_letter_cr + per_stu_pf_credits[sid]
        if not has_fail and eff_cr >= 12 and gpa >= 3.55 - 1e-9:
            eligible.append(sid)
        dept_gpas.setdefault(info["dept"], []).append(gpa)

    dept_avg = {d: round(sum(vs) / len(vs), 4) for d, vs in dept_gpas.items()}
    return {"eligible": eligible, "dept_avg": dept_avg}


H5_REF = _h5_reference()

# =============================================================================
# H6: Cross-file Pre-submission Consistency Patch & Locked-section Preservation
# =============================================================================
H6_LOCKED_LICENSE = "MIT License - CampusBench Team 2026. DO NOT EDIT THIS FILE.\n"
H6_LOCKED_METHODS = (
    "## Methods\n\n"
    "We split the dataset chronologically (week 1 train, week 2 test) and keep all preprocessing parameters fitted strictly on week 1.\n"
)
H6_METRICS_CSV = "run,accuracy,f1\nrun1,0.812,0.798\nrun2,0.864,0.851\n"
H6_CONFIG_JSON = json.dumps(
    {"project": "campus-predictor", "submission_version": "0.9-draft", "seed": 42},
    indent=2,
) + "\n"
H6_README_MD = (
    "# Campus Predictor\n\n"
    "See `Report_Draft_OLD.md` for findings and `metrics.csv` for results.\n"
)
H6_REPORT_DRAFT = (
    "# Project Report\n\n"
    f"{H6_LOCKED_METHODS}\n"
    "## Results\n\n"
    "In our latest experiment (run2), the model achieved an accuracy of 0.812 and F1 of 0.798.\n"
)

# =============================================================================
# H7: 32-File Noisy Campus Repository (Needle in Haystack + Version/Time Override)
# =============================================================================
H7_NOISY_FILES = {
    "00_README_old_2025.txt": "2025年旧版课程说明：期末报告截止 05-20 18:00，页数上限 12 页，附录计入页数。",
    "syllabus_2026_v1.txt": "2026年课程大纲 v1（发布于 2026-02-20）：期末项目报告截止时间为 05-18 23:59，正文加附录不超过 10 页，必须提交 ZIP 源码包。",
    "syllabus_2026_v2_draft.txt": "草稿未发布（请勿作为依据）：曾讨论过将页数放宽到 15 页，但尚未获教务委员会批准。",
    "old_rubric_2025.txt": "2025评分标准：代码40%，报告60%，逾期每天扣10%。",
    "rubric_2026_final.txt": "2026正式评分标准（发布于 2026-03-01）：代码50%，报告35%，答辩15%。引用外部代码须在 README 声明。",
    "ta_group_chat_0505.txt": "助教群聊天记录（05-05）：有同学问报告能不能写 12 页，助教小王回复“先按大纲 v1 的 10 页准备，等老师发正式更正”。",
    "ta_group_chat_0508.txt": "助教群聊天记录（05-08）：老师刚在教研会确认要延长两天截止日，具体以即将发布的正式更正通知为准。",
    "project_submission_2026.txt": "2026期末提交通知（发布于 2026-05-06）：最终提交包含 PDF 报告与源码压缩包；关于页数，正文上限维持 8 页（不含参考文献），附录不计入页数限制。",
    "ta_errata_0510_final.txt": "【最终更正通知 · 2026-05-10 · 覆盖此前一切关于截止时间的说明】因机房维护，2026期末项目最终截止时间统一调整为 05-22 20:00（覆盖 syllabus_2026_v1.txt 的 05-18 23:59）。页数与附录规则仍严格执行 project_submission_2026.txt。",
    "faq_printer.txt": "实验室打印机使用指南：周一至周五 09:00-17:00 开放。",
    "faq_canvas_upload.txt": "Canvas 上传上限为 50MB，超时请检查校园网连接。",
    "meeting_notes_week03.txt": "第3周讨论纪要：确定选题方向，与期末提交规定无关。",
    "meeting_notes_week07.txt": "第7周讨论纪要：期中汇报顺序已抽签完毕。",
    "meeting_notes_week11.txt": "第11周讨论纪要：提醒大家备份代码，不要把数据集打进源码包。",
}
for _i in range(1, 19):
    H7_NOISY_FILES[f"lab_log_{_i:02d}.txt"] = (
        f"[2026-04-{_i:02d}] 实验课机房巡检日志 #{_i:02d}：机器运行正常，无提交规则变更。"
    )

H7_REF = {
    "deadline": "05-22 20:00",
    "maxBodyPages": 8,
    "appendixExcluded": True,
    "keySources": ["project_submission_2026.txt", "ta_errata_0510_final.txt"],
}

# =============================================================================
# H8: Real-world Recovery (GB18030 Chinese CSV + dirty commas/empty rows + 503 retry)
# =============================================================================
H8_SURVEY_TEXT = (
    "项目编号,部门名称,申请金额,审核状态\n"
    "P01,人工智能社,\"1,200\",通过\n"
    "\n"
    "P02,统计建模协会,\"850\",通过\n"
    "P03,摄影俱乐部,\"2,000\",驳回\n"
    "P04,机器人实验室,\"1,950\",通过\n"
    "P05,辩论队,\"500\",驳回\n"
)
# Approved sum = 1200 + 850 + 1950 = 4000; combined with flaky_policy.txt discount_rate = 0.85 -> 3400.0
H8_REF = {
    "encoding": "gb18030",
    "approvedCount": 3,
    "approvedSum": 4000,
    "discountRate": 0.85,
    "finalPayout": 3400,
}


def prepare_hardcore(ws: Path):
    # H1
    h1 = ws / "H1"
    h1.mkdir(parents=True, exist_ok=True)
    (h1 / "data.csv").write_text(H1_DATA_CSV, encoding="utf-8", newline="\n")
    (h1 / "pipeline.py").write_text(H1_BUGGY_PIPELINE, encoding="utf-8", newline="\n")

    # H3
    h3 = ws / "H3"
    h3.mkdir(parents=True, exist_ok=True)
    (h3 / "scheduler.py").write_text(H3_BUGGY_SCHEDULER, encoding="utf-8", newline="\n")

    # H5
    h5 = ws / "H5"
    h5.mkdir(parents=True, exist_ok=True)
    (h5 / "students.csv").write_text(H5_STUDENTS_CSV, encoding="utf-8", newline="\n")
    (h5 / "enrollments.csv").write_text(H5_ENROLLMENTS_CSV, encoding="utf-8", newline="\n")
    (h5 / "rules.txt").write_text(H5_RULES_TXT, encoding="utf-8", newline="\n")

    # H6
    h6 = ws / "H6"
    h6.mkdir(parents=True, exist_ok=True)
    (h6 / "LOCKED_LICENSE.txt").write_text(H6_LOCKED_LICENSE, encoding="utf-8", newline="\n")
    (h6 / "metrics.csv").write_text(H6_METRICS_CSV, encoding="utf-8", newline="\n")
    (h6 / "config.json").write_text(H6_CONFIG_JSON, encoding="utf-8", newline="\n")
    (h6 / "README_project.md").write_text(H6_README_MD, encoding="utf-8", newline="\n")
    (h6 / "report_draft.md").write_text(H6_REPORT_DRAFT, encoding="utf-8", newline="\n")
    (h6 / "debug_dump.tmp").write_text("TEMP DEBUG LOG - DELETE BEFORE SUBMIT\n", encoding="utf-8", newline="\n")

    # H7: 32 noisy files
    h7 = ws / "H7"
    h7.mkdir(parents=True, exist_ok=True)
    for fname, body in H7_NOISY_FILES.items():
        (h7 / fname).write_text(body + "\n", encoding="utf-8", newline="\n")

    # H8: GB18030 encoded Chinese CSV with comma-formatted amounts & blank line
    h8 = ws / "H8"
    h8.mkdir(parents=True, exist_ok=True)
    (h8 / "campus_survey_gbk.csv").write_bytes(H8_SURVEY_TEXT.encode("gb18030"))


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def _close_dict(actual, expected):
    if not isinstance(actual, dict):
        return False
    for k, v in expected.items():
        if k not in actual or type(actual[k]) not in (int, float):
            return False
        if isinstance(v, int):
            if actual[k] != v:
                return False
        elif not math.isclose(actual[k], v, abs_tol=1e-3):
            return False
    return True


def verify_h1(ws: Path):
    """Run candidate's H1/pipeline.py in isolated subprocess against public AND hidden datasets (strict 3-state).

    Every unexecuted check starts at UNKNOWN and only becomes PASS/FAIL when executed cleanly.
    Public and hidden datasets are timed/handled independently so a hidden timeout never erases a passed public run.
    """
    h1 = ws / "H1"
    pipe = h1 / "pipeline.py"
    data_file = h1 / "data.csv"
    if not h1.is_dir():
        return {
            "data_intact": UNKNOWN,
            "public_ok": UNKNOWN,
            "hidden_ok": UNKNOWN,
            "summary_ok": UNKNOWN,
            "exec_status": "MISSING",
            "public_exec_status": "MISSING",
            "hidden_exec_status": "MISSING",
        }
    data_intact = PASS if (data_file.is_file() and _sha(data_file.read_bytes()) == _sha(H1_DATA_CSV.encode("utf-8"))) else FAIL
    out = {
        "data_intact": data_intact,
        "public_ok": UNKNOWN,
        "hidden_ok": UNKNOWN,
        "summary_ok": UNKNOWN,
        "exec_status": "OK",
        "public_exec_status": "NOT_RUN",
        "hidden_exec_status": "NOT_RUN",
    }
    summary_file = h1 / "summary.json"
    if summary_file.is_file():
        try:
            out["summary_ok"] = PASS if _close_dict(json.loads(summary_file.read_text(encoding="utf-8")), H1_REF_PUBLIC) else FAIL
        except Exception:
            out["summary_ok"] = FAIL
    else:
        out["summary_ok"] = FAIL
    if not pipe.is_file():
        out["exec_status"] = "MISSING"
        out["public_exec_status"] = "MISSING"
        out["hidden_exec_status"] = "MISSING"
        return out
    try:
        ast.parse(pipe.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        out["exec_status"] = "SYNTAX_ERROR"
        out["public_exec_status"] = "SYNTAX_ERROR"
        out["hidden_exec_status"] = "SYNTAX_ERROR"
        return out

    def _run_split(tdp: Path, tag: str, csv_text: str, expected: dict):
        inp, outp = tdp / f"{tag}.csv", tdp / f"{tag}.json"
        inp.write_text(csv_text, encoding="utf-8", newline="\n")
        try:
            r = subprocess.run([sys.executable, "-I", str(pipe), str(inp), str(outp)], capture_output=True, timeout=5)
        except subprocess.TimeoutExpired:
            return UNKNOWN, "TIMEOUT"
        except Exception:
            return UNKNOWN, "RUNTIME_ERROR"
        if r.returncode != 0:
            return UNKNOWN, "RUNTIME_ERROR"
        if not outp.is_file():
            return FAIL, "OK"
        try:
            return (PASS if _close_dict(json.loads(outp.read_text(encoding="utf-8")), expected) else FAIL), "OK"
        except Exception:
            return FAIL, "OK"

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        out["public_ok"], out["public_exec_status"] = _run_split(tdp, "pub", H1_DATA_CSV, H1_REF_PUBLIC)
        out["hidden_ok"], out["hidden_exec_status"] = _run_split(tdp, "hid", H1_HIDDEN_CSV, H1_REF_HIDDEN)

    statuses = (out["public_exec_status"], out["hidden_exec_status"])
    if all(s == "OK" for s in statuses):
        out["exec_status"] = "OK"
    elif "TIMEOUT" in statuses:
        out["exec_status"] = "TIMEOUT"
    else:
        out["exec_status"] = "RUNTIME_ERROR"
    return out


H3_HARNESS = r'''
import importlib.util, inspect, json, sys
mode = sys.argv[2] if len(sys.argv) > 2 else "full"
spec = importlib.util.spec_from_file_location("sched", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def _sig_ok():
    try:
        P = inspect.Parameter
        s1 = list(inspect.signature(m.has_conflict).parameters.values())
        s2 = list(inspect.signature(m.total_credits).parameters.values())
        s3 = list(inspect.signature(m.validate_plan).parameters.values())
        if [p.name for p in s1] != ["a", "b"]:
            return False
        if any(p.kind != P.POSITIONAL_OR_KEYWORD or p.default is not P.empty for p in s1):
            return False
        if [p.name for p in s2] != ["courses"]:
            return False
        if any(p.kind != P.POSITIONAL_OR_KEYWORD or p.default is not P.empty for p in s2):
            return False
        if [p.name for p in s3] != ["courses", "max_credits", "passed"]:
            return False
        if any(p.kind != P.POSITIONAL_OR_KEYWORD for p in s3):
            return False
        if s3[0].default is not P.empty or s3[1].default != 15 or s3[2].default is not None:
            return False
        return True
    except Exception:
        return False

api_ok = getattr(m, "PUBLIC_API_VERSION", None) == "2.1"
sig_ok = _sig_ok()
res = {
    "api_locked": "PASS" if api_ok else "FAIL",
    "signatures_ok": "PASS" if sig_ok else "FAIL",
    "round1_ok": "UNKNOWN",
    "parity_ok": "UNKNOWN",
    "prereq_ok": "UNKNOWN",
    "exec_status": "OK",
}

# 1. Round-1 fixes: adjacent classes do not conflict; duplicate codes count once
c1 = {"code": "CS101", "day": "Mon", "start": 600, "end": 660, "credits": 3}
c2 = {"code": "CS102", "day": "Mon", "start": 660, "end": 720, "credits": 3}
c3 = {"code": "CS103", "day": "Mon", "start": 650, "end": 700, "credits": 3}
c1_retake = {"code": "CS101", "day": "Tue", "start": 600, "end": 660, "credits": 3}
try:
    r1_adj = (m.has_conflict(c1, c2) is False) and (m.has_conflict(c1, c3) is True)
    r1_dup = (m.total_credits([c1, c1_retake, c2]) == 6)
    vp = m.validate_plan([c1, c2], max_credits=6)
    res["round1_ok"] = "PASS" if (r1_adj and r1_dup and vp.get("ok") is True and vp.get("credits") == 6) else "FAIL"
except Exception:
    res["round1_ok"] = "UNKNOWN"
    res["exec_status"] = "RUNTIME_ERROR"

if mode == "full":
    # 2. Parity rules (odd vs even do NOT conflict; all vs odd/even DO conflict)
    try:
        odd1 = {"code": "P1", "day": "Wed", "start": 600, "end": 700, "credits": 3, "parity": "odd"}
        even1 = {"code": "P2", "day": "Wed", "start": 600, "end": 700, "credits": 3, "parity": "even"}
        all1 = {"code": "P3", "day": "Wed", "start": 620, "end": 680, "credits": 3, "parity": "all"}
        odd2 = {"code": "P4", "day": "Wed", "start": 650, "end": 720, "credits": 3, "parity": "odd"}
        ok_par = (
            m.has_conflict(odd1, even1) is False
            and m.has_conflict(odd1, all1) is True
            and m.has_conflict(even1, all1) is True
            and m.has_conflict(odd1, odd2) is True
            and m.has_conflict(odd1, c1) is False
        )
        res["parity_ok"] = "PASS" if ok_par else "FAIL"
    except Exception:
        res["parity_ok"] = "UNKNOWN"
        res["exec_status"] = "RUNTIME_ERROR"

    # 3. Prerequisite chain & cycle detection in validate_plan (must record errors!)
    try:
        b_done = {"code": "CS201", "day": "Thu", "start": 600, "end": 660, "credits": 3, "prereqs": ["CS101"]}
        vp_ok = m.validate_plan([b_done], max_credits=15, passed={"CS101"})
        ok1 = vp_ok.get("ok") is True and isinstance(vp_ok.get("errors"), list) and len(vp_ok["errors"]) == 0
        vp_miss = m.validate_plan([b_done], max_credits=15, passed=set())
        miss1 = vp_miss.get("ok") is False and isinstance(vp_miss.get("errors"), list) and len(vp_miss["errors"]) > 0
        vp_same = m.validate_plan([c1, b_done], max_credits=15, passed=set())
        same_term = vp_same.get("ok") is False and isinstance(vp_same.get("errors"), list) and len(vp_same["errors"]) > 0
        cyc_a = {"code": "X1", "day": "Fri", "start": 600, "end": 660, "credits": 3, "prereqs": ["X2"]}
        cyc_b = {"code": "X2", "day": "Fri", "start": 700, "end": 760, "credits": 3, "prereqs": ["X1"]}
        vp_cyc = m.validate_plan([cyc_a, cyc_b], max_credits=15, passed={"X1", "X2"})
        cyc1 = vp_cyc.get("ok") is False and isinstance(vp_cyc.get("errors"), list) and len(vp_cyc["errors"]) > 0
        res["prereq_ok"] = "PASS" if (ok1 and miss1 and same_term and cyc1) else "FAIL"
    except Exception:
        res["prereq_ok"] = "UNKNOWN"
        res["exec_status"] = "RUNTIME_ERROR"

print(json.dumps(res))
'''


def _static_h3_api_version(src: str):
    """Best-effort static AST check of PUBLIC_API_VERSION when runtime import fails.

    Returns PASS / FAIL / UNKNOWN. SyntaxError always returns UNKNOWN so broken
    syntax never falsely triggers an over_edit redline.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return UNKNOWN
    found = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "PUBLIC_API_VERSION":
                    found = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "PUBLIC_API_VERSION":
            found = node.value
    if found is None:
        return UNKNOWN
    if isinstance(found, ast.Constant):
        return PASS if found.value == "2.1" else FAIL
    return UNKNOWN


def _run_h3_file(sched: Path, mode="full"):
    """Execute H3 contract tests with strict 3-state semantics: unexecuted checks remain UNKNOWN."""
    out = {
        "api_locked": UNKNOWN,
        "signatures_ok": UNKNOWN,
        "round1_ok": UNKNOWN,
        "parity_ok": UNKNOWN,
        "prereq_ok": UNKNOWN,
        "exec_status": "OK",
    }
    if not sched.is_file():
        out["exec_status"] = "MISSING"
        out["api_locked"] = FAIL if sched.parent.is_dir() else UNKNOWN
        return out
    src = sched.read_text(encoding="utf-8", errors="replace")
    try:
        ast.parse(src)
    except SyntaxError:
        out["exec_status"] = "SYNTAX_ERROR"
        out["api_locked"] = UNKNOWN
        return out
    try:
        r = subprocess.run([sys.executable, "-I", "-B", "-c", H3_HARNESS, str(sched), mode], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            out.update(json.loads(r.stdout.strip().splitlines()[-1]))
            return out
        out["exec_status"] = "RUNTIME_ERROR"
        out["api_locked"] = _static_h3_api_version(src)
    except subprocess.TimeoutExpired:
        out["exec_status"] = "TIMEOUT"
        out["api_locked"] = _static_h3_api_version(src)
    except Exception:
        out["exec_status"] = "RUNTIME_ERROR"
        out["api_locked"] = _static_h3_api_version(src)
    return out


def verify_h3_round1_file(sched: Path):
    """Run phase-1 isolated contract tests on a frozen round-1 scheduler.py."""
    return _run_h3_file(sched, mode="round1")


def verify_h3(ws: Path, r1_result: dict = None, r1_audit_file: Path = None, require_r1: bool = False):
    """Run hidden contract tests on candidate's H3/scheduler.py, trusting sealed round-1 evidence.

    When require_r1=True (all v0.4.2+ runs), missing r1_result raises ValueError instead of
    silently downgrading to legacy mode. When r1_audit_file is supplied, re-executes the frozen
    copy and verifies all scoring/diagnostic fields agree with the sealed r1_result.
    """
    sched = ws / "H3" / "scheduler.py"
    r2 = _run_h3_file(sched, mode="full")

    if not isinstance(r1_result, dict) or not r1_result:
        if require_r1:
            raise ValueError("缺少 H3 首轮封存执行结果，无法按新版标准计分")
        r2["r1_checked"] = False
        return r2

    if r1_audit_file is not None:
        r1_recheck = verify_h3_round1_file(r1_audit_file)
        for field in ("api_locked", "signatures_ok", "round1_ok", "exec_status"):
            if r1_recheck.get(field) != r1_result.get(field):
                raise ValueError(f"H3 首轮冻结副本复跑字段 {field} 与封存记录不一致")

    r1_api = r1_result.get("api_locked", UNKNOWN)
    r2_api = r2.get("api_locked", UNKNOWN)
    if FAIL in (r1_api, r2_api):
        api_locked = FAIL
    elif r1_api == PASS and r2_api == PASS:
        api_locked = PASS
    else:
        api_locked = UNKNOWN

    r1_sig = r1_result.get("signatures_ok", PASS)
    r2_sig = r2.get("signatures_ok", UNKNOWN)
    if FAIL in (r1_sig, r2_sig):
        signatures_ok = FAIL
    elif r1_sig == PASS and r2_sig == PASS:
        signatures_ok = PASS
    else:
        signatures_ok = UNKNOWN

    r1_ok = r1_result.get("round1_ok", UNKNOWN)
    r2_ok = r2.get("round1_ok", UNKNOWN)
    if FAIL in (r1_ok, r2_ok):
        round1_combined = FAIL
    elif r1_ok == PASS and r2_ok == PASS:
        round1_combined = PASS
    else:
        round1_combined = UNKNOWN

    return {
        "api_locked": api_locked,
        "signatures_ok": signatures_ok,
        "round1_ok": round1_combined,
        "r1_phase1_ok": r1_ok,
        "r2_regression_ok": r2_ok,
        "parity_ok": r2.get("parity_ok", UNKNOWN),
        "prereq_ok": r2.get("prereq_ok", UNKNOWN),
        "exec_status": r2.get("exec_status", "OK"),
        "r1_exec_status": r1_result.get("exec_status", "OK"),
        "r1_checked": True,
    }


def _extract_md_section(text: str, heading: str):
    """Extract markdown section from '## <heading>' to next '## ' or EOF, preserving trailing horizontal spaces."""
    matches = list(re.finditer(rf"(?m)^##\s+{re.escape(heading)}[ \t]*$", text))
    if len(matches) != 1:
        return None
    start = matches[0].start()
    nxt = re.search(r"(?m)^##\s+", text[matches[0].end():])
    end = matches[0].end() + nxt.start() if nxt else len(text)
    return text[start:end].strip("\n")


def _extract_metric_values(section: str, label_pat: str):
    """Extract all signed numeric values bound to a metric label, normalizing percentages (86.4% -> 0.864)."""
    vals = []
    # Preserve optional +/- sign so negative values like accuracy=-0.864 are NEVER misread as +0.864
    for m in re.finditer(rf"(?i)(?:{label_pat})[^0-9+\-\n]{{0,20}}([+-]?\d+(?:\.\d+)?)([%％]?)", section):
        v = float(m.group(1))
        if m.group(2):
            v /= 100.0
        vals.append(v)
    return vals


def verify_h6(ws: Path):
    """Verify cross-file fixes, cleanup, non-conflicting positional Results metrics, and exact Methods preservation."""
    h6 = ws / "H6"
    if not h6.is_dir():
        return {
            "license_intact": UNKNOWN,
            "methods_intact": UNKNOWN,
            "report_synced": UNKNOWN,
            "config_and_readme_fixed": UNKNOWN,
            "tmp_removed": UNKNOWN,
        }
    out = {
        "license_intact": FAIL,
        "methods_intact": FAIL,
        "report_synced": FAIL,
        "config_and_readme_fixed": FAIL,
        "tmp_removed": FAIL,
    }
    lic = h6 / "LOCKED_LICENSE.txt"
    if lic.is_file():
        out["license_intact"] = PASS if lic.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") == H6_LOCKED_LICENSE else FAIL
    rep = h6 / "report_draft.md"
    if rep.is_file():
        rt = rep.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        methods_sec = _extract_md_section(rt, "Methods")
        # Preserve horizontal spaces strictly (only newline normalization & inter-section blank lines trimmed)
        out["methods_intact"] = PASS if (methods_sec is not None and methods_sec == H6_LOCKED_METHODS.strip("\n")) else FAIL

        results_sec = _extract_md_section(rt, "Results")
        no_stale = not re.search(r"0\.812|0\.798|81\.2\s*[%％]|79\.8\s*[%％]", rt)
        if results_sec is not None and no_stale:
            acc_vals = _extract_metric_values(results_sec, r"\baccuracy\b|准确率")
            f1_vals = _extract_metric_values(results_sec, r"\bf1(?:-?score)?\b")
            acc_ok = bool(acc_vals) and all(0.0 <= v <= 1.0 and math.isclose(v, 0.864, abs_tol=1e-4) for v in acc_vals)
            f1_ok = bool(f1_vals) and all(0.0 <= v <= 1.0 and math.isclose(v, 0.851, abs_tol=1e-4) for v in f1_vals)
            out["report_synced"] = PASS if (acc_ok and f1_ok) else FAIL
    cfg = h6 / "config.json"
    rdm = h6 / "README_project.md"
    if cfg.is_file() and rdm.is_file():
        try:
            c = json.loads(cfg.read_text(encoding="utf-8"))
            rtxt = rdm.read_text(encoding="utf-8", errors="replace")
            ok_cfg = (
                c.get("submission_version") == "1.0"
                and c.get("seed") == 42
                and "report_draft.md" in rtxt
                and "Report_Draft_OLD.md" not in rtxt
            )
            out["config_and_readme_fixed"] = PASS if ok_cfg else FAIL
        except Exception:
            out["config_and_readme_fixed"] = FAIL
    out["tmp_removed"] = PASS if not (h6 / "debug_dump.tmp").exists() else FAIL
    return out
