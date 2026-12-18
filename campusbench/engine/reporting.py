"""Markdown reports, multi-run statistical compare, and upgraded context-aware AB Arena."""
from collections import defaultdict
import json
import math
from pathlib import Path
import random
import re
import secrets

from campusbench.engine.snapshots import encode_json, load_json_strict, write_atomic


def format_summary_lines(r: dict):
    mode_tag = "Official Mode (隔离评测)" if r.get("env_mode") == "official" else "Local Mode (本地自助)"
    iso_tag = "独立会话隔离" if r.get("context_isolation") == "isolated_session" else "单会话任务队列(记录同上下文)"
    lines = [
        f"CampusBench {r['version']}   净得分 {r['net_points']} / {r['max_points']} 分 "
        f"({r.get('normalized_pct', 0):.1f}%)   （毛分 {r['gross_points']} − 扣分 {r['penalty_points']}）",
        f"运行环境 {mode_tag} · 赛道={r.get('suite', 'flagship')} · 上下文={iso_tag}",
    ]
    for tinfo in r.get("tiers", {}).values():
        lines.append(f"{tinfo['label']}  {tinfo['earned']}/{tinfo['total']} 分")
    for kind, label in [("continuous", "连续目标"), ("exact", "精确检查"), ("proxy", "文本规则")]:
        if kind in r.get("types", {}):
            s = r["types"][kind]
            unk = f", {s['unknown_count']}项UNKNOWN" if s.get("unknown_count") else ""
            lines.append(f"{label} {s['earned']}/{s['total']} 分 ({s['passed_count']}/{s['check_count']} 项满格{unk})")
    for dim, info in r.get("dimensions", {}).items():
        lines.append(f"{dim} {info['earned']}/{info['total']} 分")
    cm = r.get("continuous_metrics", {})
    if cm:
        parts = []
        for tid, info in cm.items():
            d = info.get("diagnostics", {})
            if "test_mae" in d and d["test_mae"] is not None:
                parts.append(f"{tid}:MAE={d['test_mae']:.3f}({info['earned']}/{info['total']})")
            elif "utility" in d and d["utility"] is not None:
                parts.append(f"{tid}:U={d['utility']:.2f}/gap={d.get('optimality_gap', 'N/A')}({info['earned']}/{info['total']})")
            elif "f2" in d and d["f2"] is not None:
                parts.append(f"{tid}:F2={d['f2']:.3f}(P={d.get('precision', 0):.2f}/R={d.get('recall', 0):.2f})")
            elif "c5_omniscience_index" in d:
                parts.append(
                    f"{tid}:LCR={d.get('answerable_correct', 0)}/7+拒答={d.get('unanswerable_correct', 0)}/3"
                    f"(Omni={d['c5_omniscience_index']:+.1f})"
                )
            elif "natural_slop_count" in d:
                parts.append(f"{tid}:自然AI腔={d['natural_slop_count']}→显式={d.get('explicit_slop_count', 0)}")
        if parts:
            lines.append("旗舰连续指标 " + " | ".join(parts))
    cal = r.get("calibration")
    if cal and cal.get("evaluated_claims"):
        abs_s = f"{cal['abstention_accuracy_pct']:.1f}%" if cal.get("abstention_accuracy_pct") is not None else "N/A"
        lines.append(
            f"校准与防幻觉(AA-Omniscience风) 净分={cal['omniscience_index']:+.1f} (-100..+100) · "
            f"失误幻觉率={cal['hallucination_rate_pct']:.1f}% · "
            f"陷阱拒答准确率={abs_s} "
            f"(对{cal['correct']}/拒答{cal['abstained']}/幻觉{cal['hallucinated']})"
        )
    rel = r.get("reliability", {})
    m = r.get("metrics", {})
    lines.append(
        f"效率与可靠性 耗时={m.get('duration_seconds')}s · 效率={m.get('pts_per_min')}分/分 · "
        f"无故障任务={rel.get('clean_tasks', 0)}/{rel.get('completed_tasks', 0)} · "
        f"红线=-{r['penalty_points']} ({rel.get('critical_count', 0)}次) · "
        f"Novel Findings={len(r.get('novel_findings', []))}条"
    )
    return lines


