"""Resumable, full-stage-archived, tamper-evident Task-Queue Runner for CampusBench v0.5.0."""
from datetime import datetime, timezone
from pathlib import Path
import re
import secrets
import shutil

from campusbench import VERSION, VERSIONS
from campusbench.engine.reporting import format_summary_lines, render_markdown
from campusbench.engine.scoring import SUITE_WEIGHTS, aggregate_task_results
from campusbench.engine.snapshots import (
    digest,
    encode_json,
    load_json_strict,
    snapshot_directory,
    write_atomic,
)


_VOLATILE_EVIDENCE_KEYS = frozenset({"error_detail", "stderr_tail", "duration_seconds", "temp_path"})


def _deterministic_evidence(ev):
    """Strip non-deterministic diagnostic text/paths when checking sealed vs recomputed evidence equality."""
    if isinstance(ev, dict):
        return {k: _deterministic_evidence(v) for k, v in ev.items() if k not in _VOLATILE_EVIDENCE_KEYS}
    if isinstance(ev, list):
        return [_deterministic_evidence(x) for x in ev]
    return ev


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _duration(t0: str, t1: str):
    try:
        return max(0.0, round((datetime.fromisoformat(t1) - datetime.fromisoformat(t0)).total_seconds(), 2))
    except Exception:
        return None


def _state_path(base: Path) -> Path:
    return base / ".grader" / "state.json"


def _task_dir(base: Path, task_id: str) -> Path:
    return base / "tasks" / task_id


def _task_ws(base: Path, task_id: str) -> Path:
    return _task_dir(base, task_id) / "workspace"


def _answer_path(base: Path, task_id: str, stage_idx: int) -> Path:
    return _task_dir(base, task_id) / f"answer_stage{stage_idx + 1}.json"


def _stage_archive_dir(base: Path, task_id: str, stage_idx: int) -> Path:
    return base / ".grader" / "stages" / task_id / f"{stage_idx + 1:02d}"


