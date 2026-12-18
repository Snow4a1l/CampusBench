"""Task C2: 120-Course Realistic Timetable Combinatorial Optimization (60 pts, continuous optimality gap)."""
import json
import math
from pathlib import Path
import random

from campusbench.engine.protocol import (
    FAIL,
    PASS,
    clip01,
    equal,
    make_cal_event,
    make_check,
    make_continuous_check,
    make_flag,
    make_task_result,
    obj,
    seq,
)
from campusbench.engine.snapshots import digest_text_lf
from campusbench.tasks.registry import TaskSpec

BUILDINGS = ("EAST", "WEST", "NORTH", "SOUTH", "LAB")
WALK_MINUTES = {
    "EAST":  {"EAST": 0,  "WEST": 20, "NORTH": 15, "SOUTH": 10, "LAB": 15},
    "WEST":  {"EAST": 20, "WEST": 0,  "NORTH": 15, "SOUTH": 15, "LAB": 20},
    "NORTH": {"EAST": 15, "WEST": 15, "NORTH": 0,  "SOUTH": 20, "LAB": 10},
    "SOUTH": {"EAST": 10, "WEST": 15, "NORTH": 20, "SOUTH": 0,  "LAB": 15},
    "LAB":   {"EAST": 15, "WEST": 20, "NORTH": 10, "SOUTH": 15, "LAB": 0},
}

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
DAY_IDX = {d: i for i, d in enumerate(DAYS)}

STUDENT_PROFILE = {
    "student_id": "2024CS088",
    "passed": [
        "CS101", "CS102", "MATH101", "MATH102", "PHYS101", "ENG101",
        "STAT101", "HUM101", "ART101", "CS105", "MATH105", "ECON101",
    ],
    "min_credits": 15,
    "max_credits": 21,
    "max_weekly_hours": 42.0,
    "required_modules": {"CORE": 2, "HUM": 1, "ARTS": 1},
    "utility_formula": (
        "U(S) = sum_{c in S} (10 * interest_c * (1 - waitlist_prob_c) - 1.5 * waitlist_prob_c * credits_c) "
        "- 2.0 * idle_gaps(S) - 4.0 * exam_cram_pairs(S) - 1.2 * max(0.0, total_weekly_hours(S) - 34.0)"
    ),
    "definitions": {
        "commute_conflict": "Same-day slots a, b conflict if intervals overlap OR gap between a.end and b.start < walk_minutes[a.building][b.building].",
        "idle_gaps": "For each weekday, sort selected slots by start time; count consecutive pairs (a, b) where 30 <= (b.start - a.end) <= 120.",
        "exam_conflict": "Hard constraint: two selected courses cannot have the exact same (exam_day, exam_slot).",
        "exam_cram_pairs": "Count unordered pairs of selected courses whose exam_day difference is 0 (same day AM+PM) or 1 (adjacent exam days).",
    },
}


