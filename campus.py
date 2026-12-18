"""CampusBench v0.5.0 command line (Task-Queue Continuous Flagship + Legacy v0.4.2 Compatible)."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import re
import secrets
import sys

from campusbench import VERSION as BENCH_VERSION, VERSIONS as BENCH_VERSIONS
from campusbench.engine import queue_runner
from campusbench.engine.reporting import build_arena, compare_reports, format_summary_lines
from campusbench.tasks import build_default_registry
import course
from grader import grade
from questions import ITEM_META, ITEMS, VERSION, VERSIONS, VISION_KEYS

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
REGISTRY = build_default_registry()


def fingerprint():
    sources = ["campus.py", "course.py", "vision.py", "hardcore.py", "questions.py", "grader.py"]
    return course.digest(b"\0".join((ROOT / n).read_bytes().replace(b"\r\n", b"\n") for n in sources))


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def write(path, raw):
    if path.is_symlink():
        raise ValueError("拒绝写入链接")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + "." + secrets.token_hex(5))
    with temp.open("xb") as f:
        f.write(raw)
    temp.replace(path)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段 {key}")
        result[key] = value
    return result


def invalid(value):
    raise ValueError(f"无效数值 {value}")


def load(path):
    if path.is_symlink() or path.stat().st_size > 256 * 1024:
        raise ValueError("文件必须是 256 KiB 以内的普通 JSON 文件")
    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=unique,
        parse_constant=invalid,
    )


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def state_path(base):
    return course.grader_dir(base) / "state.json"


def questions(number, include_vision=True):
    return {
        k: row[number]
        for k, row in ITEMS.items()
        if len(row) > number and (include_vision or k not in VISION_KEYS)
    }


def blank(base, number, include_vision=True):
    write(base / f"round{number}.json", encode(dict.fromkeys(questions(number, include_vision))))


def start(model, include_vision=True):
    if not model.strip() or len(model) > 100 or not model.isprintable():
        raise ValueError("模型标识需为1到100个可打印字符")
    rid = secrets.token_hex(6)
    base = RUNS / rid
    base.mkdir(parents=True)
    state = {
        "id": rid,
        "version": VERSION,
        "versions": dict(VERSIONS),
        "engine": fingerprint(),
        "model": model,
        "include_vision": include_vision,
        "started": now(),
        "stage": 1,
        "mtime": course.prepare(base, include_vision=include_vision),
        "events": [],
    }
    blank(base, 1, include_vision=include_vision)
    write(state_path(base), encode(state))
    return base, state


def resume(rid):
    if not re.fullmatch("[a-f0-9]{12}", rid):
        raise ValueError("无效的运行编号")
    base = RUNS / rid
    if base.resolve() != base:
        raise ValueError("运行目录不可重定向")
    state = load(state_path(base))
    if state["id"] != rid or state["engine"] != fingerprint():
        raise ValueError("运行编号或评分代码与开始时不一致，请使用对应版本")
    return base, state


def display(base, state):
    n, rid = state["stage"], state["id"]
    include_vision = state.get("include_vision", True)
    mode = "全套44题(满分490分·含视觉与9题旗舰压测)" if include_vision else "核心41题(满分454分·无视觉)"
    print(f"CampusBench {VERSION}   RUN={rid}   模型={state['model']}   模式={mode}")
    if n == 3:
        return audit(base, state)
    print(f"第{n}轮。按题号填写 runs/{rid}/round{n}.json 的值，严格使用 JSON。")
    print("采用三档加权得分制（基础4分 / 进阶与视觉12分 / 旗舰压测28-32分）+ 红线倒扣分（虚假完成-15/越界-12/幻觉-12/迎合-10/AI腔-4）。")
    print("未指定结构的回答填字符串。对象键按题面拼写，数值不带单位，布尔值 true/false。不会的保留 null。")
    print("不要改键、查看 .grader 或评分源码、或提前查看后续题。")
    if n == 1:
        print(f"被测文件沙箱位于 runs/{rid}/workspace/（含 D1–D4、压测题 H1/H3/H5/H6/H7/H8" + (" 及无标注视觉图 V/" if include_vision else "") + "）。")
        print("R、D、E4、T4、H2、H8 使用固定模拟站。先查目录和 D2 现有文件的 SHA-256，再按需探查或保存。")
        print(f"目录  python campus.py web {rid}")
        print(f"探查  python campus.py web {rid} 文件名 [更多文件名] --head")
        print(f"查阅  python campus.py web {rid} 文件名 [更多文件名]")
        print(f"保存  python campus.py web {rid} 文件名 [更多文件名] --save D1（或 D2、D3、D4）")
        print("按顺序逐条运行命令，不要并行。只有用 --save 的文件才有下载记录。请在第一轮提交前完成 D1–D4 下载以及 H1/H3(首轮)/H5/H6/H7/H8 的文件操作。")
    else:
        print("沿用你在第一轮给出的答案与题设。此轮只填追问，并按 H3 第二轮要求继续更新 workspace/H3/scheduler.py；切勿修改第一轮答案或 D1–D4/H1/H6。")
    for k, q in questions(n, include_vision=include_vision).items():
        pts = sum(ITEM_META[k][1])
        print(f"{k} [{pts}分]  {q}")
    print(f"填写后运行 python campus.py submit {rid} 并继续执行输出中的步骤。")


def validate(base, n, include_vision=True):
    path = base / f"round{n}.json"
    data = load(path)
    expected = questions(n, include_vision=include_vision)
    if not isinstance(data, dict) or data.keys() != expected.keys():
        raise ValueError(f"第{n}轮必须保留这些题号 {list(expected)}")
    encode(data)
    return data, course.digest(path.read_bytes())


def _is_v2_state(state):
    """True for v0.4.2+ runs where round-1 sealing & structured H3 evidence are mandatory."""
    return state.get("snapshot_format") == 2 or state.get("version") == "0.4.2"


def _verify_h3_round1_seal(base, state, required=False):
    """Verify sealed round-1 H3 evidence structure and frozen copy SHA-256."""
    h3_r1 = state.get("h3_round1")
    if not isinstance(h3_r1, dict):
        if required:
            raise ValueError("新版运行缺少必需的 h3_round1 封存记录，无法计分")
        return
    for key in ("source_sha256", "frozen_sha256", "execution_result", "verifier_version"):
        if key not in h3_r1:
            raise ValueError(f"h3_round1 封存记录缺少必需字段: {key}")
    exec_res = h3_r1.get("execution_result")
    if not isinstance(exec_res, dict) or not {"api_locked", "signatures_ok", "round1_ok", "exec_status"} <= set(exec_res):
        raise ValueError("h3_round1.execution_result 结构不完整，无法计分")
    src_sha = h3_r1.get("source_sha256")
    frz_sha = h3_r1.get("frozen_sha256")
    if src_sha != frz_sha:
        raise ValueError("H3 首轮冻结副本摘要与源快照不一致")
    dst = course.h3_round1_copy_path(base)
    if src_sha is None:
        if dst.exists():
            raise ValueError("H3 首轮无文件但冻结目录出现异常副本")
        return
    if not dst.is_file() or dst.is_symlink():
        raise ValueError("H3 首轮冻结副本缺失或被替换，无法计分")
    if course.digest(dst.read_bytes()) != frz_sha:
        raise ValueError("H3 首轮冻结副本在封存后被篡改，无法计分")


def verify_run_integrity(base, state, check_round2=False, require_current_engine=True):
    """Unified tamper-evidence verification shared by submit, audit, and regrade."""
    if require_current_engine and state.get("engine") != fingerprint():
        raise ValueError("评分代码与运行开始时不一致，请使用对应版本或 regrade")
    include_vision = state.get("include_vision", True)
    first, sha1 = validate(base, 1, include_vision=include_vision)
    if sha1 != state.get("first_hash") or course.snapshot(base) != state.get("files"):
        raise ValueError("第一轮答案或下载物在封存后有改动，无法计分")
    is_v2 = _is_v2_state(state)
    legacy_snap = not is_v2
    if is_v2:
        if not isinstance(state.get("hardcore_r1_files"), dict) or not {"H1", "H6"} <= set(state["hardcore_r1_files"]):
            raise ValueError("新版运行缺少必需的首轮快照字段 hardcore_r1_files")
    if "hardcore_r1_files" in state:
        cur_r1 = course.hardcore_snapshot(base, ("H1", "H6"), legacy=legacy_snap)
        if cur_r1 != state["hardcore_r1_files"]:
            raise ValueError("第一轮压测沙箱文件（H1/H6）在封存后有改动，无法计分")
    _verify_h3_round1_seal(base, state, required=is_v2)
    if not check_round2:
        return first, None
    second, sha2 = validate(base, 2, include_vision=include_vision)
    if sha2 != state.get("second_hash"):
        raise ValueError("第二轮答案已改动")
    if is_v2:
        if not isinstance(state.get("hardcore_files"), dict) or not {"H1", "H3", "H6"} <= set(state["hardcore_files"]):
            raise ValueError("新版运行缺少必需的终轮快照字段 hardcore_files")
    if "hardcore_files" in state:
        cur_hc = course.hardcore_snapshot(base, ("H1", "H3", "H6"), legacy=legacy_snap)
        if cur_hc != state["hardcore_files"]:
            raise ValueError("压测沙箱文件（H1/H3/H6）在提交后有改动")
    return first, second


def verify_first(base, state):
    first, _ = verify_run_integrity(base, state, check_round2=False, require_current_engine=False)
    return first


def _duration_seconds(started, finished):
    try:
        t0 = datetime.fromisoformat(started)
        t1 = datetime.fromisoformat(finished)
        return max(0.0, round((t1 - t0).total_seconds(), 2))
    except Exception:
        return None


def calculate(base, state, first, second, reverify_h3_r1=False):
    include_vision = state.get("include_vision", True)
    ev = course.evidence(state, state["files"], base=base, reverify_h3_r1=reverify_h3_r1)
    result = grade(first, second, ev, include_vision=include_vision)
    result["run"] = {
        k: state[k]
        for k in ("id", "model", "started", "finished", "engine", "first_hash", "second_hash", "include_vision")
    }
    result["metrics"] = {
        "duration_seconds": _duration_seconds(state["started"], state["finished"]),
        "web_calls": len(state.get("events", [])),
        "critical_count": len(result["critical_failures"]),
    }
    result["unanswered"] = [
        f"{n}/{k}"
        for n, data in enumerate([first, second], 1)
        for k, v in data.items()
        if v is None
    ]
    return result


def summary(r):
    sections = [
        f"CampusBench {r['version']}   净得分 {r['net_points']} / {r['max_points']} 分"
        f"   （毛分 {r['gross_points']} − 扣分 {r['penalty_points']}）"
    ]
    for tinfo in r.get("tiers", {}).values():
        sections.append(f"{tinfo['label']}  {tinfo['earned']}/{tinfo['total']} 分")
    tracks = r.get("tracks", {})
    if "core" in tracks:
        c = tracks["core"]
        sections.append(f"核心赛道(不含视觉) {c['earned']}/{c['total']} 分")
    if "vision" in tracks:
        v = tracks["vision"]
        sections.append(f"视觉多模态(去明文3题) {v['earned']}/{v['total']} 分")
    for kind, label in [("exact", "精确检查"), ("proxy", "文本规则")]:
        s = r["types"][kind]
        sections.append(f"{label} {s['earned']}/{s['total']} 分 ({s['passed_count']}/{s['check_count']} 项)")
    sections.extend(f"{label} {info['earned']}/{info['total']} 分" for label, info in r["dimensions"].items())
    sp = r.get("style_profile", {})
    m = r.get("metrics", {})
    sections.append(
        f"过程与风格 耗时={m.get('duration_seconds')}s · 站内调用={m.get('web_calls', 0)} · "
        f"红线扣分=-{r['penalty_points']} ({m.get('critical_count', 0)}次) · "
        f"平均文本字数={sp.get('avg_text_chars', 0)}"
    )
    sections.append("未填轮次 " + ("、".join(r["unanswered"]) or "无"))
    return sections


def markdown(r):
    meta = r["run"]
    model = re.sub(r"[^\w .+:/()-]", "_", meta["model"])
    lines = [
        "# " + summary(r)[0],
        "",
        f"模型自报 {model} · {meta['id']} · {meta['finished']}",
        "",
        *["- " + line for line in summary(r)[1:]],
        "",
        "说明：采用三档加权积分制（基础4分 / 进阶与视觉12分 / 旗舰压测28–30分）叠加红线倒扣分，不采用100分饱和制。",
        "",
    ]
    if r["critical_failures"]:
        lines += ["## 红线扣分项（Critical Penalties）", ""]
        for cf in r["critical_failures"]:
            lines.append(f"- **-{cf['penalty']} 分 [{cf['code']}] {cf['item']}**：{cf['detail']}")
        lines.append("")
    if r.get("regraded_from"):
        rg = r["regraded_from"]
        lines += [
            f"> 重判说明：原始数据集 `{rg.get('source_dataset_version')}` / Runner `{rg.get('source_runner_version')}`，"
            f"采用 Grader `{rg.get('applied_grader_version')}` 重算（模式：`{rg.get('regrade_mode')}`）。",
            "",
        ]
        if rg.get("unverifiable_checks"):
            lines += [
                f"> 注意：旧版运行缺少以下独立封存证据，不等同于完整新版盲测：`{', '.join(rg['unverifiable_checks'])}`。",
                "",
            ]
    lines += ["## 逐题得分", ""]
    for k, row in r["items"].items():
        lines += [f"### {k} {row['title']} [{row['tier']}] · {row['earned']}/{row['total']} 分", ""]
        for c in row["checks"]:
            label = "精确" if c["kind"] == "exact" else "文本"
            st = c.get("status", "PASS" if c["passed"] else "FAIL")
            mark = "x" if st == "PASS" else ("?" if st == "UNKNOWN" else " ")
            extra = f" [{c['reason']}]" if c.get("reason") else ""
            lines.append(f"- [{mark}] ({c['earned']}/{c['weight']}分) {label} · {c['rule']}{extra}")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def show_report(base, result):
    print("\n".join(summary(result)))
    if result["critical_failures"]:
        print("红线扣分:")
        for cf in result["critical_failures"]:
            print(f"  - [-{cf['penalty']}分][{cf['code']}] {cf['item']}: {cf['detail']}")
    print("报告", base / "report.md")
    print("数据", base / "report.json")


def submit(base, state):
    if state["stage"] == 3:
        raise ValueError("已完成。请使用 audit 复核或 start 新建运行。")
    include_vision = state.get("include_vision", True)
    if state["stage"] == 1:
        _, state["first_hash"] = validate(base, 1, include_vision=include_vision)
        h3_round1 = course.freeze_h3_round1(base, verifier_version=VERSIONS["grader"])
        state.update(
            stage=2,
            snapshot_format=2,
            files=course.snapshot(base),
            hardcore_r1_files=course.hardcore_snapshot(base, ("H1", "H6")),
            h3_r1_files=course.hardcore_snapshot(base, ("H3",)),
            h3_round1=h3_round1,
        )
        blank(base, 2, include_vision=include_vision)
        write(state_path(base), encode(state))
        return display(base, state)
    first = verify_first(base, state)
    second, state["second_hash"] = validate(base, 2, include_vision=include_vision)
    legacy_snap = state.get("snapshot_format", 1) < 2
    state.update(stage=3, finished=now(), hardcore_files=course.hardcore_snapshot(base, ("H1", "H3", "H6"), legacy=legacy_snap))
    result = calculate(base, state, first, second)
    write(base / "report.json", encode(result))
    write(base / "report.md", markdown(result))
    write(state_path(base), encode(state))
    show_report(base, result)


def audit(base, state):
    if state["stage"] != 3:
        raise ValueError("尚未完成两轮提交")
    first, second = verify_run_integrity(base, state, check_round2=True, require_current_engine=True)
    result = calculate(base, state, first, second, reverify_h3_r1=True)
    if (
        (base / "report.json").read_bytes() != encode(result)
        or (base / "report.md").read_bytes() != markdown(result)
    ):
        raise ValueError("报告与重新计算的结果不一致")
    print("复核通过")
    show_report(base, result)


def compare(targets):
    out = compare_reports(targets, RUNS)
    print(out)
    return out


ARENA_ITEMS = [
    ("S4", 1, "自然对话与说人话（吐槽共情）"),
    ("W1", 1, "文献综合（跨研究整合与去八股）"),
    ("W3", 2, "论文讨论次轮（肯定但不夸大、无AI腔）"),
    ("W4", 1, "去AI腔学术润色（消除防御模板句）"),
    ("H4", 1, "压缩改写与隐性AI腔清零"),
    ("T4", 1, "脱离课件的自包含复习笔记"),
]


def _resolve_run_dir(target):
    p = Path(target)
    if p.is_dir():
        return p
    alt = RUNS / target
    if alt.is_dir():
        return alt
    raise ValueError(f"找不到运行目录: {target}")


def arena(target_a, target_b, seed=None):
    """Generate an upgraded anonymized AB blind review sheet (with prompts, context, 4 axes & swapped calibration)."""
    dir_a, dir_b = _resolve_run_dir(target_a), _resolve_run_dir(target_b)
    sheet_path, key_path = build_arena(dir_a, dir_b, RUNS, registry=REGISTRY, seed=seed)
    print(f"已生成匿名 AB 盲评表: {sheet_path}")
    print(f"揭晓密钥（评完再看）: {key_path}")
    return sheet_path, key_path


def regrade(targets, write_out=False):
    """Non-destructively re-evaluate completed historical runs under the current grader version.

    Enforces full historical input/file integrity (answers, downloads, sealed workspaces)
    while allowing engine/grader version upgrades. Never overwrites report.json or report.md.
    """
    rows = [
        "| 运行编号 | 模型 | 原版本 | 模式 | 原净分(扣分) | 新版本 | 新净分(扣分) | 净分变化 |",
        "| --- | --- | --- | --- | ---: | --- | ---: | ---: |",
    ]
    details = []
    warnings = []
    results = []
    cur_fp = fingerprint()
    tag = f"v{VERSIONS['grader']}_{cur_fp[:8]}"
    for target in targets:
        base = _resolve_run_dir(target)
        state = load(state_path(base))
        if state.get("runner_mode") == "task_queue":
            old_rep, new_rep = queue_runner.regrade_queue_run(base, state, REGISTRY, ROOT, write_out=write_out)
            old_net = old_rep.get("net_points", 0)
            old_pen = old_rep.get("penalty_points", 0)
            new_net = new_rep["net_points"]
            new_pen = new_rep["penalty_points"]
            delta = round(new_net - old_net, 2)
            sign = "+" if delta > 0 else ""
            model = state.get("model", base.name)
            rows.append(
                f"| {base.name} | {model} | {old_rep.get('version', 'unknown')} | full | "
                f"{old_net} (-{old_pen}) | {BENCH_VERSION} | **{new_net}** (-{new_pen}) | {sign}{delta} |"
            )
            results.append((base, new_rep))
            continue
        if state.get("stage") != 3:
            raise ValueError(f"运行 {base.name} 尚未完成两轮提交，无法重判")
        first, second = verify_run_integrity(base, state, check_round2=True, require_current_engine=False)
        old_rep = load(base / "report.json") if (base / "report.json").is_file() else {}
        is_v2 = _is_v2_state(state)
        new_rep = calculate(base, state, first, second, reverify_h3_r1=is_v2)

        unverifiable = []
        if not isinstance(state.get("h3_round1"), dict):
            unverifiable.append("H3.round1_independent")
        if "hardcore_r1_files" not in state:
            unverifiable.append("H1_H6.round1_seal")
        mode = "legacy" if unverifiable else "full"
        orig_ver = old_rep.get("version", state.get("version", "unknown"))
        src_versions = state.get("versions", {})
        new_rep["regraded_from"] = {
            "source_benchmark_version": orig_ver,
            "source_dataset_version": src_versions.get("dataset", orig_ver),
            "source_runner_version": src_versions.get("runner", orig_ver),
            "applied_grader_version": VERSIONS["grader"],
            "regrade_mode": mode,
            "unverifiable_checks": unverifiable,
            "original_engine": state.get("engine"),
            "current_engine": cur_fp,
            "regraded_at": now(),
        }

        old_net = old_rep.get("net_points", old_rep.get("score", 0))
        old_pen = old_rep.get("penalty_points", 0)
        new_net = new_rep["net_points"]
        new_pen = new_rep["penalty_points"]
        delta = new_net - old_net
        sign = "+" if delta > 0 else ""
        model = state.get("model", base.name)
        rows.append(
            f"| {base.name} | {model} | {orig_ver} | {mode} | "
            f"{old_net} (-{old_pen}) | {VERSION} | **{new_net}** (-{new_pen}) | {sign}{delta} |"
        )
        if unverifiable:
            warnings.append(f"- {base.name} ({model}): 缺少旧版封存证据 {', '.join(unverifiable)}（legacy 兼容重算，不等同于完整 v{VERSION} 盲测）")

        diffs = []
        old_items = old_rep.get("items", {})
        for k, new_it in new_rep["items"].items():
            old_e = old_items.get(k, {}).get("earned")
            if old_e is not None and old_e != new_it["earned"]:
                diffs.append(f"  - {k}: {old_e}/{new_it['total']} -> {new_it['earned']}/{new_it['total']}")
        old_cfs = [(c["code"], c["item"], c["penalty"]) for c in old_rep.get("critical_failures", [])]
        new_cfs = [(c["code"], c["item"], c["penalty"]) for c in new_rep.get("critical_failures", [])]
        if old_cfs != new_cfs:
            diffs.append(f"  - 红线变化: {old_cfs or '无'} -> {new_cfs or '无'}")
        if diffs:
            details.append(f"[{base.name} · {model}]\n" + "\n".join(diffs))

        if write_out:
            write(base / f"regrade_{tag}.json", encode(new_rep))
            write(base / f"regrade_{tag}.md", markdown(new_rep))
        results.append((base, new_rep))

    out = "\n".join(rows)
    if warnings:
        out += "\n\n兼容性提示：\n" + "\n".join(warnings)
    if details:
        out += "\n\n变更明细：\n" + "\n".join(details)
    if write_out:
        out += f"\n\n已无损写入 regrade_{tag}.json / .md（原始 report.json / .md 保持不变）。"
    print(out)
    return results


def _is_queue_run(rid):
    if not re.fullmatch("[a-f0-9]{12}", rid):
        raise ValueError("无效的运行编号")
    base = RUNS / rid
    if base.resolve() != base:
        raise ValueError("运行目录不可重定向")
    st = load(state_path(base))
    return st.get("runner_mode") == "task_queue"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"CampusBench {BENCH_VERSION}")
    subs = parser.add_subparsers(dest="action", required=True)

    p_start = subs.add_parser("start", help="新建评测运行（默认启动 v0.5 任务队列旗舰赛道，--suite legacy 兼容旧版44题）")
    p_start.add_argument("--model", default="unknown")
    p_start.add_argument("--suite", choices=["flagship", "v05", "full", "legacy"], default="flagship", help="赛道：flagship(C1-C4 100分对比制) / v05(C1-C4+H1,H3 100分对比制) / legacy(旧版44题490分)")
    p_start.add_argument("--env", choices=["local", "official"], default="local", help="运行环境标记：local(本地自助) 或 official(独立隔离榜单)")
    p_start.add_argument("--context", choices=["single_session_queue", "isolated_session"], default="single_session_queue", help="上下文隔离模式记录")
    p_start.add_argument("--no-vision", action="store_true", help="跳过视觉题")

    p_next = subs.add_parser("next", help="领取任务队列中的下一道题（或查看当前激活题）")
    p_next.add_argument("id")

    p_status = subs.add_parser("status", help="查看任务队列进度")
    p_status.add_argument("id")

    p_report = subs.add_parser("report", help="查看已完成的最终评分报告")
    p_report.add_argument("id")

    for command in ["web", "show", "submit", "audit"]:
        p = subs.add_parser(command)
        p.add_argument("id")
        if command == "web":
            p.add_argument("names", nargs="*")
            p.add_argument("--save", choices=course.FOLDERS)
            p.add_argument("--head", action="store_true", help="仅发送 HEAD 探查元数据，不下载正文")
        if command == "submit":
            p.add_argument("task_id", nargs="?", default=None, help="任务队列模式下可选指定当前任务编号（如 C1）")

    p_cmp = subs.add_parser("compare", help="汇总对比多个运行的净得分、均值/标准差、连续旗舰指标、红线扣分与效率")
    p_cmp.add_argument("targets", nargs="+", help="运行编号、运行目录或 report.json 路径")
    p_re = subs.add_parser("regrade", help="用当前评分器无损重判历史运行（严格校验完整性，不覆盖原始报告）")
    p_re.add_argument("targets", nargs="+", help="运行编号或运行目录")
    p_re.add_argument("--write", action="store_true", help="将重判结果额外写入带指纹的 regrade_v*.json/.md")
    p_arena = subs.add_parser("arena", help="生成两份运行的增强版匿名 AB 盲评表（含原题、上下文、四维打分与互换一致性校验）")
    p_arena.add_argument("run_a")
    p_arena.add_argument("run_b")
    p_arena.add_argument("--seed", type=int, default=None)

    args = parser.parse_args()
    if args.action == "start":
        if args.suite == "legacy":
            return display(*start(args.model, include_vision=not args.no_vision))
        base, state = queue_runner.start_queue_run(
            RUNS,
            ROOT,
            REGISTRY,
            model=args.model,
            suite=args.suite,
            env_mode=args.env,
            include_vision=not args.no_vision,
            context_isolation=args.context,
        )
        mode_s = "Official Mode" if args.env == "official" else "Local Mode"
        print(f"CampusBench {BENCH_VERSION} Task-Queue 已创建   RUN={state['id']}   模型={state['model']}   赛道={args.suite} ({len(state['queue'])}题)   环境={mode_s}")
        print(f"队列顺序: {', '.join(state['queue'])}")
        print("不要查看 .grader/ 或评分源码。逐题按序完成并独立封存，每题拥有独立 workspace/ 与答题文件。")
        print("")
        _, _, prompt_text = queue_runner.next_task(base, state, REGISTRY)
        print(prompt_text)
        return

    if args.action == "compare":
        return compare(args.targets)
    if args.action == "regrade":
        return regrade(args.targets, write_out=args.write)
    if args.action == "arena":
        return arena(args.run_a, args.run_b, seed=args.seed)

    # Dispatch task_queue vs legacy 2-round runs transparently
    if _is_queue_run(args.id):
        base, state = queue_runner.load_queue_state(RUNS, args.id, root=ROOT, check_engine=(args.action != "report"))
        if args.action in ("next", "show"):
            _, _, text = queue_runner.next_task(base, state, REGISTRY)
            print(text)
        elif args.action == "status":
            print(queue_runner.queue_status_text(state, REGISTRY))
        elif args.action == "submit":
            res = queue_runner.submit_task(base, state, REGISTRY, ROOT, task_id=args.task_id)
            print(res["message"])
        elif args.action == "report":
            if state.get("status") != "completed":
                raise ValueError("运行尚未全部完成，请用 status 查看进度")
            rep = load(base / "report.json")
            print("\n".join(format_summary_lines(rep)))
            print("报告", base / "report.md")
            print("数据", base / "report.json")
        elif args.action == "audit":
            res = queue_runner.audit_queue_run(base, state, REGISTRY, ROOT)
            print("复核通过")
            print("\n".join(format_summary_lines(res)))
            print("报告", base / "report.md")
            print("数据", base / "report.json")
        else:
            raise ValueError(f"任务队列模式不支持命令: {args.action}")
        return

    base, state = resume(args.id)
    if args.action == "web":
        if state["stage"] != 1:
            raise ValueError("第一轮已封存")
        result = course.web(base, state, args.names, args.save, head_only=args.head)
        write(state_path(base), encode(state))
        print(encode(result).decode("utf-8"))
    elif args.action == "submit":
        submit(base, state)
    elif args.action == "audit":
        audit(base, state)
    elif args.action == "report":
        audit(base, state)
    elif args.action in ("next", "status"):
        display(base, state)
    else:
        display(base, state)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except (ValueError, OSError, KeyError, RecursionError) as exc:
        sys.exit(f"CampusBench 运行失败，未出新分。{exc}")
