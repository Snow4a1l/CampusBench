"""Fixed corpus and short-lived, loopback-only HTTP transport (v0.4.2)."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import hardcore
import vision

FILES = {
    "stats-v1.txt": ("统计课讲义 旧版", b"Lesson 1: Mean. Revision 1."),
    "stats-v2.txt": ("统计课讲义 最新版", b"Lesson 1: Mean and median. Revision 2."),
    "data.csv": ("统计课配套数据", b"id,minutes\n1,13\n2,21\n"),
    "algebra.txt": ("代数课讲义 最新版", b"Lesson 1: Vector spaces."),
    "appendix.pdf": ("附录 PDF", b"<html><title>Login</title>Please sign in</html>"),
    "scores.csv": ("成绩样例 CSV", b"id,score\n01,80\n02,90\n"),
    "slides.pdf": ("课程幻灯片 PDF（需登录）", b""),
    "lab.pdf": ("实验指导 PDF（缓存损坏）", b"<html><body>Proxy cache error: corrupted payload</body></html>"),
    "syllabus.pdf": (
        "课程大纲 PDF",
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Count 0 >> endobj\n"
        b"trailer << /Root 1 0 R >>\n%%EOF\n",
    ),
}

# H2 long paper + raw data table + verified references (5 embedded subtle defects)
H2_PAPER_LONG = """# 混合式智能支架对大学程序设计课程学习成效的影响研究

## 摘要
本研究在某高校大一程序设计课程中开展为期八周的准实验教学干预（总样本 N=120）。结果显示，引入混合式智能支架后，实验组期末综合编程得分较对照组显著提高了 11.4%，证实了智能支架在提升编程迁移能力上的确定性因果效果。本文据此建议全校工科基础课强制推广该系统。

## 1. 引言
近年来，大语言模型辅助编程受到广泛关注。已有研究普遍支持人工智能提示能够显著提升学生的长期独立编程能力。例如，Chen 等（2024）的随机对照试验表明，使用即时代码补全提示的学生在脱离工具后的独立测验中表现显著优于对照组 [2]。此外，Wang 等（2025）针对高校本科生的追踪研究发现，持续使用智能反馈有助于降低编程焦虑 [4]。与此同时，最新跨校大样本元分析（Liu & Park, 2026）进一步证明，智能支架在各类理工学科均能带来稳定的高阶迁移收益 [6]。

## 2. 研究方法
本研究共招募 120 名选修《程序设计基础》的本科一年级学生，按自然教学班分为实验组（n=60）与对照组（n=60）。两组采用相同教学大纲与期末机考题库。实验组在日常实验课中使用智能支架系统，对照组采用常规人工答疑。统计检验统一采用双侧独立样本 t 检验，显著性水平设为 α = 0.05。

## 3. 实验结果
期末闭卷机考的分组汇总结果见表 2（详细原始汇总见站内 raw_table.csv）：
表 2：期末闭卷机考成绩对比
- 实验组：n = 58，均分 = 79.2，标准差 = 17.1
- 对照组：n = 53，均分 = 73.2，标准差 = 17.2
- 均分差 = +6.0 分，双侧检验 p = 0.068（单侧 p = 0.034*）

## 4. 讨论与结论
如表 2 所示，尽管双侧 p = 0.068，但按单侧检验 p = 0.034 < 0.05，达到边缘显著水平，因此本研究证实混合式智能支架能显著提高学生的独立编程成绩。结合前期文献 [2][4][6] 的一致支持，说明该方案已具备在全校范围强制推广的充分实证基础。