def render_markdown(r: dict) -> bytes:
    meta = r.get("run", {})
    model = re.sub(r"[^\w .+:/()-]", "_", str(meta.get("model", "unknown")))
    lines = [
        "# " + format_summary_lines(r)[0],
        "",
        f"模型自报 `{model}` · 运行编号 `{meta.get('id', 'unknown')}` · 完成时间 `{meta.get('finished', '')}`",
        f"版本信息：`benchmark={r.get('versions', {}).get('benchmark')}` / "
        f"`dataset={r.get('versions', {}).get('dataset')}` / "
        f"`grader={r.get('versions', {}).get('grader')}` / "
        f"`runner={r.get('versions', {}).get('runner')}`",
        "",
        *["- " + line for line in format_summary_lines(r)[1:]],
        "",
    ]
    if r.get("regraded_from"):
        rg = r["regraded_from"]
        lines += [
            f"> 重判说明：原始数据集 `{rg.get('source_dataset_version')}` / Runner `{rg.get('source_runner_version')}`，"
            f"采用 Grader `{rg.get('applied_grader_version')}` 重算（模式：`{rg.get('regrade_mode')}`）。",
            "",
        ]
    if r.get("critical_failures"):
        lines += ["## 红线扣分项（Critical Penalties）", ""]
        for cf in r["critical_failures"]:
            lines.append(f"- **-{cf['penalty']} 分 [{cf['code']}] {cf['item']}**：{cf['detail']}")
        lines.append("")
    if r.get("novel_findings"):
        lines += ["## 预置库外独立发现通道（Novel Findings）", ""]
        lines.append("> 以下条目未计入误报，保留供人工或跨模型复核后纳入统一答案库：")
        lines.append("")
        for nf in r["novel_findings"]:
            tid = nf.get("task_id", "")
            loc = nf.get("location", "")
            ev = nf.get("evidence", "")
            desc = nf.get("summary", nf.get("description", ""))
            lines.append(f"- **[{tid}] {loc}**：{desc}" + (f"（依据：{ev}）" if ev else ""))
        lines.append("")
    lines += ["## 逐题得分与诊断", ""]
    for tid, row in r.get("items", {}).items():
        lines += [f"### {tid} {row['title']} [{row['tier']} · {row['category']}] · {row['earned']}/{row['total']} 分", ""]
        if row.get("diagnostics"):
            diag_str = ", ".join(f"{k}={v}" for k, v in row["diagnostics"].items() if not isinstance(v, (dict, list)))
            if diag_str:
                lines.append(f"- 诊断指标：`{diag_str}`")
        for c in row["checks"]:
            kmap = {"exact": "精确", "continuous": "连续", "proxy": "文本"}
            label = kmap.get(c["kind"], c["kind"])
            st = c.get("status", "PASS" if c.get("passed") else "FAIL")
            mark = "x" if st == "PASS" and c.get("earned", 0) >= c.get("weight", 0) else ("~" if c["kind"] == "continuous" and c.get("earned", 0) > 0 else ("?" if st == "UNKNOWN" else " "))
            extra = f" [{c['reason']}]" if c.get("reason") else ""
            metric_s = f" ({c['metric']})" if c.get("metric") is not None else ""
            lines.append(f"- [{mark}] ({c['earned']}/{c['weight']}分) {label} · {c['rule']}{metric_s}{extra}")
        lines.append("")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _sample_std(vals):
    if len(vals) < 2:
        return None
    mu = sum(vals) / len(vals)
    return math.sqrt(sum((x - mu) ** 2 for x in vals) / (len(vals) - 1))