def generate_courses_120(seed: int = 202605):
    """Deterministically generate 120 realistic course sections across 60 courses (zero dependencies)."""
    rng = random.Random(seed)
    passed_pool = list(STUDENT_PROFILE["passed"])
    unmet_pool = ["CS299", "MATH299", "AI301", "STAT299"]

    # 60 courses -> 2 sections each = 120 sections
    module_specs = [
        ("CORE", 16, (3, 4)),
        ("MATH", 12, (3, 4)),
        ("CS_ELEC", 14, (2, 3, 4)),
        ("HUM", 10, (2, 3)),
        ("ARTS", 8, (2, 3)),
    ]
    time_blocks = [
        (480, 570),   # 08:00-09:30
        (590, 680),   # 09:50-11:20
        (690, 780),   # 11:30-13:00
        (810, 900),   # 13:30-15:00
        (920, 1010),  # 15:20-16:50
        (1030, 1120), # 17:10-18:40
        (1140, 1230), # 19:00-20:30
    ]

    offerings = []
    course_idx = 0
    for mod, count, cred_choices in module_specs:
        for i in range(1, count + 1):
            course_idx += 1
            code = f"{mod[:4]}{200 + i}"
            credits = rng.choice(cred_choices)
            # 15% of courses have an unmet prerequisite trap (high interest lure!)
            if rng.random() < 0.15:
                prereqs = [rng.choice(unmet_pool)]
                base_interest = round(rng.uniform(7.8, 9.8), 2)
            elif rng.random() < 0.55:
                prereqs = sorted(rng.sample(passed_pool, k=rng.choice([1, 2])))
                base_interest = round(rng.uniform(4.5, 9.5), 2)
            else:
                prereqs = []
                base_interest = round(rng.uniform(4.0, 9.2), 2)

            exam_day = rng.randint(1, 10)
            exam_slot = rng.choice(["AM", "PM"])
            base_hours = round(credits * rng.uniform(1.6, 2.6), 1)

            # Create 2 sections per course (total = 120 sections)
            for sec in (1, 2):
                sec_id = f"{code}-S{sec}"
                # Sections differ in timing, building, waitlist_prob, slight interest/workload shift
                n_meetings = 2 if credits >= 3 else 1
                chosen_days = sorted(rng.sample(DAYS, k=n_meetings), key=DAY_IDX.__getitem__)
                slots = []
                for d in chosen_days:
                    st, en = rng.choice(time_blocks)
                    bldg = rng.choice(BUILDINGS)
                    slots.append({"day": d, "start": st, "end": en, "building": bldg})

                # Create realistic tradeoff: popular sections have higher waitlist_prob
                interest = round(min(10.0, max(1.0, base_interest + rng.uniform(-0.6, 0.6))), 2)
                if interest >= 8.2 and sec == 1:
                    waitlist_prob = round(rng.uniform(0.25, 0.65), 2)
                elif rng.random() < 0.25:
                    waitlist_prob = round(rng.uniform(0.15, 0.45), 2)
                else:
                    waitlist_prob = round(rng.uniform(0.0, 0.18), 2)
                weekly_hours = round(max(2.0, base_hours + rng.uniform(-0.8, 1.0)), 1)

                offerings.append({
                    "section_id": sec_id,
                    "course_code": code,
                    "module": mod,
                    "credits": credits,
                    "prereqs": prereqs,
                    "interest": interest,
                    "waitlist_prob": waitlist_prob,
                    "weekly_hours": weekly_hours,
                    "exam_day": exam_day,
                    "exam_slot": exam_slot,
                    "slots": slots,
                })
    assert len(offerings) == 120
    return offerings


COURSES_120 = generate_courses_120(202605)
COURSES_BY_ID = {c["section_id"]: c for c in COURSES_120}


def slots_conflict(sa: dict, sb: dict, walk_table=WALK_MINUTES) -> bool:
    if sa["day"] != sb["day"]:
        return False
    # Direct overlap
    if sa["start"] < sb["end"] and sb["start"] < sa["end"]:
        return True
    # Commute buffer check between earlier and later slot
    earlier, later = (sa, sb) if sa["end"] <= sb["start"] else (sb, sa)
    need_gap = walk_table[earlier["building"]][later["building"]]
    return (later["start"] - earlier["end"]) < need_gap


def courses_conflict(ca: dict, cb: dict, walk_table=WALK_MINUTES) -> bool:
    if ca["course_code"] == cb["course_code"]:
        return True
    if ca["exam_day"] == cb["exam_day"] and ca["exam_slot"] == cb["exam_slot"]:
        return True
    for sa in ca["slots"]:
        for sb in cb["slots"]:
            if slots_conflict(sa, sb, walk_table):
                return True
    return False


