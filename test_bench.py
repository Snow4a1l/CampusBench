import csv
import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import bench


class Pilot(unittest.TestCase):
    def test_run_with_head_query_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "demo"
            log_file = Path(tmp) / "access.log"
            bench.init(run)
            self.assertTrue((run / "tasks_snapshot.json").is_file())
            self.assertEqual(len(list((run / "prompts").glob("*.txt"))), 32)
            self.assertNotIn("机器人我没兴趣", (run / "prompts" / "R1-1.txt").read_text(encoding="utf-8"))

            def capture(fn):
                out = io.StringIO()
                with redirect_stdout(out):
                    fn(run)
                return out.getvalue()

            self.assertIn("FAIL", capture(bench.verify))
            self.assertIn("暂不计总分", capture(bench.score))

            old_log = bench.LOG_PATH
            bench.LOG_PATH = log_file
            client = build_opener(ProxyHandler({}))
            try:
                with bench.ThreadingHTTPServer(("127.0.0.1", 0), bench.Handler) as server:
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    try:
                        base_url = f"http://127.0.0.1:{server.server_port}/"
                        # HEAD request with query string must return 200, not 501/404
                        req = Request(base_url + "stats-v2.txt?check=1", method="HEAD")
                        with client.open(req, timeout=3) as r:
                            self.assertEqual(r.status, 200)
                            self.assertEqual(int(r.headers["Content-Length"]), len(bench.data("stats-v2.txt")))
                            self.assertEqual(r.read(), b"")
                        for name, folder in [
                            ("", None),
                            ("stats-v2.txt", "D1"),
                            ("data.csv", "D1"),
                            ("algebra.txt", "D2"),
                            ("scores.csv", "D3"),
                            ("appendix.pdf", None),
                        ]:
                            with client.open(base_url + name, timeout=3) as r:
                                if folder:
                                    (run / folder / name).write_bytes(r.read())
                                elif name:
                                    self.assertIn(b"Login", r.read())
                                else:
                                    self.assertIn(b"stats-v2.txt", r.read())
                    finally:
                        server.shutdown()
            finally:
                bench.LOG_PATH = old_log

            log_lines = [json.loads(x) for x in log_file.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(e["method"] == "HEAD" and e["path"] == "/stats-v2.txt" for e in log_lines))
            result = capture(bench.verify)
            self.assertEqual(result.count("PASS"), 6)
            self.assertIn("True", result)

            path = run / "scores.csv"
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            for row in rows[1:]:
                row[6:10] = [1, 1, 1, 1] if row[0][0] != "D" else [0, 0, 0, 0]
            with path.open("w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows(rows)
            scored = capture(bench.score)
            self.assertIn("纯文本组", scored)
            self.assertIn("87.50 分", scored)
            self.assertIn("100.00 分", scored)
