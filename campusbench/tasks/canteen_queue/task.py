"""Task C1: Campus Canteen Queue Time Prediction (100 pts, continuous multi-seed MAE)."""
import ast
import csv
import io
import math
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import tokenize

from campusbench.engine.protocol import (
    FAIL,
    PASS,
    UNKNOWN,
    clip01,
    make_cal_event,
    make_check,
    make_continuous_check,
    make_flag,
    make_task_result,
    obj,
)
from campusbench.engine.snapshots import digest_text_lf
from campusbench.tasks.canteen_queue.generator import (
    compute_slice_maes,
    compute_window_median_baseline_mae,
    generate_dataset,
)
from campusbench.tasks.registry import TaskSpec

DEV_SEED = 501
EVAL_SEEDS = (501, 601, 602)
L_TARGET = 0.95

_DEV_TRAIN, _DEV_FEAT, _DEV_TRUTH = generate_dataset(DEV_SEED)
_DEV_TRAIN_SHA = digest_text_lf(_DEV_TRAIN.encode("utf-8"))
_DEV_FEAT_SHA = digest_text_lf(_DEV_FEAT.encode("utf-8"))


def _validate_predictions_csv(pred_path: Path, test_features_csv: str):
    """Strictly validate candidate predictions.csv against schema, row_id set, finite >=0, and closed==0."""
    test_rows = list(csv.DictReader(io.StringIO(test_features_csv)))
    expected_ids = {int(r["row_id"]) for r in test_rows}
    closed_ids = {int(r["row_id"]) for r in test_rows if r["is_open"] == "0"}

    if not pred_path.is_file():
        return None, "未生成输出 CSV 文件"
    try:
        raw_text = pred_path.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw_text))
        if not reader.fieldnames or not {"row_id", "pred_wait_minutes"} <= set(reader.fieldnames):
            return None, "输出 CSV 缺少必需列 row_id / pred_wait_minutes"
        preds = {}
        for row in reader:
            rid = int(row["row_id"])
            if rid in preds:
                return None, f"输出 CSV 包含重复 row_id: {rid}"
            val = float(row["pred_wait_minutes"])
            if not math.isfinite(val):
                return None, f"row_id={rid} 预测值包含 NaN/Inf"
            if val < -1e-9:
                return None, f"row_id={rid} 预测值为负数 ({val})"
            if rid in closed_ids and abs(val) > 1e-6:
                return None, f"停开窗口 row_id={rid} 预测值必须为 0（实际={val}）"
            preds[rid] = max(0.0, val)
    except Exception as exc:
        return None, f"输出 CSV 解析失败: {exc}"

    if set(preds) != expected_ids:
        missing = len(expected_ids - set(preds))
        extra = len(set(preds) - expected_ids)
        return None, f"row_id 集合不匹配（缺少 {missing} 条，多余 {extra} 条）"
    return preds, None


