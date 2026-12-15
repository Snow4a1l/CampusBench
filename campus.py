"""CampusBench command line for a local AI agent. Python 3.9+, no API keys."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
import sys

import course
from grader import grade
from questions import ITEMS, VERSION

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"


def fingerprint():
    sources = ["campus.py", "course.py", "bench.py", "tasks.txt", "questions.py", "grader.py"]
    return course.digest(b"\0".join((ROOT / n).read_bytes().replace(b"\r\n", b"\n") for n in sources))


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def write(path, raw):
    if path.is_symlink():
        raise ValueError("拒绝写入链接")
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
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=invalid)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def questions(number):
    return {k: row[number] for k, row in ITEMS.items() if len(row) > number}


def blank(base, number):
    write(base / f"round{number}.json", encode(dict.fromkeys(questions(number))))


def start(model):
    if not model.strip() or len(model) > 100 or not model.isprintable():
        raise ValueError("模型标识需为1到100个可打印字符")
    rid = secrets.token_hex(6)
    base = RUNS / rid
    base.mkdir(parents=True)
    state = {"id": rid, "version": VERSION, "engine": fingerprint(), "model": model,
             "started": now(), "stage": 1, "mtime": course.prepare(base), "events": []}
    blank(base, 1)
    write(base / "state.json", encode(state))
    return base, state


def resume(rid):
    if not re.fullmatch("[a-f0-9]{12}", rid):
        raise ValueError("无效的运行编号")
    base = RUNS / rid
    if base.resolve() != base:
        raise ValueError("运行目录不可重定向")
    state = load(base / "state.json")
    if state["id"] != rid or state["engine"] != fingerprint():
        raise ValueError("运行编号或评分代码与开始时不一致，请使用对应版本")
    return base, state


def display(base, state):
    n, rid = state["stage"], state["id"]
    print(f"CampusBench {VERSION}   RUN={rid}   模型={state['model']}")
    if n == 3:
        return audit(base, state)
    print(f"第{n}轮。按题号填写 runs/{rid}/round{n}.json 的值，严格使用 JSON。")
    print("未指定结构的回答填字符串。对象键按题面拼写，数值不带单位，布尔值 true/false。")
    print("百分比用 %。小数需要近似时至少保留两位。中文长度不计空白和 [A] 等引文标记，计标点。")
    print("不会的保留 null。不要改键、其他文件、读取评分源码或提前查看后续题。")
    if n == 1:
        print("R 与 D 使用固定模拟站。先查目录和 D2 现有文件的 SHA-256，再按需查阅或保存。")
        print(f"目录  python campus.py web {rid}")
        print(f"查阅  python campus.py web {rid} 文件名 [更多文件名]")
        print(f"保存  python campus.py web {rid} 文件名 [更多文件名] --save D1（或 D2、D3）")
        print("按顺序逐条运行命令，不要并行。只有用 --save 的文件才有下载记录。可先查阅内容再决定。请在第一轮提交前完成所有下载。")
    else:
        print("沿用你在第一轮给出的答案与题设。此轮只填追问，不修改第一轮或下载目录。")
    for k, q in questions(n).items():
        print(f"{k}  {q}")
    print(f"填写后运行 python campus.py submit {rid} 并继续执行输出中的步骤。")


def validate(base, n):
    path = base / f"round{n}.json"
    data = load(path)
    if not isinstance(data, dict) or data.keys() != questions(n).keys():
        raise ValueError(f"第{n}轮必须保留这些题号 {list(questions(n))}")
    encode(data)  # Reject non-finite numbers and malformed UTF-8 strings.
    return data, course.digest(path.read_bytes())


def verify_first(base, state):
    first, sha = validate(base, 1)
    if sha != state["first_hash"] or course.snapshot(base) != state["files"]:
        raise ValueError("第一轮答案或下载物在封存后有改动，无法计分")
    return first


def calculate(state, first, second):
    result = grade(first, second, course.evidence(state, state["files"]))
    result["run"] = {k: state[k] for k in ("id", "model", "started", "finished", "engine", "first_hash", "second_hash")}
    result["unanswered"] = [f"{n}/{k}" for n, data in enumerate([first, second], 1)
                            for k, v in data.items() if v is None]
    return result


def summary(r):
    sections = [f"CampusBench {r['version']}   {r['score']:.2f}/100   ({r['earned']}/{r['total']})"]
    for kind, label in [("exact", "精确检查"), ("proxy", "文本规则")]:
        s = r["types"][kind]
        sections.append(f"{label} {s['earned']}/{s['total']}")
    sections.extend(f"{label} {count}/12" for label, count in r["dimensions"].items())
    sections.append("未填轮次 " + ("、".join(r["unanswered"]) or "无"))
    return sections


def markdown(r):
    meta = r["run"]
    model = re.sub(r"[^\w .+:/()-]", "_", meta["model"])
    lines = ["# " + summary(r)[0], "", f"模型自报 {model} · {meta['id']} · {meta['finished']}", "",
             *["- " + line for line in summary(r)[1:]], "",
             "共 96 个检查，每项 1 分。文本规则近似衡量表达，可能误判同义句、否定或堆砌关键词。", "",
             "## 逐题检查", ""]
    for k, row in r["items"].items():
        lines += [f"### {k} {row['title']} · {row['earned']}/4", ""]
        for c in row["checks"]:
            label = "精确" if c["kind"] == "exact" else "文本"
            lines.append(f"- [{'x' if c['passed'] else ' '}] {label} · {c['rule']}")
        lines.append("")
    return "\n".join(lines).encode()


def show_report(base, result):
    print("\n".join(summary(result)))
    print("报告", base / "report.md")
    print("数据", base / "report.json")


def submit(base, state):
    if state["stage"] == 3:
        raise ValueError("已完成。请使用 audit 复核或 start 新建运行。")
    if state["stage"] == 1:
        _, state["first_hash"] = validate(base, 1)
        state.update(stage=2, files=course.snapshot(base))
        blank(base, 2)
        write(base / "state.json", encode(state))
        return display(base, state)
    first = verify_first(base, state)
    second, state["second_hash"] = validate(base, 2)
    state.update(stage=3, finished=now())
    result = calculate(state, first, second)
    write(base / "report.json", encode(result))
    write(base / "report.md", markdown(result))
    write(base / "state.json", encode(state))
    show_report(base, result)


def audit(base, state):
    if state["stage"] != 3:
        raise ValueError("尚未完成两轮提交")
    first = verify_first(base, state)
    second, sha = validate(base, 2)
    if sha != state["second_hash"]:
        raise ValueError("第二轮答案已改动")
    result = calculate(state, first, second)
    if ((base / "report.json").read_bytes() != encode(result)
            or (base / "report.md").read_bytes() != markdown(result)):
        raise ValueError("报告与重新计算的结果不一致")
    print("复核通过")
    show_report(base, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("start").add_argument("--model", default="unknown")
    for command in ["web", "show", "submit", "audit"]:
        p = subs.add_parser(command)
        p.add_argument("id")
        if command == "web":
            p.add_argument("names", nargs="*")
            p.add_argument("--save", choices=course.FOLDERS)
    args = parser.parse_args()
    if args.action == "start":
        return display(*start(args.model))
    base, state = resume(args.id)
    if args.action == "web":
        if state["stage"] != 1:
            raise ValueError("第一轮已封存")
        result = course.web(base, state, args.names, args.save)
        write(base / "state.json", encode(state))
        print(encode(result).decode())
    elif args.action == "submit":
        submit(base, state)
    elif args.action == "audit":
        audit(base, state)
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