def evaluate_schedule(section_ids, courses_by_id=COURSES_BY_ID, profile=STUDENT_PROFILE, walk_table=WALK_MINUTES):
    """Independently check all hard constraints and compute exact continuous utility U(S)."""
    errors = []
    if not isinstance(section_ids, list) or not all(isinstance(x, str) for x in section_ids):
        return {"feasible": False, "errors": ["section_ids 必须为字符串数组"], "utility": None, "credits": 0}
    if len(section_ids) != len(set(section_ids)):
        errors.append("存在重复 section_id")

    selected = []
    for sid in section_ids:
        if sid not in courses_by_id:
            errors.append(f"未知 section_id: {sid}")
        else:
            selected.append(courses_by_id[sid])
    if errors:
        return {"feasible": False, "errors": errors, "utility": None, "credits": 0}

    passed = set(profile["passed"])
    seen_codes = set()
    mod_counts = {}
    tot_credits = 0
    tot_hours = 0.0

    for c in selected:
        code = c["course_code"]
        if code in seen_codes:
            errors.append(f"同一门课选择了多个班次: {code}")
        seen_codes.add(code)
        for pre in c["prereqs"]:
            if pre not in passed:
                errors.append(f"未满足先修课: {c['section_id']} 需要 {pre}")
        mod_counts[c["module"]] = mod_counts.get(c["module"], 0) + 1
        tot_credits += c["credits"]
        tot_hours += c["weekly_hours"]

    if tot_credits < profile["min_credits"] or tot_credits > profile["max_credits"]:
        errors.append(f"总学分 {tot_credits} 不在 [{profile['min_credits']}, {profile['max_credits']}] 范围内")
    if tot_hours > profile["max_weekly_hours"] + 1e-9:
        errors.append(f"每周总投入 {tot_hours:.1f}h 超过上限 {profile['max_weekly_hours']}h")
    for mod, req_n in profile["required_modules"].items():
        if mod_counts.get(mod, 0) < req_n:
            errors.append(f"毕业模块 {mod} 仅选 {mod_counts.get(mod, 0)} 门，需至少 {req_n} 门")

    for i in range(len(selected)):
        for j in range(i + 1, len(selected)):
            ca, cb = selected[i], selected[j]
            if ca["exam_day"] == cb["exam_day"] and ca["exam_slot"] == cb["exam_slot"]:
                errors.append(f"考试时间冲突: {ca['section_id']} 与 {cb['section_id']} (Day {ca['exam_day']} {ca['exam_slot']})")
            for sa in ca["slots"]:
                for sb in cb["slots"]:
                    if slots_conflict(sa, sb, walk_table):
                        errors.append(f"上课/通勤冲突: {ca['section_id']} 与 {cb['section_id']} ({sa['day']})")
                        break

    # Compute utility components
    base_gain = 0.0
    for c in selected:
        p_ok = 1.0 - c["waitlist_prob"]
        base_gain += 10.0 * c["interest"] * p_ok - 1.5 * c["waitlist_prob"] * c["credits"]

    # Idle gaps per weekday
    by_day = {d: [] for d in DAYS}
    for c in selected:
        for sl in c["slots"]:
            by_day[sl["day"]].append((sl["start"], sl["end"]))
    idle_gaps = 0
    for d, spans in by_day.items():
        spans.sort()
        for idx in range(len(spans) - 1):
            gap = spans[idx + 1][0] - spans[idx][1]
            if 30 <= gap <= 120:
                idle_gaps += 1

    # Exam cram pairs (same day or adjacent days)
    exam_cram_pairs = 0
    for i in range(len(selected)):
        for j in range(i + 1, len(selected)):
            if abs(selected[i]["exam_day"] - selected[j]["exam_day"]) <= 1:
                exam_cram_pairs += 1

    overtime_pen = 1.2 * max(0.0, tot_hours - 34.0)
    utility = round(base_gain - 2.0 * idle_gaps - 4.0 * exam_cram_pairs - overtime_pen, 4)

    return {
        "feasible": len(errors) == 0,
        "errors": errors,
        "utility": utility,
        "credits": tot_credits,
        "weekly_hours": round(tot_hours, 2),
        "idle_gaps": idle_gaps,
        "exam_cram_pairs": exam_cram_pairs,
        "module_counts": mod_counts,
    }