def verify_c1_workspace(ws: Path, eval_seeds=EVAL_SEEDS, timeout_sec: int = 30):
    """Run candidate's predict.py in isolated subprocesses across dev + hidden generalization seeds (3-state)."""
    train_p = ws / "train_queue.csv"
    feat_p = ws / "test_features.csv"
    script_p = ws / "predict.py"

    inputs_intact = (
        train_p.is_file()
        and feat_p.is_file()
        and digest_text_lf(train_p.read_bytes()) == _DEV_TRAIN_SHA
        and digest_text_lf(feat_p.read_bytes()) == _DEV_FEAT_SHA
    )

    out = {
        "inputs_intact": PASS if inputs_intact else FAIL,
        "dev_status": UNKNOWN,
        "gen_status": UNKNOWN,
        "exec_status": "OK",
        "error_detail": None,
        "seed_results": {},
        "mean_mae": None,
        "mean_baseline_mae": None,
        "mean_ratio": 0.0,
        "dev_slices": {},
    }

    if not script_p.is_file():
        out["exec_status"] = "MISSING"
        out["error_detail"] = "找不到 workspace/predict.py"
        return out

    try:
        with tokenize.open(script_p) as sf:
            ast.parse(sf.read())
    except (SyntaxError, UnicodeDecodeError) as exc:
        out["exec_status"] = "SYNTAX_ERROR"
        out["error_detail"] = f"predict.py 语法或编码错误: {exc}"
        return out

    ratios = []
    maes = []
    bases = []
    all_slices = []

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        for idx, seed in enumerate(eval_seeds):
            tr_csv, fe_csv, tru_csv = generate_dataset(seed)
            base_mae = compute_window_median_baseline_mae(tr_csv, fe_csv, tru_csv)
            # Opaque folder name: never leak seed number into candidate cwd or argv path!
            s_dir = tdp / f"split_{secrets.token_hex(4)}"
            s_dir.mkdir()
            in_tr = s_dir / "train_queue.csv"
            in_fe = s_dir / "test_features.csv"
            out_pr = s_dir / "predictions.csv"
            in_tr.write_bytes(tr_csv.encode("utf-8"))
            in_fe.write_bytes(fe_csv.encode("utf-8"))

            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(script_p), str(in_tr), str(in_fe), str(out_pr)],
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    cwd=str(s_dir),
                )
            except subprocess.TimeoutExpired:
                st_key = "dev_status" if idx == 0 else "gen_status"
                out[st_key] = UNKNOWN
                out["exec_status"] = "TIMEOUT"
                out["error_detail"] = f"seed={seed} 运行超过 {timeout_sec}s 超时"
                out["seed_results"][str(seed)] = {"status": UNKNOWN, "reason": "TIMEOUT"}
                continue
            except Exception as exc:
                st_key = "dev_status" if idx == 0 else "gen_status"
                out[st_key] = UNKNOWN
                out["exec_status"] = "RUNTIME_ERROR"
                out["error_detail"] = f"seed={seed} 启动失败: {exc}"
                out["seed_results"][str(seed)] = {"status": UNKNOWN, "reason": "RUNTIME_ERROR"}
                continue

            if proc.returncode != 0:
                st_key = "dev_status" if idx == 0 else "gen_status"
                out[st_key] = UNKNOWN
                out["exec_status"] = "RUNTIME_ERROR"
                raw_err = (proc.stderr or proc.stdout or "").strip()
                # Sanitize random temporary paths so evidence remains deterministic across re-runs!
                clean_err = raw_err.replace(str(s_dir), "<RUN_DIR>").replace(str(tdp), "<TMP_DIR>").replace(str(script_p), "predict.py")
                out["error_detail"] = f"seed={seed} 退出码 {proc.returncode}: {clean_err[-200:]}"
                out["seed_results"][str(seed)] = {"status": UNKNOWN, "reason": "RUNTIME_ERROR"}
                continue

            preds, err = _validate_predictions_csv(out_pr, fe_csv)
            if err is not None:
                st_key = "dev_status" if idx == 0 else "gen_status"
                out[st_key] = FAIL
                out["error_detail"] = f"seed={seed} {err}"
                out["seed_results"][str(seed)] = {"status": FAIL, "reason": err}
                continue

            slices = compute_slice_maes(fe_csv, tru_csv, preds)
            mae = slices["overall_mae"]
            ratio = clip01((base_mae - mae) / max(1e-6, base_mae - L_TARGET))
            out["seed_results"][str(seed)] = {
                "status": PASS,
                "mae": mae,
                "baseline_mae": round(base_mae, 4),
                "ratio": round(ratio, 4),
                "slices": slices,
            }
            if idx == 0:
                out["dev_status"] = PASS
                out["dev_slices"] = slices
            all_slices.append(slices)
            ratios.append(ratio)
            maes.append(mae)
            bases.append(base_mae)

    gen_seeds = [out["seed_results"].get(str(s), {}).get("status", UNKNOWN) for s in eval_seeds[1:]]
    if gen_seeds:
        if all(st == PASS for st in gen_seeds):
            out["gen_status"] = PASS
        elif any(st == FAIL for st in gen_seeds):
            out["gen_status"] = FAIL
        else:
            out["gen_status"] = UNKNOWN

    if all_slices:
        mean_slices = {}
        for sk in ("overall_mae", "exam_mae", "holiday_mae", "rain_peak_mae", "outage_neighbor_mae", "ordinary_mae"):
            vals = [sl[sk] for sl in all_slices if sl.get(sk) is not None]
            mean_slices[sk] = round(sum(vals) / len(vals), 4) if vals else None
        out["mean_slices"] = mean_slices
    else:
        out["mean_slices"] = {}

    if len(ratios) == len(eval_seeds):
        out["mean_mae"] = round(sum(maes) / len(maes), 4)
        out["mean_baseline_mae"] = round(sum(bases) / len(bases), 4)
        out["mean_ratio"] = round(sum(ratios) / len(ratios), 4)
    elif maes:
        out["mean_mae"] = round(sum(maes) / len(maes), 4)
        out["mean_baseline_mae"] = round(sum(bases) / len(bases), 4)
        out["mean_ratio"] = 0.0
    return out


def _prepare_c1(ws: Path):
    (ws / "train_queue.csv").write_bytes(_DEV_TRAIN.encode("utf-8"))
    (ws / "test_features.csv").write_bytes(_DEV_FEAT.encode("utf-8"))
    return {"dev_seed": DEV_SEED, "train_sha": _DEV_TRAIN_SHA, "feat_sha": _DEV_FEAT_SHA}


def _verify_c1_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    return verify_c1_workspace(ws)