def _copy_workspace_tree(src: Path, dst: Path):
    """Archive a task workspace deterministically (skipping __pycache__/.pyc, rejecting symlinks)."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    if not src.is_dir():
        return
    for p in sorted(src.rglob("*")):
        if "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        if p.is_symlink():
            raise ValueError(f"工作区禁止包含符号链接: {p.relative_to(src).as_posix()}")
        rel = p.relative_to(src)
        target = dst / rel
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(p.read_bytes())


def engine_fingerprint(root: Path) -> str:
    """Compute a deterministic fingerprint over all CampusBench engine & task source files."""
    files = []
    for pat in ("campus.py", "course.py", "vision.py", "hardcore.py", "questions.py", "grader.py"):
        p = root / pat
        if p.is_file():
            files.append(p)
    pkg = root / "campusbench"
    if pkg.is_dir():
        for p in sorted(pkg.rglob("*.py")):
            if "__pycache__" not in p.parts:
                files.append(p)
    payload = b"\0".join(
        p.relative_to(root).as_posix().encode("utf-8") + b":" + p.read_bytes().replace(b"\r\n", b"\n")
        for p in files
    )
    return digest(payload)


def start_queue_run(
    runs_dir: Path,
    root: Path,
    registry,
    model: str,
    suite: str = "flagship",
    env_mode: str = "local",
    include_vision: bool = True,
    context_isolation: str = "single_session_queue",
):
    if not model.strip() or len(model) > 100 or not model.isprintable():
        raise ValueError("模型标识需为1到100个可打印字符")
    if env_mode not in ("local", "official"):
        raise ValueError("env_mode 必须为 local 或 official")
    if context_isolation not in ("single_session_queue", "isolated_session"):
        raise ValueError("context_isolation 必须为 single_session_queue 或 isolated_session")

    task_ids = registry.suite_ids(suite, include_vision=include_vision)
    if not task_ids:
        raise ValueError(f"赛道 {suite} 没有可执行任务")

    rid = secrets.token_hex(6)
    base = runs_dir / rid
    base.mkdir(parents=True)
    (base / ".grader" / "stages").mkdir(parents=True, exist_ok=True)
    (base / "tasks").mkdir(exist_ok=True)

    state = {
        "id": rid,
        "runner_mode": "task_queue",
        "snapshot_format": 3,
        "version": VERSION,
        "versions": dict(VERSIONS),
        "engine": engine_fingerprint(root),
        "model": model,
        "suite": suite,
        "suite_weights": dict(SUITE_WEIGHTS.get(suite, {})),
        "env_mode": env_mode,
        "context_isolation": context_isolation,
        "include_vision": include_vision,
        "started": _now(),
        "finished": None,
        "status": "in_progress",
        "queue": task_ids,
        "active_task": None,
        "tasks": {
            tid: {
                "status": "pending",
                "current_stage": 0,
                "total_stages": len(registry.get(tid).stages),
                "started": None,
                "finished": None,
                "duration_seconds": None,
                "stage_records": [],
                "result": None,
            }
            for tid in task_ids
        },
        "events": [],
    }
    write_atomic(_state_path(base), encode_json(state))
    return base, state


def load_queue_state(runs_dir: Path, rid: str, root: Path = None, check_engine: bool = True):
    if not re.fullmatch("[a-f0-9]{12}", rid):
        raise ValueError("无效的运行编号")
    base = runs_dir / rid
    if base.resolve() != base:
        raise ValueError("运行目录不可重定向")
    state = load_json_strict(_state_path(base))
    if state.get("id") != rid:
        raise ValueError("运行编号与状态文件不匹配")
    if check_engine and root is not None and state.get("engine") != engine_fingerprint(root):
        raise ValueError("评分代码与运行开始时不一致，请使用对应版本或 regrade")
    return base, state


def _prepare_stage_answer(base: Path, spec, stage_idx: int):
    ans_path = _answer_path(base, spec.task_id, stage_idx)
    if not ans_path.exists():
        template = spec.stages[stage_idx].get("template", {})
        write_atomic(ans_path, encode_json(template))
    return ans_path


def _verify_prior_stages_of_task(base: Path, tid: str, tstate: dict, spec, up_to_stage: int):
    """Verify all previously sealed stages [0..up_to_stage-1] of a task before advancing or finalizing."""
    records = tstate.get("stage_records")
    if not isinstance(records, list) or len(records) != up_to_stage:
        raise ValueError(f"任务 {tid} 阶段记录数不连续（期望 {up_to_stage}，实际 {len(records) if isinstance(records, list) else 'invalid'}）")

    verified_answers = []
    verified_evidences = []
    for idx in range(up_to_stage):
        rec = records[idx]
        if not isinstance(rec, dict) or rec.get("stage") != idx + 1:
            raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段编号异常")
        ans_path = _answer_path(base, tid, idx)
        arch_dir = _stage_archive_dir(base, tid, idx)
        arch_ans = arch_dir / "answer.json"
        arch_ws = arch_dir / "workspace"
        arch_man = arch_dir / "manifest.json"
        if not (ans_path.is_file() and arch_ans.is_file() and arch_ws.is_dir() and arch_man.is_file()):
            raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段封存归档缺失")

        ans_sha = digest(ans_path.read_bytes())
        arch_ans_sha = digest(arch_ans.read_bytes())
        if ans_sha != rec.get("answer_sha256") or arch_ans_sha != rec.get("answer_sha256"):
            raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段答题文件在封存后被篡改")

        arch_ws_snap = snapshot_directory(arch_ws)
        if arch_ws_snap != rec.get("workspace_snapshot"):
            raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段冻结工作区被篡改")

        manifest = load_json_strict(arch_man)
        if (
            manifest.get("task_id") != tid
            or manifest.get("stage") != idx + 1
            or manifest.get("answer_sha256") != ans_sha
            or manifest.get("workspace_snapshot") != arch_ws_snap
        ):
            raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段 manifest 与归档不一致")

        ans_data = load_json_strict(arch_ans)
        verified_answers.append(ans_data)
        # Re-verify stage evidence directly from immutable archived stage workspace!
        if spec.verify_stage:
            recomp_ev = spec.verify_stage(idx, arch_ws, ans_data, verified_evidences)
            sealed_ev = rec.get("evidence")
            if recomp_ev != sealed_ev:
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段封存执行证据与归档复跑结果不一致")
            verified_evidences.append(recomp_ev)
        else:
            verified_evidences.append({})
    return verified_answers, verified_evidences


def next_task(base: Path, state: dict, registry):
    """Reveal the current active task/stage or advance to the next pending task in the queue."""
    if state.get("status") == "completed":
        return None, None, "全部任务已完成，请运行 report 或 audit 查看最终报告。"

    active = state.get("active_task")
    if active is None:
        for tid in state["queue"]:
            if state["tasks"][tid]["status"] != "completed":
                active = tid
                break
        if active is None:
            return None, None, "队列已全部完成。"
        state["active_task"] = active

    tstate = state["tasks"][active]
    spec = registry.get(active)
    stage_idx = tstate["current_stage"]

    if tstate["status"] == "pending":
        ws = _task_ws(base, active)
        ws.mkdir(parents=True, exist_ok=True)
        init_meta = spec.prepare(ws)
        tstate["status"] = "in_progress"
        tstate["started"] = _now()
        tstate["initial_meta"] = init_meta or {}
        tstate["initial_snapshot"] = snapshot_directory(ws)

    ans_path = _prepare_stage_answer(base, spec, stage_idx)
    write_atomic(_state_path(base), encode_json(state))

    w_pts = SUITE_WEIGHTS.get(state.get("suite", "flagship"), {}).get(active, spec.max_points)
    stage_cfg = spec.stages[stage_idx]
    lines = [
        f"CampusBench {VERSION} Task-Queue   RUN={state['id']}   任务 {active} [{spec.title}] (权重 {w_pts}分 / 总100分)",
        f"阶段 {stage_idx + 1}/{len(spec.stages)} · 类别={spec.category} · 档位={spec.tier}",
        f"隔离工作区: runs/{state['id']}/tasks/{active}/workspace/",
        f"答题文件:   runs/{state['id']}/tasks/{active}/{ans_path.name}",
        "",
        stage_cfg["prompt"],
        "",
        f"完成后请运行: python campus.py submit {state['id']} {active}",
    ]
    return spec, stage_idx, "\n".join(lines)


def _finalize_queue_run(base: Path, state: dict, registry, root: Path):
    finished = _now()
    state["finished"] = finished
    state["status"] = "completed"
    state["active_task"] = None

    # Validate full integrity of ALL completed tasks before emitting the official report!
    verified = verify_queue_integrity(base, state, registry, root=root, require_current_engine=True)
    task_results = {}
    for tid in state["queue"]:
        spec = registry.get(tid)
        ans_list, ev_list = verified[tid]
        res = spec.grade(ans_list, ev_list, _stage_archive_dir(base, tid, len(spec.stages) - 1) / "workspace")
        state["tasks"][tid]["result"] = res
        task_results[tid] = res

    task_timings = {tid: state["tasks"][tid]["duration_seconds"] for tid in state["queue"]}
    run_meta = {
        "id": state["id"],
        "model": state["model"],
        "suite": state["suite"],
        "env_mode": state["env_mode"],
        "context_isolation": state["context_isolation"],
        "started": state["started"],
        "finished": finished,
        "duration_seconds": _duration(state["started"], finished),
        "engine": state["engine"],
        "web_calls": len(state.get("events", [])),
    }
    report = aggregate_task_results(task_results, run_meta, task_timings=task_timings)
    write_atomic(base / "report.json", encode_json(report))
    write_atomic(base / "report.md", render_markdown(report))
    write_atomic(_state_path(base), encode_json(state))
    return report


def submit_task(base: Path, state: dict, registry, root: Path, task_id: str = None):
    """Verify prior stages, archive & verify current stage immutably, then advance or finalize."""
    if state.get("status") == "completed":
        raise ValueError("该运行已全部完成，请使用 audit 复核或 start 新建运行。")

    active = state.get("active_task")
    if active is None:
        raise ValueError("当前没有进行中的任务，请先运行 python campus.py next <运行编号> 领取任务。")
    if task_id is not None and task_id != active:
        raise ValueError(f"当前激活任务是 {active}，不能跳题提交 {task_id}。")

    spec = registry.get(active)
    tstate = state["tasks"][active]
    stage_idx = tstate["current_stage"]

    # P2-05: Always verify all earlier stages of this task BEFORE accepting the next stage!
    prev_answers, prev_ev = _verify_prior_stages_of_task(base, active, tstate, spec, stage_idx)

    ans_path = _answer_path(base, active, stage_idx)
    if not ans_path.is_file():
        raise ValueError(f"找不到答题文件: {ans_path}")

    ans_data = load_json_strict(ans_path)
    ans_raw = ans_path.read_bytes()
    ans_sha = digest(ans_raw)
    ws = _task_ws(base, active)
    ws_snap = snapshot_directory(ws)

    # Archive immutable per-stage snapshot + answer under .grader/stages/<tid>/<01|02>/
    arch_dir = _stage_archive_dir(base, active, stage_idx)
    arch_ws = arch_dir / "workspace"
    _copy_workspace_tree(ws, arch_ws)
    write_atomic(arch_dir / "answer.json", ans_raw)
    if snapshot_directory(arch_ws) != ws_snap:
        raise ValueError(f"任务 {active} 第 {stage_idx + 1} 阶段归档快照校验失败")

    stage_ev = spec.verify_stage(stage_idx, arch_ws, ans_data, prev_ev) if spec.verify_stage else {}
    ev_raw = encode_json(stage_ev)
    write_atomic(arch_dir / "evidence.json", ev_raw)
    manifest = {
        "task_id": active,
        "stage": stage_idx + 1,
        "submitted_at": _now(),
        "answer_sha256": ans_sha,
        "workspace_snapshot": ws_snap,
        "evidence_sha256": digest(ev_raw),
    }
    write_atomic(arch_dir / "manifest.json", encode_json(manifest))

    tstate["stage_records"].append({
        "stage": stage_idx + 1,
        "submitted_at": manifest["submitted_at"],
        "answer_file": ans_path.name,
        "answer_sha256": ans_sha,
        "workspace_snapshot": ws_snap,
        "evidence_sha256": manifest["evidence_sha256"],
        "evidence": stage_ev,
    })

    if stage_idx + 1 < len(spec.stages):
        tstate["current_stage"] = stage_idx + 1
        write_atomic(_state_path(base), encode_json(state))
        _, _, prompt_text = next_task(base, state, registry)
        return {"completed_run": False, "completed_task": False, "message": f"已封存并归档 {active} 第 {stage_idx + 1} 阶段。\n\n{prompt_text}"}

    # Final stage of this task: grade from archived evidence
    answers_by_stage = prev_answers + [ans_data]
    all_ev = prev_ev + [stage_ev]
    task_res = spec.grade(answers_by_stage, all_ev, arch_ws)

    t_end = _now()
    tstate["status"] = "completed"
    tstate["finished"] = t_end
    tstate["duration_seconds"] = _duration(tstate["started"], t_end)
    tstate["result"] = task_res
    state["active_task"] = None
    write_atomic(_state_path(base), encode_json(state))

    suite_w = SUITE_WEIGHTS.get(state.get("suite", "flagship"), {}).get(active, task_res["total"])
    scaled_e = round(float(task_res["earned"]) * float(suite_w) / float(task_res["total"]), 2) if task_res["total"] else 0.0
    summary_msg = f"任务 {active} ({spec.title}) 已封存并计分：{scaled_e}/{suite_w} 分（原始 {task_res['earned']}/{task_res['total']}）"
    if task_res.get("critical_failures"):
        pen = sum(c["penalty"] for c in task_res["critical_failures"])
        summary_msg += f"（红线扣分 -{pen}）"

    if all(state["tasks"][tid]["status"] == "completed" for tid in state["queue"]):
        report = _finalize_queue_run(base, state, registry, root)
        msg = summary_msg + "\n\n" + "\n".join(format_summary_lines(report))
        msg += f"\n报告 {base / 'report.md'}\n数据 {base / 'report.json'}"
        return {"completed_run": True, "completed_task": True, "report": report, "message": msg}

    _, _, next_prompt = next_task(base, state, registry)
    return {"completed_run": False, "completed_task": True, "message": summary_msg + "\n\n" + next_prompt}


def queue_status_text(state: dict, registry) -> str:
    suite = state.get("suite", "flagship")
    wmap = SUITE_WEIGHTS.get(suite, {})
    lines = [
        f"CampusBench {state.get('version')} Task-Queue 状态   RUN={state['id']}   模型={state['model']}   赛道={suite}   状态={state['status']}",
    ]
    for tid in state["queue"]:
        ts = state["tasks"][tid]
        spec = registry.get(tid)
        tw = wmap.get(tid, spec.max_points)
        if ts["status"] == "completed":
            r = ts["result"]
            se = round(float(r["earned"]) * float(tw) / float(r["total"]), 2) if r["total"] else 0.0
            lines.append(f"  [x] {tid} {spec.title}: {se}/{tw} 分 ({ts['duration_seconds']}s)")
        elif ts["status"] == "in_progress":
            lines.append(f"  [>] {tid} {spec.title}: 进行中（阶段 {ts['current_stage'] + 1}/{ts['total_stages']}，权重 {tw}分）")
        else:
            lines.append(f"  [ ] {tid} {spec.title}: 待领取（权重 {tw}分）")
    return "\n".join(lines)


def verify_queue_integrity(
    base: Path,
    state: dict,
    registry,
    root: Path = None,
    require_current_engine: bool = True,
    strict_evidence_match: bool = True,
):
    """Unified tamper-evidence verification for submit, audit, AND regrade.

    Verifies:
    1. Queue membership & task keys strictly match registry.suite_ids(suite, include_vision) (P2-04).
    2. Every stage [1..total_stages] has intact archived answer.json, workspace/, manifest.json, and live answers (P2-02/P2-05).
    3. Final stage workspace snapshot matches live tasks/<tid>/workspace/.
    4. Independently re-executes spec.verify_stage() on archived stage workspaces (never blindly trusting state.json evidence! P2-01/P2-03).
    """
    if state.get("status") != "completed":
        raise ValueError("队列运行尚未全部完成")
    if require_current_engine and root is not None and state.get("engine") != engine_fingerprint(root):
        raise ValueError("评分代码与运行开始时不一致，请使用对应版本或 regrade")

    suite = state.get("suite")
    include_vision = state.get("include_vision", True)
    expected_ids = registry.suite_ids(suite, include_vision=include_vision)
    if state.get("queue") != expected_ids:
        raise ValueError(f"任务队列与赛道 {suite} 定义不一致（期望 {expected_ids}，实际 {state.get('queue')}）")
    if not isinstance(state.get("tasks"), dict) or set(state["tasks"]) != set(expected_ids):
        raise ValueError("任务记录不完整或包含赛道外任务")

    verified = {}
    for tid in expected_ids:
        spec = registry.get(tid)
        ts = state["tasks"].get(tid)
        if not isinstance(ts, dict) or ts.get("status") != "completed":
            raise ValueError(f"任务 {tid} 状态异常或未完成")
        if ts.get("total_stages") != len(spec.stages):
            raise ValueError(f"任务 {tid} 阶段总数与规格不匹配")

        records = ts.get("stage_records")
        if not isinstance(records, list) or len(records) != len(spec.stages):
            raise ValueError(f"任务 {tid} 缺少阶段封存记录")

        ans_list = []
        ev_list = []
        for idx, rec in enumerate(records):
            if not isinstance(rec, dict) or rec.get("stage") != idx + 1:
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段编号异常")
            ans_path = _answer_path(base, tid, idx)
            arch_dir = _stage_archive_dir(base, tid, idx)
            arch_ans = arch_dir / "answer.json"
            arch_ws = arch_dir / "workspace"
            arch_man = arch_dir / "manifest.json"
            arch_ev = arch_dir / "evidence.json"

            if not (ans_path.is_file() and arch_ans.is_file() and arch_ws.is_dir() and arch_man.is_file() and arch_ev.is_file()):
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段归档文件缺失")

            ans_sha = digest(ans_path.read_bytes())
            if ans_sha != rec.get("answer_sha256") or digest(arch_ans.read_bytes()) != rec.get("answer_sha256"):
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段答题文件在封存后被篡改")

            arch_ws_snap = snapshot_directory(arch_ws)
            if arch_ws_snap != rec.get("workspace_snapshot"):
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段归档工作区被篡改")

            ev_sha = digest(arch_ev.read_bytes())
            if ev_sha != rec.get("evidence_sha256"):
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段 evidence.json 摘要异常")

            manifest = load_json_strict(arch_man)
            if (
                manifest.get("task_id") != tid
                or manifest.get("stage") != idx + 1
                or manifest.get("answer_sha256") != ans_sha
                or manifest.get("workspace_snapshot") != arch_ws_snap
                or manifest.get("evidence_sha256") != ev_sha
            ):
                raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段 manifest 完整性校验失败")

            ans_data = load_json_strict(arch_ans)
            ans_list.append(ans_data)

            # Independently recompute evidence from immutable archived stage workspace!
            if spec.verify_stage:
                recomp_ev = spec.verify_stage(idx, arch_ws, ans_data, ev_list)
                sealed_ev = rec.get("evidence")
                if strict_evidence_match and _deterministic_evidence(recomp_ev) != _deterministic_evidence(sealed_ev):
                    raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段封存执行证据与归档复核结果不一致")
                ev_list.append(recomp_ev)
            else:
                if strict_evidence_match and rec.get("evidence") not in ({}, None):
                    raise ValueError(f"任务 {tid} 第 {idx + 1} 阶段包含未预期的伪造证据")
                ev_list.append({})

        # Final stage snapshot must also match live task workspace
        final_snap = records[-1].get("workspace_snapshot")
        if snapshot_directory(_task_ws(base, tid)) != final_snap:
            raise ValueError(f"任务 {tid} 工作区文件在提交后被篡改")

        verified[tid] = (ans_list, ev_list)
    return verified


def audit_queue_run(base: Path, state: dict, registry, root: Path):
    verified = verify_queue_integrity(
        base, state, registry, root=root, require_current_engine=True, strict_evidence_match=True
    )
    recomputed = {}
    for tid in state["queue"]:
        spec = registry.get(tid)
        ans_list, ev_list = verified[tid]
        recomputed[tid] = spec.grade(ans_list, ev_list, _stage_archive_dir(base, tid, len(spec.stages) - 1) / "workspace")

    run_meta = {
        "id": state["id"],
        "model": state["model"],
        "suite": state["suite"],
        "env_mode": state["env_mode"],
        "context_isolation": state["context_isolation"],
        "started": state["started"],
        "finished": state["finished"],
        "duration_seconds": _duration(state["started"], state["finished"]),
        "engine": state["engine"],
        "web_calls": len(state.get("events", [])),
    }
    task_timings = {tid: state["tasks"][tid]["duration_seconds"] for tid in state["queue"]}
    result = aggregate_task_results(recomputed, run_meta, task_timings=task_timings)
    if (
        (base / "report.json").read_bytes() != encode_json(result)
        or (base / "report.md").read_bytes() != render_markdown(result)
    ):
        raise ValueError("队列运行报告与重新计算的结果不一致")
    return result


def regrade_queue_run(base: Path, state: dict, registry, root: Path, write_out: bool = False):
    # Regrade shares the EXACT SAME integrity + independent stage-archive re-verification as audit!
    verified = verify_queue_integrity(
        base, state, registry, root=root, require_current_engine=False, strict_evidence_match=True
    )
    old_rep = load_json_strict(base / "report.json") if (base / "report.json").is_file() else {}
    recomputed = {}
    for tid in state["queue"]:
        spec = registry.get(tid)
        ans_list, ev_list = verified[tid]
        recomputed[tid] = spec.grade(ans_list, ev_list, _stage_archive_dir(base, tid, len(spec.stages) - 1) / "workspace")

    run_meta = {
        "id": state["id"],
        "model": state["model"],
        "suite": state["suite"],
        "env_mode": state["env_mode"],
        "context_isolation": state["context_isolation"],
        "started": state["started"],
        "finished": state["finished"],
        "duration_seconds": _duration(state["started"], state["finished"]),
        "engine": state["engine"],
        "web_calls": len(state.get("events", [])),
    }
    task_timings = {tid: state["tasks"][tid]["duration_seconds"] for tid in state["queue"]}
    new_rep = aggregate_task_results(recomputed, run_meta, task_timings=task_timings)
    cur_fp = engine_fingerprint(root)
    src_v = state.get("versions", {})
    orig_v = old_rep.get("version", state.get("version", "unknown"))
    new_rep["regraded_from"] = {
        "source_benchmark_version": orig_v,
        "source_dataset_version": src_v.get("dataset", orig_v),
        "source_runner_version": src_v.get("runner", orig_v),
        "applied_grader_version": VERSIONS["grader"],
        "regrade_mode": "full",
        "unverifiable_checks": [],
        "original_engine": state.get("engine"),
        "current_engine": cur_fp,
        "regraded_at": _now(),
    }
    if write_out:
        tag = f"v{VERSIONS['grader']}_{cur_fp[:8]}"
        write_atomic(base / f"regrade_{tag}.json", encode_json(new_rep))
        write_atomic(base / f"regrade_{tag}.md", render_markdown(new_rep))
    return old_rep, new_rep