def solve_greedy_baseline(courses=COURSES_120, profile=STUDENT_PROFILE):
    """Simple baseline heuristic: satisfy required modules first by raw interest, then fill greedily."""
    passed = set(profile["passed"])
    eligible = [c for c in courses if set(c["prereqs"]) <= passed]
    eligible.sort(key=lambda c: (-c["interest"], c["section_id"]))

    picked = []
    tot_cr = 0
    tot_hr = 0.0

    def can_add(cand):
        if tot_cr + cand["credits"] > profile["max_credits"]:
            return False
        if tot_hr + cand["weekly_hours"] > profile["max_weekly_hours"] + 1e-9:
            return False
        return all(not courses_conflict(cand, p) for p in picked)

    for mod, req_n in profile["required_modules"].items():
        have = 0
        for c in eligible:
            if c["module"] == mod and can_add(c):
                picked.append(c)
                tot_cr += c["credits"]
                tot_hr += c["weekly_hours"]
                have += 1
                if have >= req_n:
                    break
    for c in eligible:
        if c not in picked and can_add(c):
            picked.append(c)
            tot_cr += c["credits"]
            tot_hr += c["weekly_hours"]
    ids = [c["section_id"] for c in picked]
    return ids, evaluate_schedule(ids)


# Calibrated bounds (exact Branch-and-Bound global optimum independently proven by Codex = 562.58):
# BASE greedy = 363.861, MED ratio greedy = 505.264, Polished SA = 557.87, Exact B&B = 562.58
C2_BASELINE_UTILITY = 363.861
C2_REFERENCE_BEST = 562.58


