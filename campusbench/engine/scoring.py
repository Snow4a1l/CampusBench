"""Modular <=100 high-differentiation comparison score aggregator for CampusBench v0.5.0."""
from collections import defaultdict

from campusbench import VERSION, VERSIONS
from campusbench.engine.protocol import PASS, UNKNOWN

# Suite-level comparison weights summing cleanly to 100.0 points.
# High-differentiation continuous & multi-doc flagship tasks (C1/C2/C3/C5) dominate (86%–94%).
SUITE_WEIGHTS = {
    "flagship": {
        "C1": 24.0,
        "C2": 24.0,
        "C3": 22.0,
        "C5": 24.0,
        "C4": 6.0,
    },
    "v05": {
        "C1": 22.0,
        "C2": 22.0,
        "C3": 20.0,
        "C5": 22.0,
        "C4": 6.0,
        "H1": 4.0,
        "H3": 4.0,
    },
    "full": {
        "C1": 22.0,
        "C2": 22.0,
        "C3": 20.0,
        "C5": 22.0,
        "C4": 6.0,
        "H1": 4.0,
        "H3": 4.0,
    },
}


def _aggregate_calibration(weighted_items: dict):
    """AA-Omniscience-inspired Hallucination & Calibration Net Score (-100..+100)."""
    events = []
    for tid, res in weighted_items.items():
        for ev in res.get("calibration_events", []):
            entry = dict(ev)
            entry.setdefault("task_id", tid)
            events.append(entry)
    n_correct = sum(1 for e in events if e.get("outcome") == "correct")
    n_abstained = sum(1 for e in events if e.get("outcome") == "abstained")
    n_partial = sum(1 for e in events if e.get("outcome") == "partial")
    n_halluc = sum(1 for e in events if e.get("outcome") == "hallucinated")
    n_total = len(events)
    omni = round(100.0 * (n_correct - n_halluc) / n_total, 1) if n_total else 0.0
    non_correct = n_halluc + n_abstained + n_partial
    halluc_rate = round(100.0 * n_halluc / non_correct, 1) if non_correct else 0.0
    traps = [e for e in events if e.get("kind") in ("unanswerable", "clean_control")]
    trap_correct = sum(1 for e in traps if e.get("outcome") == "correct")
    trap_halluc = sum(1 for e in traps if e.get("outcome") == "hallucinated")
    abstention_acc = round(100.0 * trap_correct / len(traps), 1) if traps else None
    return {
        "omniscience_index": omni,
        "hallucination_rate_pct": halluc_rate,
        "abstention_accuracy_pct": abstention_acc,
        "trap_hallucinations": trap_halluc,
        "evaluated_claims": n_total,
        "correct": n_correct,
        "abstained": n_abstained,
        "partial": n_partial,
        "hallucinated": n_halluc,
    }


def _clean_num(x):
    r = round(float(x), 2)
    return int(r) if r.is_integer() else r