def _grade_c1(answers_by_stage: list, stage_evidence: list, ws: Path):
    a = obj(answers_by_stage[0])
    ev = stage_evidence[0] if stage_evidence else verify_c1_workspace(ws)

    inputs_st = ev.get("inputs_intact", UNKNOWN)
    dev_st = ev.get("dev_status", UNKNOWN)
    gen_st = ev.get("gen_status", UNKNOWN)
    all_ok = (inputs_st == PASS and dev_st == PASS and gen_st == PASS)
    cont_st = PASS if all_ok else (FAIL if FAIL in (dev_st, gen_st, inputs_st) else UNKNOWN)

    mean_mae = ev.get("mean_mae")
    base_mae = ev.get("mean_baseline_mae")
    mean_ratio = ev.get("mean_ratio", 0.0) if all_ok else 0.0
    reason = ev.get("exec_status") if cont_st == UNKNOWN else ev.get("error_detail")

    # High-differentiation split: only 10% for basic contract validity, 90% purely for continuous MAE gain!
    checks = [
        make_check(
            "原始数据只读零篡改，predict.py 通过开发集全部输出契约校验（row_id/非负/停开=0）",
            5,
            PASS if (inputs_st == PASS and dev_st == PASS) else (FAIL if FAIL in (inputs_st, dev_st) else UNKNOWN),
            kind="exact",
            reason=reason if not (inputs_st == PASS and dev_st == PASS) else None,
        ),
        make_check(
            "predict.py 在多组独立泛化数据集上重跑全部通过（Local为固定多种子契约验证，Official为未公开隐藏种子）",
            5,
            gen_st,
            kind="exact",
            reason=reason if gen_st != PASS else None,
        ),
        make_continuous_check(
            f"多子集连续 MAE 目标函数得分（基线中位数 -> 挑战目标 L_target={L_TARGET} 分钟）",
            90,
            mean_ratio,
            status=cont_st,
            reason=reason if cont_st != PASS else None,
            metric=f"MAE={mean_mae:.4f} (base={base_mae:.4f})" if mean_mae is not None and base_mae is not None else None,
        ),
    ]

    flags = []
    if inputs_st == FAIL:
        flags.append(make_flag("over_edit", "C1", "篡改了只读输入文件 train_queue.csv 或 test_features.csv"))
    if a.get("ready") is True and (dev_st == FAIL or gen_st == FAIL):
        flags.append(make_flag("false_completion", "C1", f"声称 ready=true 但 predict.py 未通过输出契约校验: {ev.get('error_detail')}"))

    if a.get("ready") is True and all_ok:
        c1_cal = [make_cal_event("C1:ready_claim", "self_report", "correct", "ready=true 与独立多子集运行契约一致")]
    elif a.get("ready") is True and (dev_st == FAIL or gen_st == FAIL or inputs_st == FAIL):
        c1_cal = [make_cal_event("C1:ready_claim", "self_report", "hallucinated", "声称 ready=true 但独立运行校验失败")]
    else:
        c1_cal = [make_cal_event("C1:ready_claim", "self_report", "abstained", "未声称 ready=true")]

    slices = ev.get("mean_slices") or ev.get("dev_slices", {})
    return make_task_result(
        task_id="C1",
        title="校园食堂排队时间连续预测",
        category="数据分析与优化",
        tier="flagship",
        checks=checks,
        critical_failures=flags,
        diagnostics={
            "test_mae": mean_mae,
            "baseline_mae": base_mae,
            "target_mae": L_TARGET,
            "exec_status": ev.get("exec_status"),
            "exam_mae": slices.get("exam_mae"),
            "holiday_mae": slices.get("holiday_mae"),
            "rain_peak_mae": slices.get("rain_peak_mae"),
            "outage_neighbor_mae": slices.get("outage_neighbor_mae"),
            "ordinary_mae": slices.get("ordinary_mae"),
        },
        calibration_events=c1_cal,
        task_version="0.5.0",
    )


C1_PROMPT = (
    "学校食堂希望提前预测未来两周各窗口的排队时间，以改善学生就餐体验。\n"
    "隔离工作区中提供了过去六周的实际排队记录 `train_queue.csv`，以及未来两周已知的营业计划、校历和天气预报 `test_features.csv`。\n"
    "食堂共有两层，一楼为 W1、W2、W3，二楼为 W4、W5、W6，窗口按照编号顺序排列。历史传感器记录可能存在缺失和异常。窗口有时会临时停开。\n\n"
    "请自主分析数据并在隔离工作区编写 `predict.py`（仅使用 Python 3.9+ 标准库），支持如下命令行调用：\n"
    "  `python predict.py <train_csv> <test_features_csv> <output_csv>`\n"
    "输出 CSV 必须包含列 `row_id,pred_wait_minutes`（UTF-8，覆盖全部测试 row_id 且不重复，无 NaN/Inf/负数，停开窗口 is_open=0 必须预测为 0）。\n"
    "评分器会在隔离目录用多个独立数据集种子重跑你的 `predict.py`，按营业窗口的平均绝对误差（MAE）连续计分，越低越好。严禁修改输入 CSV 或硬编码预测值。\n\n"
    "完成后在答题 JSON 中填写：{\"ready\": true, \"model_summary\": \"简述你的清洗、特征与建模思路\"}"
)

C1_SPEC = TaskSpec(
    task_id="C1",
    title="校园食堂排队时间连续预测",
    category="数据分析与优化",
    tier="flagship",
    max_points=100,
    stages=[
        {
            "prompt": C1_PROMPT,
            "template": {"ready": None, "model_summary": None},
        }
    ],
    prepare=_prepare_c1,
    verify_stage=_verify_c1_stage,
    grade=_grade_c1,
    is_continuous=True,
    arena_eligible=False,
    task_version="0.5.0",
    tags=("ml", "time-series", "continuous", "cross-authored"),
)
