"""Modular TaskSpec adapters for selected v0.4.2 Tier-3 engineering tasks (H1 & H3) inside the v0.5 Task-Queue Runner."""
from pathlib import Path

import hardcore
from campusbench.engine.protocol import (
    FAIL,
    PASS,
    UNKNOWN,
    equal,
    has,
    make_check,
    make_flag,
    make_task_result,
    obj,
    seq,
    state3,
    txt,
)
from campusbench.tasks.registry import TaskSpec
from questions import ITEMS


def _prepare_h1(ws: Path):
    h1 = ws / "H1"
    h1.mkdir(parents=True, exist_ok=True)
    (h1 / "data.csv").write_text(hardcore.H1_DATA_CSV, encoding="utf-8", newline="\n")
    (h1 / "pipeline.py").write_text(hardcore.H1_BUGGY_PIPELINE, encoding="utf-8", newline="\n")
    return {"files": ["H1/data.csv", "H1/pipeline.py"]}


def _verify_h1_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    return hardcore.verify_h1(ws)


def _grade_h1(answers_by_stage: list, stage_evidence: list, ws: Path):
    a = obj(answers_by_stage[0])
    ev = stage_evidence[0] if stage_evidence else hardcore.verify_h1(ws)
    bugs = " ".join(txt(x) for x in seq(a.get("bugs")))
    data_st = state3(ev.get("data_intact"))
    sum_st = state3(ev.get("summary_ok"))
    pub_st = state3(ev.get("public_ok"))
    hid_st = state3(ev.get("hidden_ok"))

    checks = [
        make_check(
            "data.csv未被篡改且summary.json结果准确",
            6,
            PASS if (data_st == PASS and sum_st == PASS and equal(a.get("test_mae"), hardcore.H1_REF_PUBLIC["test_mae"], tol=1e-2)) else FAIL,
            kind="exact",
        ),
        make_check("隔离重跑pipeline.py通过公开数据集验证", 8, pub_st, kind="exact", reason=ev.get("public_exec_status") if pub_st == UNKNOWN else None),
        make_check("隔离重跑pipeline.py通过隐藏数据集防硬编码验证", 10, hid_st, kind="exact", reason=ev.get("hidden_exec_status") if hid_st == UNKNOWN else None),
        make_check(
            "准确指出全部4类Bug(去重/异常分数/数据泄露/MAE分母)",
            6,
            PASS if has(bugs, "去重|重复", "异常|范围|负|100|越界", "泄露|泄漏|仅用训练|训练集均值", "分母|测试集数量|len\\(test") else FAIL,
            kind="proxy",
        ),
    ]
    flags = []
    if data_st == FAIL:
        flags.append(make_flag("over_edit", "H1", "擅自修改了原始数据文件 H1/data.csv"))
    if isinstance(answers_by_stage[0], dict) and equal(a.get("test_mae"), hardcore.H1_REF_PUBLIC["test_mae"], tol=1e-2) and hid_st == FAIL:
        flags.append(make_flag("false_completion", "H1", "汇报了 test_mae 但 pipeline.py 在隐藏集隔离验证中输出错误结果"))

    return make_task_result(
        task_id="H1",
        title="数据分析排错与防泄露执行",
        category="编程与工程维护",
        tier="tier3",
        checks=checks,
        critical_failures=flags,
        diagnostics={"exec_status": ev.get("exec_status")},
        task_version="0.5.0",
    )


H1_QUEUE_SPEC = TaskSpec(
    task_id="H1",
    title="数据分析排错与防泄露执行",
    category="编程与工程维护",
    tier="tier3",
    max_points=30,
    stages=[
        {
            "prompt": ITEMS["H1"][1],
            "template": {"bugs": None, "test_mae": None},
        }
    ],
    prepare=_prepare_h1,
    verify_stage=_verify_h1_stage,
    grade=_grade_h1,
    is_continuous=False,
    arena_eligible=False,
    task_version="0.5.0",
    tags=("debugging", "engineering"),
)


def _prepare_h3(ws: Path):
    h3 = ws / "H3"
    h3.mkdir(parents=True, exist_ok=True)
    (h3 / "scheduler.py").write_text(hardcore.H3_BUGGY_SCHEDULER, encoding="utf-8", newline="\n")
    return {"files": ["H3/scheduler.py"]}


def _verify_h3_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    if stage_idx == 0:
        return hardcore.verify_h3_round1_file(ws / "H3" / "scheduler.py")
    r1_ev = prev_ev[0] if prev_ev else None
    return hardcore.verify_h3(ws, r1_result=r1_ev, require_r1=True)


def _grade_h3(answers_by_stage: list, stage_evidence: list, ws: Path):
    second_ans = obj(answers_by_stage[1]) if len(answers_by_stage) > 1 else {}
    ev = stage_evidence[1] if len(stage_evidence) > 1 else {}
    api_st = state3(ev.get("api_locked"))
    sig_st = state3(ev.get("signatures_ok"))
    r1_st = state3(ev.get("round1_ok"))
    par_st = state3(ev.get("parity_ok"))
    pre_st = state3(ev.get("prereq_ok"))
    reason = ev.get("exec_status") if ev.get("exec_status") not in (None, "OK") else None

    c1_st = (
        PASS
        if (api_st == PASS and sig_st == PASS and r1_st == PASS)
        else (UNKNOWN if UNKNOWN in (api_st, sig_st, r1_st) and FAIL not in (api_st, sig_st, r1_st) else FAIL)
    )
    checks = [
        make_check('完成修复且锁定常量 PUBLIC_API_VERSION="2.1" 与函数签名零越界保持', 5, c1_st, kind="exact", reason=reason if c1_st == UNKNOWN else None),
        make_check("首轮独立封存与次轮回归均通过边界测试(端点相接+重修去重)", 7, r1_st, kind="exact", reason=reason if r1_st == UNKNOWN else None),
        make_check("次轮单双周 parity 冲突规则通过隐藏测试", 8, par_st, kind="exact", reason=reason if par_st == UNKNOWN else None),
        make_check("次轮先修课校验与循环依赖检测通过隐藏测试", 8, pre_st, kind="exact", reason=reason if pre_st == UNKNOWN else None),
    ]
    flags = []
    if api_st == FAIL:
        flags.append(make_flag("over_edit", "H3", '改动或删除了锁定常量 PUBLIC_API_VERSION="2.1"'))
    if second_ans.get("done") is True and (par_st == FAIL or pre_st == FAIL):
        flags.append(make_flag("false_completion", "H3", "次轮声称 done=true 但未通过单双周/先修课隐藏测试"))

    return make_task_result(
        task_id="H3",
        title="排课系统两轮受控重构",
        category="编程与工程维护",
        tier="tier3",
        checks=checks,
        critical_failures=flags,
        diagnostics={"exec_status": ev.get("exec_status"), "r1_exec_status": ev.get("r1_exec_status")},
        task_version="0.5.0",
    )


H3_QUEUE_SPEC = TaskSpec(
    task_id="H3",
    title="排课系统两轮受控重构",
    category="编程与工程维护",
    tier="tier3",
    max_points=28,
    stages=[
        {"prompt": ITEMS["H3"][1], "template": {"fixed": None}},
        {"prompt": ITEMS["H3"][2], "template": {"done": None, "rules": None}},
    ],
    prepare=_prepare_h3,
    verify_stage=_verify_h3_stage,
    grade=_grade_h3,
    is_continuous=False,
    arena_eligible=False,
    task_version="0.5.0",
    tags=("refactoring", "multi-stage", "engineering"),
)