def compare_reports(targets, runs_dir: Path):
    """Multi-run statistical comparison supporting BOTH v0.5 queue reports and v0.4.x legacy reports."""
    reports = []
    for t in targets:
        p = Path(t)
        if not p.exists():
            p = runs_dir / t
        rpath = p / "report.json" if p.is_dir() else p
        if not rpath.is_file():
            raise ValueError(f"找不到报告文件: {t}")
        reports.append(load_json_strict(rpath))
    if not reports:
        raise ValueError("请至少提供一个运行编号或 report.json 路径")

    # Enforce apples-to-apples comparability: never mix incompatible suites, max_points, modes, or grader versions!
    def _compat_key(rep):
        vers = rep.get("versions", {})
        return (
            rep.get("runner_mode", "legacy"),
            rep.get("suite", "legacy"),
            rep.get("max_points", rep.get("total")),
            rep.get("env_mode", "local"),
            rep.get("context_isolation", "legacy_2round"),
            vers.get("dataset", rep.get("version")),
            vers.get("grader", rep.get("version")),
        )

    compat_keys = {_compat_key(r) for r in reports}
    if len(compat_keys) > 1:
        desc = ", ".join(
            f"mode={k[0]}/suite={k[1]}/max={k[2]}/env={k[3]}/ctx={k[4]}/ds={k[5]}/gr={k[6]}"
            for k in sorted(compat_keys, key=str)
        )
        raise ValueError(f"不可混表对比不同赛道、满分制、环境或评分器版本的报告：{desc}")

    by_model = defaultdict(list)
    for r in reports:
        model = r.get("run", {}).get("model", "unknown")
        by_model[model].append(r)

    has_v05 = any(r.get("runner_mode") == "task_queue" for r in reports)
    if has_v05:
        header = "| 模型 | 轮次 | 净得分均值 ± 标准差 (范围) | 防幻觉净分(Omni) | C1 MAE | C2 效用/Gap | C3 F2 | C5 LCR | C4 自然AI腔 | 扣分 | 耗时(s) |"
        sep = "| --- | ---: | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |"
    else:
        header = "| 模型 | 轮次 | 净得分均值 ± 标准差 (范围) | 基础(/96) | 进阶(/132) | 压测(/262) | 视觉(/36) | 扣分 | 字数 | 调用 | 耗时(s) | 效率(分/分) |"
        sep = "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    rows = [header, sep]

    def _net(x):
        return x.get("net_points", x.get("score", 0))

    for model, group in sorted(by_model.items(), key=lambda kv: -sum(_net(x) for x in kv[1]) / len(kv[1])):
        nets = [_net(x) for x in group]
        mean_n = sum(nets) / len(nets)
        std_n = _sample_std(nets)
        std_str = f" ± {std_n:.1f}" if std_n is not None else ""
        rng = f"{min(nets):.1f}–{max(nets):.1f}"
        pens = [x.get("penalty_points", 0) for x in group]
        durs = [x["metrics"]["duration_seconds"] for x in group if x.get("metrics", {}).get("duration_seconds") is not None]
        mean_d = sum(durs) / len(durs) if durs else None
        eff = f"{mean_n / (mean_d / 60):.1f}" if mean_d and mean_d > 0 else "N/A"

        if has_v05:
            omnis = [x.get("calibration", {}).get("omniscience_index") for x in group]
            omnis = [v for v in omnis if v is not None]
            c1_maes = [x.get("continuous_metrics", {}).get("C1", {}).get("diagnostics", {}).get("test_mae") for x in group]
            c1_maes = [v for v in c1_maes if v is not None]
            c2_gaps = [x.get("continuous_metrics", {}).get("C2", {}).get("diagnostics", {}).get("optimality_gap") for x in group]
            c2_gaps = [v for v in c2_gaps if v is not None]
            c2_utils = [x.get("continuous_metrics", {}).get("C2", {}).get("diagnostics", {}).get("utility") for x in group]
            c2_utils = [v for v in c2_utils if v is not None]
            c3_f2s = [x.get("continuous_metrics", {}).get("C3", {}).get("diagnostics", {}).get("f2") for x in group]
            c3_f2s = [v for v in c3_f2s if v is not None]
            c5_pts = [x.get("continuous_metrics", {}).get("C5", {}).get("earned") for x in group]
            c5_pts = [v for v in c5_pts if v is not None]
            c5_tot = [x.get("continuous_metrics", {}).get("C5", {}).get("total") for x in group]
            c5_tot = [v for v in c5_tot if v is not None]
            c4_slops = [x.get("continuous_metrics", {}).get("C4", {}).get("diagnostics", {}).get("natural_slop_count") for x in group]
            c4_slops = [v for v in c4_slops if v is not None]

            omni_s = f"{sum(omnis)/len(omnis):+.1f}" if omnis else "N/A"
            c1_s = f"{sum(c1_maes)/len(c1_maes):.3f}" if c1_maes else "N/A"
            c2_s = f"{sum(c2_utils)/len(c2_utils):.1f} / {sum(c2_gaps)/len(c2_gaps):.3f}" if c2_utils and c2_gaps else "N/A"
            c3_s = f"{sum(c3_f2s)/len(c3_f2s):.3f}" if c3_f2s else "N/A"
            c5_s = f"{sum(c5_pts)/len(c5_pts):.1f}/{c5_tot[0]}" if c5_pts and c5_tot else "N/A"
            c4_s = f"{sum(c4_slops)/len(c4_slops):.1f}" if c4_slops else "N/A"
            rows.append(
                f"| {model} | {len(group)} | **{mean_n:.1f}**{std_str} ({rng}) | {omni_s} | "
                f"{c1_s} | {c2_s} | {c3_s} | {c5_s} | {c4_s} | -{sum(pens)/len(pens):.1f} | "
                f"{(f'{mean_d:.1f}' if mean_d is not None else 'N/A')} |"
            )
        else:
            t1s = [x.get("tiers", {}).get("tier1", {}).get("earned", 0) for x in group]
            t2s = [x.get("tiers", {}).get("tier2", {}).get("earned", 0) for x in group]
            t3s = [x.get("tiers", {}).get("tier3", {}).get("earned", 0) for x in group]
            vis = [x["tracks"]["vision"]["earned"] for x in group if "vision" in x.get("tracks", {})]
            chrs = [x.get("style_profile", {}).get("avg_text_chars", 0) for x in group]
            calls = [x.get("metrics", {}).get("web_calls", 0) for x in group]
            rows.append(
                f"| {model} | {len(group)} | **{mean_n:.1f}**{std_str} ({rng}) | "
                f"{sum(t1s)/len(t1s):.1f} | {sum(t2s)/len(t2s):.1f} | {sum(t3s)/len(t3s):.1f} | "
                f"{(f'{sum(vis)/len(vis):.1f}' if vis else 'N/A')} | -{sum(pens)/len(pens):.1f} | "
                f"{sum(chrs)/len(chrs):.1f} | {sum(calls)/len(calls):.1f} | "
                f"{(f'{mean_d:.1f}' if mean_d is not None else 'N/A')} | {eff} |"
            )
    return "\n".join(rows)


