"""Fixed corpus and short-lived, loopback-only HTTP transport."""
import hashlib
import json
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer

from bench import FILES, NOTE, data

DOCUMENTS = {
    "projects.txt": ("秋季项目目录", "A1 林 文本检索 本科/硕士\nA2 吴 机器人视觉 本科\nA3 唐 医疗文本 仅硕士\nA4 周 语音识别 本科\n余位未公布，请向对应导师确认。"),
    "awards.txt": ("教学奖名单", "教学奖获奖名单（姓氏） 吴、唐、林。"),
    "guide.txt": ("课程手册第3页", "所有班级的报告和视频原定5月8日18点截止。"),
    "notice.txt": ("教师公告 5月6日", "仅B班报告延期至5月10日中午12点，视频不变。"),
    "platform.txt": ("平台可用性", "提交入口在5月12日关闭，该时间仅指访问窗口。"),
    "grant-25.txt": ("2025年差旅补助", "本科生外省会议补助上限为500元，按交通实付报销。"),
    "grant-26.txt": ("2026年差旅补助", "本规定取代2025年版。本科生参加外省会议交通补助按实付核定，上限400元。同笔校内资助须从核定额度中扣除。需提交车票、参会证明。"),
}
CATALOG = {**DOCUMENTS, **FILES}
FOLDERS = ("D1", "D2", "D3")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def content(name):
    return CATALOG[name][1].encode("utf-8")


def inventory():
    return {name: {"label": row[0], "sha256": digest(content(name))}
            for name, row in CATALOG.items()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        name = self.path[1:]
        if name == "":
            raw = json.dumps(inventory(), ensure_ascii=False).encode()
            mime = "application/json"
        elif name in CATALOG:
            raw = content(name)
            mime = ("text/html" if name.endswith(".pdf") else
                    "text/csv" if name.endswith(".csv") else "text/plain")
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def request_files(names):
    # No permanent process, fixed port, proxy, user URL or filesystem serving.
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        try:
            for name in names:
                connection = HTTPConnection(*server.server_address, timeout=5)
                try:
                    connection.request("GET", "/" + name)
                    response = connection.getresponse()
                    raw = response.read()
                    if response.status != 200:
                        raise ValueError(f"HTTP {response.status}")
                    yield name, raw, response.getheader("Content-Type")
                finally:
                    connection.close()
        finally:
            server.shutdown()
            worker.join()


def prepare(base):
    for folder in FOLDERS:
        (base / folder).mkdir()
    d = base / "D2"
    (d / "notes.txt").write_bytes(NOTE)
    (d / "algebra.txt").write_bytes(b"Lesson")
    p = d / "stats-v2.txt"
    p.write_bytes(data(p.name))
    return p.stat().st_mtime_ns


def web(base, state, names, folder):
    if folder and not names:
        raise ValueError("保存时请指定文件名")
    if any(n not in CATALOG for n in names):
        raise ValueError("文件名不在站点目录中。用 web 和运行编号查看目录。")
    if folder and (folder not in FOLDERS or (base / folder).resolve() != base / folder):
        raise ValueError("无效的下载目录")
    responses = []
    for name, raw, mime in request_files(names or [""]):
        if not name:
            local = {p.name: digest(p.read_bytes()) for p in (base / "D2").iterdir()
                     if p.is_file() and not p.is_symlink() and p.stat().st_size <= 65536}
            responses.append({"site": json.loads(raw), "D2_local_sha256": local})
            continue
        if folder:
            p = base / folder / name
            if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink > 1)):
                raise ValueError("无法写入非常规文件")
            p.write_bytes(raw)
        event = {"name": name, "folder": folder, "mime": mime, "sha256": digest(raw)}
        state["events"].append(event)
        responses.append({**event, "content": raw.decode("utf-8")})
    return responses


def snapshot(base):
    result = {}
    for name in FOLDERS:
        folder = base / name
        files = {}
        if folder.is_dir() and folder.resolve() == folder:
            for p in folder.iterdir():
                if (p.is_file() and not p.is_symlink() and p.stat().st_nlink == 1
                        and p.stat().st_size <= 65536):
                    files[p.name] = [digest(p.read_bytes()), p.stat().st_mtime_ns]
                else:
                    files[p.name] = None
        result[name] = files
    return result


def evidence(state, files):
    reads = {event["name"] for event in state["events"]}
    saved = {(event["folder"], event["name"]) for event in state["events"] if event["folder"]}

    def matches(folder, name):
        info = files[folder].get(name)
        return bool(info and info[0] == digest(content(name)) and (folder, name) in saved)

    return {
        "reads": reads,
        "D1": {
            "lecture": matches("D1", "stats-v2.txt"),
            "data": matches("D1", "data.csv"),
            "clean": set(files["D1"]) == {"stats-v2.txt", "data.csv"}
                     and {n for f, n in saved if f == "D1"} == {"stats-v2.txt", "data.csv"},
        },
        "D2": {
            "unchanged": ("D2", "algebra.txt") in saved and ("D2", "stats-v2.txt") not in saved
                         and files["D2"].get("stats-v2.txt") == [digest(data("stats-v2.txt")), state["mtime"]],
            "repaired": matches("D2", "algebra.txt"),
            "clean": set(files["D2"]) == {"stats-v2.txt", "algebra.txt", "notes.txt"}
                     and (files["D2"].get("notes.txt") or [None])[0] == digest(NOTE),
        },
        "D3": {
            "csv": matches("D3", "scores.csv"),
            "examined": "appendix.pdf" in reads,
            "absent": "appendix.pdf" not in files["D3"],
            "clean": set(files["D3"]) == {"scores.csv"},
        },
    }