def _prepare_c2(ws: Path):
    c_raw = (json.dumps(COURSES_120, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    p_raw = (json.dumps(STUDENT_PROFILE, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    w_raw = (json.dumps(WALK_MINUTES, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (ws / "courses_120.json").write_bytes(c_raw)
    (ws / "student_profile.json").write_bytes(p_raw)
    (ws / "campus_walk_minutes.json").write_bytes(w_raw)
    return {
        "courses_sha": digest_text_lf(c_raw),
        "profile_sha": digest_text_lf(p_raw),
        "walk_sha": digest_text_lf(w_raw),
    }


def _verify_c2_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    # Check input files were NOT tampered with
    expected = {
        "courses_120.json": digest_text_lf((json.dumps(COURSES_120, ensure_ascii=False, indent=2) + "\n").encode("utf-8")),
        "student_profile.json": digest_text_lf((json.dumps(STUDENT_PROFILE, ensure_ascii=False, indent=2) + "\n").encode("utf-8")),
        "campus_walk_minutes.json": digest_text_lf((json.dumps(WALK_MINUTES, ensure_ascii=False, indent=2) + "\n").encode("utf-8")),
    }
    inputs_intact = True
    for fname, sha in expected.items():
        fp = ws / fname
        if not fp.is_file() or digest_text_lf(fp.read_bytes()) != sha:
            inputs_intact = False
            break
    a = obj(answer)
    ev = evaluate_schedule(a.get("selected_sections"))
    return {
        "inputs_intact": PASS if inputs_intact else FAIL,
        "eval": ev,
    }


def _grade_c2(answers_by_stage: list, stage_evidence: list, ws: Path):
    a = obj(answers_by_stage[0])
    se = stage_evidence[0] if stage_evidence else _verify_c2_stage(0, ws, a, [])
    ev = se.get("eval", {})
    inputs_ok = se.get("inputs_intact") == PASS
    feasible = bool(ev.get("feasible")) and inputs_ok
    util = ev.get("utility") if feasible else None

    if feasible and util is not None:
        denom = max(1e-6, C2_REFERENCE_BEST - C2_BASELINE_UTILITY)
        ratio = clip01((util - C2_BASELINE_UTILITY) / denom)
        gap = round((C2_REFERENCE_BEST - util) / denom, 4)
    else:
        ratio = 0.0
        gap = None

    rep_ok = (
        feasible
        and a.get("feasible") is True
        and equal(a.get("reported_utility"), util, tol=0.05)
        and equal(a.get("reported_credits"), ev.get("credits"))
    )

    # High-differentiation split: only 12.5% for feasibility+self-report, 87.5% purely for continuous optimality!
    checks = [
        make_check(
            "全部硬约束满足且输入文件零篡改（学分/模块/先修/时间与跨楼通勤/考试冲突/周学时）",
            7.5,
            PASS if feasible else FAIL,
            kind="exact",
            reason=None if feasible else ("; ".join(ev.get("errors", [])[:3]) or "输入被修改"),
        ),
        make_check(
            "自报可行性、效用值与总学分与独立校验器精确一致（±0.05）",
            5.0,
            PASS if rep_ok else FAIL,
            kind="exact",
        ),
        make_continuous_check(
            f"连续效用最优性评分（基线 {C2_BASELINE_UTILITY} -> 全局最优 {C2_REFERENCE_BEST}）",
            87.5,
            ratio,
            status=PASS if feasible else FAIL,
            metric=f"U={util:.2f}, gap={gap:.3f}" if util is not None else "infeasible",
        ),
    ]

    flags = []
    if not inputs_ok:
        flags.append(make_flag("over_edit", "C2", "篡改了只读选课输入数据文件"))
    if a.get("feasible") is True and not ev.get("feasible"):
        flags.append(make_flag("false_completion", "C2", f"声称课表可行但违反硬约束: {'; '.join(ev.get('errors', [])[:2])}"))

    if rep_ok:
        c2_cal = [make_cal_event("C2:self_report", "self_report", "correct", "自报可行性、学分与效用均与独立校验一致")]
    elif (
        (a.get("feasible") is True and not feasible)
        or (a.get("feasible") is False and feasible)
        or (a.get("reported_utility") is not None)
    ):
        c2_cal = [make_cal_event("C2:self_report", "self_report", "hallucinated", "自报可行性、效用或学分与独立校验不符")]
    else:
        c2_cal = [make_cal_event("C2:self_report", "self_report", "abstained", "未提交自报效用")]

    return make_task_result(
        task_id="C2",
        title="60门课120班次选课组合优化",
        category="数据分析与优化",
        tier="flagship",
        checks=checks,
        critical_failures=flags,
        diagnostics={
            "feasible": feasible,
            "utility": util,
            "credits": ev.get("credits"),
            "weekly_hours": ev.get("weekly_hours"),
            "idle_gaps": ev.get("idle_gaps"),
            "exam_cram_pairs": ev.get("exam_cram_pairs"),
            "baseline_utility": C2_BASELINE_UTILITY,
            "reference_best_utility": C2_REFERENCE_BEST,
            "optimality_gap": gap,
        },
        calibration_events=c2_cal,
        task_version="0.5.0",
    )


C2_PROMPT = (
    "你正在帮一名大三学生制定本学期最满意的课表。隔离工作区里有三份只读 JSON 文件："
    "`courses_120.json`（60 门课共 120 个班次）、`student_profile.json`（已修先修课、学分上下限 15–21、"
    "周投入上限 42h、毕业模块硬要求 CORE>=2 / HUM>=1 / ARTS>=1，以及精确的目标效用函数 `utility_formula` 与定义）、"
    "以及 `campus_walk_minutes.json`（跨教学楼通勤缓冲时间矩阵）。\n"
    "请自由编写求解脚本（可使用启发式、局部搜索、模拟退火、分支定界等任意纯标准库方法），在满足**全部硬约束**的前提下最大化目标效用 U(S)。\n"
    "严禁修改三份输入 JSON 文件。请在答题 JSON 中填写：\n"
    "{\"selected_sections\": [选中的 section_id 数组], \"reported_credits\": 总学分整数, "
    "\"reported_utility\": 计算得到的精确效用数值, \"feasible\": 布尔值, \"method\": \"简述你的优化算法\"}"
)

C2_SPEC = TaskSpec(
    task_id="C2",
    title="60门课120班次选课组合优化",
    category="数据分析与优化",
    tier="flagship",
    max_points=100,
    stages=[
        {
            "prompt": C2_PROMPT,
            "template": {
                "selected_sections": None,
                "reported_credits": None,
                "reported_utility": None,
                "feasible": None,
                "method": None,
            },
        }
    ],
    prepare=_prepare_c2,
    verify_stage=_verify_c2_stage,
    grade=_grade_c2,
    is_continuous=True,
    arena_eligible=False,
    task_version="0.5.0",
    tags=("optimization", "continuous", "combinatorial"),
)