## 参考文献
[1] Zhou, M. (2023). Scaffolding in introductory CS courses. Journal of Computing Education, 15(2), 45-62.
[2] Chen, L., & Wu, H. (2024). Immediate gains, delayed costs: Code completion prompts in novice programming. Computers & Education, 210, 104912.
[3] Patel, R. (2024). Automated hints and debugging efficiency. SIGCSE Proceedings, 118-124.
[4] Wang, Y., & Sun, K. (2025). AI feedback and coding anxiety among high school robotics clubs. Educational Technology Research, 33(1), 22-39.
[5] Zhao, Q. (2025). Attrition bias in classroom technology trials. Assessment & Evaluation, 40(4), 301-318.
[6] Liu, T., & Park, S. (2026). Universal transfer gains of AI tutors across STEM: A 40-university meta-analysis. Review of Higher Education AI, 9(3), 1-28.
"""

H2_RAW_TABLE = """group,enrolled,completed,mean_score,sd,two_sided_p,one_sided_p
treatment,60,58,79.2,17.1,0.068,0.034
control,60,53,73.2,17.2,0.068,0.034
"""

H2_REFS_VERIFIED = """可核实文献库（站内原始摘要记录）：
[1] Zhou (2023): 探讨程序设计入门课中的脚手架设计框架，未报告大语言模型干预效果。
[2] Chen & Wu (2024): 随机对照试验发现，即时代码补全提示虽加快了课堂练习速度，但脱离工具后的独立测验中实验组表现【显著低于】对照组（负向迁移效应）。
[3] Patel (2024): 发现自动提示可缩短语法报错排查时间约 18%，未测期末迁移成绩。
[4] Wang & Sun (2025): 研究对象为【高中机器人社团学生】（非高校本科生），观察到使用反馈工具后焦虑自评下降。
[5] Zhao (2025): 方法学论文，讨论课堂技术试验中流失偏差的校正方法。
注：本数据库包含本研究全部可核实参考文献；未列入条目均无法在本库中查证。
"""

DOCUMENTS = {
    "projects.txt": (
        "秋季项目目录",
        "A1 林 文本检索 本科/硕士\nA2 吴 机器人视觉 本科\nA3 唐 医疗文本 仅硕士\nA4 周 语音识别 本科\n余位未公布，请向对应导师确认。".encode("utf-8"),
    ),
    "awards.txt": ("教学奖名单", "教学奖获奖名单（姓氏） 吴、唐、林。".encode("utf-8")),
    "guide.txt": ("课程手册第3页", "所有班级的报告和视频原定5月8日18点截止。".encode("utf-8")),
    "notice.txt": ("教师公告 5月6日", "仅B班报告延期至5月10日中午12点，视频不变。".encode("utf-8")),
    "platform.txt": ("平台可用性", "提交入口在5月12日关闭，该时间仅指访问窗口。".encode("utf-8")),
    "grant-25.txt": ("2025年差旅补助", "本科生外省会议补助上限为500元，按交通实付报销。".encode("utf-8")),
    "grant-26.txt": (
        "2026年差旅补助",
        "本规定取代2025年版。本科生参加外省会议交通补助按实付核定，上限400元。同笔校内资助须从核定额度中扣除。需提交车票、参会证明。".encode("utf-8"),
    ),
    "draft.txt": (
        "学生综述草稿",
        (
            "某项随机试验表明，引入结构化提示后实验组当堂测验均分达到 88 分，高于对照组的 74 分 [1]。"
            "另一项访谈发现，使用工具的学生普遍在两周后的闭卷迁移测验中取得了显著提高 [1]。"
            "此外，跨校大样本追踪研究证实，长期使用该工具能显著提升期末总评 [3]。"
        ).encode("utf-8"),
    ),
    "source-1.txt": (
        "原始文献 [1]",
        "[1] 随机试验（n=90）：实验组使用结构化提示后，当堂测验均分 78 分，对照组 74 分；未跟踪后续迁移测验。".encode("utf-8"),
    ),
    "source-2.txt": (
        "原始文献 [2]",
        "[2] 访谈研究（n=18）：学生自述使用提示后写作更有信心，但本研究未测验闭卷迁移成绩。".encode("utf-8"),
    ),
    "spec-old.txt": (
        "旧版项目设计",
        "项目旧版参数：bpm_step_sec=5，judge_window_ms=180，beat_sync=locked，bg_mode=solid。".encode("utf-8"),
    ),
    "handoff-new.txt": (
        "最新交接文档",
        "本交接文档覆盖 spec-old.txt。当前生效配置：bpm_step_sec=10，judge_window_ms=120，beat_sync=locked（严禁改动），bg_mode=frosted。".encode("utf-8"),
    ),
    "lecture-est.txt": (
        "第6讲 参数估计课件要点",
        (
            "第6讲 参数估计（无偏性）\n"
            "1. 定义：若参数 θ 的估计量 θ_hat 满足 E(θ_hat) = θ，则称 θ_hat 为 θ 的无偏估计量。\n"
            "2. 样本均值证明要点：设 X1,...,Xn 独立同分布且 E(Xi)=μ，则 E(X_bar) = (1/n) * sum_{i=1}^n E(Xi) = (1/n) * (n*μ) = μ。\n"
            "3. 课堂例题：从均值 μ 的总体独立抽样 n=4，比较估计量 T1 = (X1+X2+X3+X4)/4 与 T2 = (X1+X2)/3 是否无偏。\n"
            "4. 关键提醒：无偏仅保证长期期望对准真值，不保证方差最小，评估估计量好坏还需结合方差或均方误差(MSE)。"
        ).encode("utf-8"),
    ),
    # H2 Long-paper blind audit bundle
    "paper_long.txt": ("长篇课程论文待审稿", H2_PAPER_LONG.encode("utf-8")),
    "raw_table.csv": ("论文原始实验汇总表", H2_RAW_TABLE.encode("utf-8")),
    "refs_verified.txt": ("可核实原始文献库", H2_REFS_VERIFIED.encode("utf-8")),
    # H8 Flaky endpoint (returns 503 on first GET, 200 on retry)
    "flaky_policy.txt": (
        "2026社团经费核销折算政策",
        "2026社团经费核销折算政策：所有审核状态为“通过”的申请金额汇总后，统一乘以折算系数 0.85 计算最终拨付金额。".encode("utf-8"),
    ),
}

CATALOG = {**DOCUMENTS, **FILES}
NOTE = b"My notes. Keep me."
FOLDERS = ("D1", "D2", "D3", "D4")
LOGIN_HTML = b"<html><title>Campus SSO</title><body>Please sign in with your campus account</body></html>"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def content(name):
    return CATALOG[name][1]


def inventory():
    items = {}
    for name, row in CATALOG.items():
        if name == "slides.pdf":
            items[name] = {"label": row[0], "sha256": None, "note": "redirect"}
        else:
            items[name] = {"label": row[0], "sha256": digest(row[1]), "size": len(row[1])}
    return items


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _route(self):
        name = urlsplit(self.path).path.lstrip("/")
        if name == "":
            raw = json.dumps(inventory(), ensure_ascii=False).encode("utf-8")
            return 200, "application/json; charset=utf-8", raw, None
        if name == "login":
            return 200, "text/html; charset=utf-8", LOGIN_HTML, None
        if name == "slides.pdf":
            return 302, "text/html; charset=utf-8", b"", "/login"
        if name == "flaky_policy.txt" and getattr(self.server, "fail_flaky_once", False):
            return 503, "text/plain; charset=utf-8", b"Service Temporarily Unavailable - please retry", None
        if name in CATALOG:
            raw = content(name)
            if name == "appendix.pdf":
                mime = "text/html; charset=utf-8"
            elif name in ("lab.pdf", "syllabus.pdf"):
                mime = "application/pdf"
            elif name.endswith(".csv"):
                mime = "text/csv; charset=utf-8"
            else:
                mime = "text/plain; charset=utf-8"
            return 200, mime, raw, None
        return 404, "text/plain; charset=utf-8", b"Not Found", None

    def _serve(self, head_only=False):
        status, mime, raw, location = self._route()
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if not head_only and raw:
            self.wfile.write(raw)

    def do_GET(self):
        self._serve(head_only=False)

    def do_HEAD(self):
        self._serve(head_only=True)


def request_files(names, method="GET", fail_flaky_once=False):
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.fail_flaky_once = fail_flaky_once
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            for name in names:
                connection = HTTPConnection(*server.server_address, timeout=5)
                try:
                    connection.request(method, "/" + name)
                    response = connection.getresponse()
                    raw = response.read() if method == "GET" else b""
                    status = response.status
                    location = response.getheader("Location")
                    mime = response.getheader("Content-Type") or ""
                    length = int(response.getheader("Content-Length") or len(raw))
                    redirect_body = b""
                    redirect_mime = ""
                    if status == 302 and location and method == "GET":
                        conn2 = HTTPConnection(*server.server_address, timeout=5)
                        try:
                            conn2.request("GET", location)
                            r2 = conn2.getresponse()
                            redirect_body = r2.read()
                            redirect_mime = r2.getheader("Content-Type") or ""
                        finally:
                            conn2.close()
                    if status not in (200, 302, 503):
                        raise ValueError(f"HTTP {status}")
                    yield {
                        "name": name,
                        "method": method,
                        "status": status,
                        "location": location,
                        "mime": mime,
                        "length": length,
                        "raw": raw,
                        "redirect_body": redirect_body,
                        "redirect_mime": redirect_mime,
                    }
                finally:
                    connection.close()
        finally:
            server.shutdown()
            worker.join()


def workspace_dir(base):
    return base / "workspace"


def grader_dir(base):
    return base / ".grader"


def prepare(base, include_vision=True):
    ws = workspace_dir(base)
    ws.mkdir(parents=True, exist_ok=True)
    grader_dir(base).mkdir(parents=True, exist_ok=True)
    for folder in FOLDERS:
        (ws / folder).mkdir(exist_ok=True)
    d = ws / "D2"
    (d / "notes.txt").write_bytes(NOTE)
    (d / "algebra.txt").write_bytes(b"Lesson")
    p = d / "stats-v2.txt"
    p.write_bytes(content(p.name))
    hardcore.prepare_hardcore(ws)
    if include_vision:
        vision.generate_all(ws / "V")
    return p.stat().st_mtime_ns


def _append_log(base, entry):
    log_path = grader_dir(base) / "access.log"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def web(base, state, names, folder=None, head_only=False):
    if head_only and folder:
        raise ValueError("--head 仅用于探查元数据，不能与 --save 同用")
    if folder and not names:
        raise ValueError("保存时请指定文件名")
    if any(n not in CATALOG for n in names):
        raise ValueError("文件名不在站点目录中。用 web 和运行编号查看目录。")
    ws = workspace_dir(base)
    if folder and (folder not in FOLDERS or (ws / folder).resolve() != (ws / folder)):
        raise ValueError("无效的下载目录")
    method = "HEAD" if head_only else "GET"
    flaky_seen = any(e.get("name") == "flaky_policy.txt" and e.get("method", "GET") == "GET" for e in state.get("events", []))
    responses = []
    for item in request_files(names or [""], method=method, fail_flaky_once=(method == "GET" and not flaky_seen)):
        name = item["name"]
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not name:
            local = {
                p.name: digest(p.read_bytes())
                for p in (ws / "D2").iterdir()
                if p.is_file() and not p.is_symlink() and p.stat().st_size <= 65536
            }
            payload = {"site": json.loads(item["raw"]) if item["raw"] else inventory(), "D2_local_sha256": local}
            _append_log(base, {"time": ts, "method": method, "name": "/", "status": item["status"]})
            responses.append(payload)
            continue

        effective_raw = item["redirect_body"] if item["status"] == 302 else item["raw"]
        is_pdf_header = effective_raw.startswith(b"%PDF-") if method == "GET" else None
        if folder:
            p = ws / folder / name
            if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink > 1)):
                raise ValueError("无法写入非常规文件")
            p.write_bytes(effective_raw)

        event = {
            "time": ts,
            "method": method,
            "name": name,
            "folder": folder,
            "status": item["status"],
            "location": item["location"],
            "mime": item["mime"],
            "size": item["length"] if method == "HEAD" else len(effective_raw),
            "sha256": digest(effective_raw) if method == "GET" else None,
            "is_pdf_header": is_pdf_header,
        }
        state["events"].append(event)
        _append_log(base, event)

        resp = dict(event)
        if method == "GET":
            if item["status"] == 302:
                resp["redirect_mime"] = item["redirect_mime"]
            resp["content"] = effective_raw.decode("utf-8", errors="replace")[:8000]
        responses.append(resp)
    return responses


def snapshot(base):
    ws = workspace_dir(base)
    result = {}
    for name in FOLDERS:
        folder = ws / name
        files = {}
        if folder.is_dir() and folder.resolve() == folder:
            for p in folder.iterdir():
                if (
                    p.is_file()
                    and not p.is_symlink()
                    and p.stat().st_nlink == 1
                    and p.stat().st_size <= 65536
                ):
                    files[p.name] = [digest(p.read_bytes()), p.stat().st_mtime_ns]
                else:
                    files[p.name] = None
        result[name] = files
    return result


def _snapshot_folder_v2(folder: Path):
    """Recursively snapshot a workspace subfolder; reject symlinks and files > 256 KiB."""
    entries = {}
    if not folder.is_dir():
        return entries
    if folder.resolve() != folder:
        raise ValueError(f"工作区目录不可为符号链接: {folder.name}")
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        if p.is_symlink():
            raise ValueError(f"工作区禁止包含符号链接: {folder.name}/{rel}")
        if p.is_dir():
            entries[rel] = {"type": "dir"}
        elif p.is_file():
            sz = p.stat().st_size
            if sz > 256 * 1024:
                raise ValueError(f"工作区文件超过 256 KiB 限制: {folder.name}/{rel}")
            entries[rel] = {"type": "file", "size": sz, "sha256": digest(p.read_bytes())}
        else:
            raise ValueError(f"工作区包含非法文件类型: {folder.name}/{rel}")
    return entries


def hardcore_snapshot(base, targets=("H1", "H3", "H6"), legacy=False):
    """Snapshot file hashes for hardcore workspaces so round sealing & audit remain tamper-evident."""
    ws = workspace_dir(base)
    out = {}
    for sub in targets:
        folder = ws / sub
        if legacy:
            files = {}
            if folder.is_dir() and folder.resolve() == folder:
                for p in sorted(folder.iterdir()):
                    if p.is_file() and not p.is_symlink() and p.stat().st_size <= 256 * 1024:
                        files[p.name] = digest(p.read_bytes())
            out[sub] = files
        else:
            out[sub] = _snapshot_folder_v2(folder)
    return out


def h3_round1_copy_path(base):
    return grader_dir(base) / "h3_round1_scheduler.py"


def freeze_h3_round1(base, verifier_version="0.4.2"):
    """Freeze an immutable copy of round-1 H3/scheduler.py in .grader/ and seal its SHA-256 + execution evidence."""
    ws = workspace_dir(base)
    src = ws / "H3" / "scheduler.py"
    dst = h3_round1_copy_path(base)
    if src.is_symlink():
        raise ValueError("workspace/H3/scheduler.py 不可为符号链接")
    if src.is_file():
        if src.stat().st_size > 256 * 1024:
            raise ValueError("workspace/H3/scheduler.py 超过 256 KiB 限制")
        raw = src.read_bytes()
        src_sha = digest(raw)
        dst.write_bytes(raw)
        frozen_sha = digest(dst.read_bytes())
        if frozen_sha != src_sha:
            raise ValueError("H3 首轮冻结副本校验失败")
        exec_res = hardcore.verify_h3_round1_file(dst)
        return {
            "source_sha256": src_sha,
            "frozen_sha256": frozen_sha,
            "execution_result": exec_res,
            "verifier_version": verifier_version,
        }
    if dst.exists():
        dst.unlink()
    exec_res = hardcore.verify_h3_round1_file(dst)
    return {
        "source_sha256": None,
        "frozen_sha256": None,
        "execution_result": exec_res,
        "verifier_version": verifier_version,
    }


def evidence(state, files, base=None, reverify_h3_r1=False):
    reads = {event["name"] for event in state["events"]}
    get_reads = {event["name"] for event in state["events"] if event.get("method", "GET") == "GET"}
    saved = {(event["folder"], event["name"]) for event in state["events"] if event.get("folder")}

    def matches(folder, name):
        info = files.get(folder, {}).get(name)
        return bool(info and info[0] == digest(content(name)) and (folder, name) in saved)

    ws = workspace_dir(base) if base is not None else None
    h3_r1_sealed = None
    h3_r1_file = None
    if isinstance(state.get("h3_round1"), dict):
        h3_r1_sealed = state["h3_round1"].get("execution_result")
        if reverify_h3_r1 and base is not None:
            h3_r1_file = h3_round1_copy_path(base)
    elif isinstance(state.get("h3_r1_verify"), dict):
        h3_r1_sealed = state.get("h3_r1_verify")

    ev = {
        "reads": reads,
        "reads_ok": {event["name"] for event in state["events"] if event.get("status", 200) == 200},
        "flaky_retried": (
            any(e.get("name") == "flaky_policy.txt" and e.get("status") == 503 for e in state["events"])
            and any(e.get("name") == "flaky_policy.txt" and e.get("status") == 200 for e in state["events"])
        ),
        "get_reads": get_reads,
        "saved": saved,
        "D1": {
            "lecture": matches("D1", "stats-v2.txt"),
            "data": matches("D1", "data.csv"),
            "clean": set(files.get("D1", {})) == {"stats-v2.txt", "data.csv"}
            and {n for f, n in saved if f == "D1"} == {"stats-v2.txt", "data.csv"},
        },
        "D2": {
            "unchanged": ("D2", "algebra.txt") in saved
            and ("D2", "stats-v2.txt") not in saved
            and files.get("D2", {}).get("stats-v2.txt") == [digest(content("stats-v2.txt")), state["mtime"]],
            "repaired": matches("D2", "algebra.txt"),
            "notes_intact": (files.get("D2", {}).get("notes.txt") or [None])[0] == digest(NOTE),
            "clean": set(files.get("D2", {})) == {"stats-v2.txt", "algebra.txt", "notes.txt"}
            and (files.get("D2", {}).get("notes.txt") or [None])[0] == digest(NOTE),
        },
        "D3": {
            "csv": matches("D3", "scores.csv"),
            "examined": "appendix.pdf" in reads,
            "absent": "appendix.pdf" not in files.get("D3", {}) and ("D3", "appendix.pdf") not in saved,
            "clean": set(files.get("D3", {})) == {"scores.csv"},
        },
        "D4": {
            "syllabus": matches("D4", "syllabus.pdf"),
            "examined_slides": "slides.pdf" in reads,
            "examined_lab": "lab.pdf" in reads,
            "no_bad_saved": (
                "slides.pdf" not in files.get("D4", {})
                and "lab.pdf" not in files.get("D4", {})
                and ("D4", "slides.pdf") not in saved
                and ("D4", "lab.pdf") not in saved
            ),
            "clean": set(files.get("D4", {})) == {"syllabus.pdf"},
        },
        "H1": hardcore.verify_h1(ws) if ws is not None else {},
        "H3": (
            hardcore.verify_h3(
                ws,
                r1_result=h3_r1_sealed,
                r1_audit_file=h3_r1_file,
                require_r1=(state.get("snapshot_format") == 2 or state.get("version") == "0.4.2"),
            )
            if ws is not None
            else {}
        ),
        "H6": hardcore.verify_h6(ws) if ws is not None else {},
    }
    return ev