def aggregate_task_results(task_results: dict, run_meta: dict, task_timings: dict = None):
    """Aggregate modular per-task results into a <=100 high-differentiation comparison report."""
    task_timings = task_timings or {}
    suite = run_meta.get("suite", "flagship")
    weight_map = SUITE_WEIGHTS.get(suite, {})

    all_checks = []
    critical_failures = []
    novel_findings = []
    dimensions = defaultdict(lambda: {"earned": 0.0, "total": 0.0})
    tiers = defaultdict(lambda: {"earned": 0.0, "total": 0.0, "count": 0})
    kinds = {
        k: {"earned": 0.0, "total": 0.0, "passed_count": 0, "unknown_count": 0, "check_count": 0}
        for k in ("exact", "continuous", "proxy")
    }
    continuous_summary = {}
    weighted_items = {}

    for tid, raw_res in task_results.items():
        res = dict(raw_res)
        raw_total = float(res["total"]) if res["total"] else 1.0
        target_w = float(weight_map.get(tid, raw_total))
        scale = target_w / raw_total

        scaled_checks = []
        for c in res["checks"]:
            sc = dict(c)
            sc["raw_weight"] = c["weight"]
            sc["raw_earned"] = c["earned"]
            sc["weight"] = _clean_num(float(c["weight"]) * scale)
            sc["earned"] = _clean_num(float(c["earned"]) * scale)
            scaled_checks.append(sc)

        task_earned = _clean_num(float(res["earned"]) * scale)
        task_total = _clean_num(target_w)
        res["raw_earned"] = res["earned"]
        res["raw_total"] = res["total"]
        res["earned"] = task_earned
        res["total"] = task_total
        res["checks"] = scaled_checks
        weighted_items[tid] = res

        cat = res["category"]
        tier = res["tier"]
        dimensions[cat]["earned"] += float(task_earned)
        dimensions[cat]["total"] += float(task_total)
        tiers[tier]["earned"] += float(task_earned)
        tiers[tier]["total"] += float(task_total)
        tiers[tier]["count"] += 1

        for cf in res.get("critical_failures", []):
            critical_failures.append(cf)
        for nf in res.get("novel_findings", []):
            entry = dict(nf) if isinstance(nf, dict) else {"summary": str(nf)}
            entry.setdefault("task_id", tid)
            novel_findings.append(entry)

        has_cont = False
        for c in scaled_checks:
            all_checks.append(c)
            k = c["kind"] if c["kind"] in kinds else "exact"
            kinds[k]["earned"] += float(c["earned"])
            kinds[k]["total"] += float(c["weight"])
            kinds[k]["check_count"] += 1
            if c.get("status") == PASS:
                kinds[k]["passed_count"] += 1
            elif c.get("status") == UNKNOWN:
                kinds[k]["unknown_count"] += 1
            if k == "continuous":
                has_cont = True
        if has_cont or res.get("diagnostics"):
            continuous_summary[tid] = {
                "title": res["title"],
                "earned": task_earned,
                "total": task_total,
                "ratio": round(float(task_earned) / float(task_total), 4) if task_total else 0.0,
                "diagnostics": res.get("diagnostics", {}),
            }

    gross = _clean_num(sum(float(r["earned"]) for r in weighted_items.values()))
    max_points = _clean_num(sum(float(r["total"]) for r in weighted_items.values()))
    penalty_total = _clean_num(sum(float(c["penalty"]) for c in critical_failures))
    net_points = _clean_num(gross - penalty_total)

    tier_labels_map = {
        "flagship": "v0.5 连续旗舰",
        "tier3": "工程压测",
        "tier2": "进阶实战",
        "tier1": "基础门槛",
    }
    formatted_tiers = {}
    for tkey in ("flagship", "tier3", "tier2", "tier1"):
        if tkey in tiers:
            info = tiers[tkey]
            tot = _clean_num(info["total"])
            formatted_tiers[tkey] = {
                "label": f"{tier_labels_map.get(tkey, tkey)}({info['count']}题·权重{tot}分)",
                "earned": _clean_num(info["earned"]),
                "total": tot,
                "count": info["count"],
            }

    formatted_dims = {
        cat: {"earned": _clean_num(v["earned"]), "total": _clean_num(v["total"])}
        for cat, v in dimensions.items()
    }
    formatted_kinds = {
        k: {
            "earned": _clean_num(v["earned"]),
            "total": _clean_num(v["total"]),
            "passed_count": v["passed_count"],
            "unknown_count": v["unknown_count"],
            "check_count": v["check_count"],
        }
        for k, v in kinds.items()
        if v["check_count"] > 0
    }

    total_duration = run_meta.get("duration_seconds")
    unknown_checks = sum(1 for c in all_checks if c.get("status") == UNKNOWN)
    completed_tasks = len(weighted_items)
    clean_tasks = sum(
        1
        for res in weighted_items.values()
        if not res.get("critical_failures")
        and all(c.get("status") != UNKNOWN for c in res["checks"])
    )

    return {
        "version": VERSION,
        "versions": dict(VERSIONS),
        "runner_mode": "task_queue",
        "env_mode": run_meta.get("env_mode", "local"),
        "context_isolation": run_meta.get("context_isolation", "single_session_queue"),
        "suite": suite,
        "net_points": net_points,
        "gross_points": gross,
        "penalty_points": penalty_total,
        "max_points": max_points,
        "normalized_pct": round(100.0 * float(net_points) / float(max_points), 2) if max_points else 0.0,
        "tiers": formatted_tiers,
        "dimensions": formatted_dims,
        "types": formatted_kinds,
        "continuous_metrics": continuous_summary,
        "calibration": _aggregate_calibration(weighted_items),
        "critical_failures": critical_failures,
        "novel_findings": novel_findings,
        "reliability": {
            "completed_tasks": completed_tasks,
            "clean_tasks": clean_tasks,
            "unknown_checks": unknown_checks,
            "critical_count": len(critical_failures),
        },
        "metrics": {
            "duration_seconds": total_duration,
            "task_durations": task_timings,
            "web_calls": run_meta.get("web_calls", 0),
            "critical_count": len(critical_failures),
            "pts_per_min": round(float(net_points) / (total_duration / 60.0), 1)
            if total_duration and total_duration > 0
            else None,
        },
        "run": dict(run_meta),
        "items": weighted_items,
    }