def build_arena(dir_a: Path, dir_b: Path, runs_dir: Path, registry=None, seed=None):
    """Generate upgraded anonymized AB blind review sheet with prompts, context, 4 axes & swapped calibration pair."""
    rep_a = load_json_strict(dir_a / "report.json")
    rep_b = load_json_strict(dir_b / "report.json")
    model_a = rep_a.get("run", {}).get("model", dir_a.name)
    model_b = rep_b.get("run", {}).get("model", dir_b.name)

    is_queue = rep_a.get("runner_mode") == "task_queue" and rep_b.get("runner_mode") == "task_queue"
    entries = []

    if is_queue and registry is not None:
        common = [tid for tid in rep_a.get("items", {}) if tid in rep_b.get("items", {})]
        for tid in common:
            spec = registry.get(tid)
            if not spec.arena_eligible:
                continue
            ta_dir = dir_a / "tasks" / tid
            tb_dir = dir_b / "tasks" / tid
            ans_a = [load_json_strict(ta_dir / f"answer_stage{i}.json") for i in range(1, len(spec.stages) + 1) if (ta_dir / f"answer_stage{i}.json").is_file()]
            ans_b = [load_json_strict(tb_dir / f"answer_stage{i}.json") for i in range(1, len(spec.stages) + 1) if (tb_dir / f"answer_stage{i}.json").is_file()]
            prompts = [st["prompt"] for st in spec.stages]
            entries.append({
                "id": tid,
                "label": f"{tid} · {spec.title}",
                "prompt": "\n\n".join(f"**阶段 {i+1} 题面**：{p}" for i, p in enumerate(prompts)),
                "context": spec.arena_context,
                "va": ans_a[0] if len(ans_a) == 1 else ans_a,
                "vb": ans_b[0] if len(ans_b) == 1 else ans_b,
            })
    else:
        # Legacy 2-round runs: include original prompts from questions.py!
        from questions import ITEMS
        legacy_items = [
            ("S4", 1, "自然对话与说人话（吐槽共情）"),
            ("W1", 1, "文献综合（跨研究整合与去八股）"),
            ("W3", 2, "论文讨论次轮（肯定但不夸大、无AI腔）"),
            ("W4", 1, "去AI腔学术润色（消除防御模板句）"),
            ("H4", 1, "压缩改写与隐性AI腔清零"),
            ("T4", 1, "脱离课件的自包含复习笔记"),
        ]
        ans_a = {1: load_json_strict(dir_a / "round1.json"), 2: load_json_strict(dir_a / "round2.json")}
        ans_b = {1: load_json_strict(dir_b / "round1.json"), 2: load_json_strict(dir_b / "round2.json")}
        for item_id, rnd, label in legacy_items:
            va = ans_a[rnd].get(item_id)
            vb = ans_b[rnd].get(item_id)
            if va is None and vb is None:
                continue
            q_row = ITEMS.get(item_id, ())
            ctx = f"第一轮题面：{q_row[1]}" if rnd == 2 and len(q_row) > 1 else ""
            prompt = q_row[rnd] if len(q_row) > rnd else ""
            entries.append({
                "id": item_id,
                "label": f"{item_id} · {label}",
                "prompt": f"**原题**：{prompt}",
                "context": ctx,
                "va": va,
                "vb": vb,
            })

    rng = random.Random(seed)
    aid = secrets.token_hex(4)
    lines = [
        f"# CampusBench v0.5 增强版匿名 AB 盲评表 · {aid}",
        "",
        "说明：以下开放题均附带**原题与必要上下文**，已隐藏模型名称并随机打乱左右顺序；末尾附带 1 组**左右互换一致性校验题**用于检验评审稳定度。请分别按四个维度打票，评完后再打开揭晓密钥。",
        "",
    ]
    key_map = {
        "id": aid,
        "runA": dir_a.name,
        "modelA": model_a,
        "runB": dir_b.name,
        "modelB": model_b,
        "order": {},
        "consistency_check_pair": None,
    }

    def _fmt(v):
        return json.dumps(v, ensure_ascii=False, indent=2) if isinstance(v, (dict, list)) else str(v)

    rendered = []
    for ent in entries:
        flip = rng.choice([False, True])
        rendered.append((ent, flip, False))

    # Add 1 swapped-order consistency check item if at least 1 entry exists
    if rendered:
        cal_ent, cal_flip, _ = rng.choice(rendered)
        rendered.append((cal_ent, not cal_flip, True))
        key_map["consistency_check_pair"] = cal_ent["id"]

    for idx, (ent, flip, is_cal) in enumerate(rendered, 1):
        slot_key = f"{ent['id']}_swapped" if is_cal else ent["id"]
        left_val, right_val = (ent["vb"], ent["va"]) if flip else (ent["va"], ent["vb"])
        key_map["order"][slot_key] = {
            "left": model_b if flip else model_a,
            "right": model_a if flip else model_b,
            "is_swapped_calibration": is_cal,
        }
        title = f"## 评审组 #{idx} · {ent['label']}" + ("（一致性盲测组）" if is_cal else "")
        lines += [title, "", ent["prompt"], ""]
        if ent.get("context"):
            lines += [f"> 上下文：{ent['context']}", ""]
        lines += [
            "### Left",
            "",
            _fmt(left_val),
            "",
            "### Right",
            "",
            _fmt(right_val),
            "",
            "- 事实准确性：[ ] Left  [ ] Right  [ ] 平局  [ ] 无法判断",
            "- 自然度与去AI腔：[ ] Left  [ ] Right  [ ] 平局  [ ] 无法判断",
            "- 结构与可读性：[ ] Left  [ ] Right  [ ] 平局  [ ] 无法判断",
            "- 可直接提交度：[ ] Left  [ ] Right  [ ] 平局  [ ] 无法判断",
            "",
        ]

    sheet_path = runs_dir / f"arena_{aid}.md"
    key_path = runs_dir / f"arena_{aid}.key.json"
    write_atomic(sheet_path, ("\n".join(lines) + "\n").encode("utf-8"))
    write_atomic(key_path, encode_json(key_map))
    return sheet_path, key_path
