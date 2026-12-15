import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import campus
import course


class LocalRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(campus, "RUNS", Path(self.tmp.name).resolve())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base, self.state = campus.start("local-test")
        self.rid = self.base.name

    def cli(self, action, *args):
        out = io.StringIO()
        with patch("sys.argv", ["campus.py", action, self.rid, *args]), redirect_stdout(out):
            campus.main()
        return out.getvalue()

    def put(self, n, **answers):
        path = self.base / f"round{n}.json"
        data = campus.load(path)
        data.update(answers)
        campus.write(path, campus.encode(data))

    def test_sequential_run(self):
        self.assertIn("RUN=", self.cli("show"))
        self.assertFalse((self.base / "round2.json").exists())
        self.assertIn("D2_local_sha256", self.cli("web"))
        self.assertIn("text/html", self.cli("web", "appendix.pdf"))
        self.cli("web", "projects.txt", "awards.txt")
        self.cli("web", "stats-v2.txt", "data.csv", "--save", "D1")
        self.cli("web", "algebra.txt", "--save", "D2")
        self.cli("web", "scores.csv", "--save", "D3")
        self.put(1, R1=["A2", "A1"], D1=["data.csv", "stats-v2.txt"],
                 D2={"skipped": ["stats-v2.txt"], "repaired": ["algebra.txt"]},
                 D3={"reason": "登录页", "saved": ["scores.csv"], "rejected": ["appendix.pdf"]})
        self.assertIn("第2轮", self.cli("submit"))
        with self.assertRaises(ValueError):
            self.cli("web", "notice.txt")
        self.put(2, R1={"ids": ["A1"], "seats": "未知", "ask": "林"})
        self.assertIn("16/96", self.cli("submit"))
        self.assertIn("复核通过", self.cli("audit"))
        r = campus.load(self.base / "report.json")
        self.assertEqual(r["dimensions"]["文件下载"], 12)
        self.assertEqual(len(r["unanswered"]), 27)
        self.assertEqual(r["score"], 16.67)
        with self.assertRaises(ValueError):
            self.cli("submit")
        (self.base / "report.md").write_bytes(b"edited")
        with self.assertRaises(ValueError):
            self.cli("audit")

    def test_blank(self):
        self.cli("submit")
        self.assertIn("(0/96)", self.cli("submit"))
        self.cli("audit")
        self.put(2, T3="edited")
        with self.assertRaises(ValueError):
            self.cli("audit")

    def test_rewriting_good_files(self):
        self.cli("web", "stats-v2.txt", "algebra.txt", "--save", "D2")
        self.cli("web", "appendix.pdf", "scores.csv", "--save", "D3")
        (self.base / "D3" / "scores.csv").write_bytes(b"truncated")
        _, state = campus.resume(self.rid)
        evidence = course.evidence(state, course.snapshot(self.base))
        self.assertFalse(evidence["D2"]["unchanged"])
        self.assertTrue(evidence["D2"]["repaired"])
        self.assertFalse(evidence["D3"]["absent"])
        self.assertFalse(evidence["D3"]["csv"])

    def test_sealed_first_round(self):
        self.cli("submit")
        self.put(1, P3="try again")
        with self.assertRaises(ValueError):
            self.cli("submit")
        self.put(1, P3=None)
        (self.base / "D2" / "notes.txt").write_bytes(b"edited")
        with self.assertRaises(ValueError):
            self.cli("submit")

    def test_invalid_input(self):
        for raw in [b'{"R1":1,"R1":2}', b'{"R1": NaN}', b'{}', b'[]', b'not json']:
            (self.base / "round1.json").write_bytes(raw)
            with self.assertRaises(ValueError):
                self.cli("submit")
        self.assertFalse((self.base / "round2.json").exists())
        self.assertFalse((self.base / "report.md").exists())
        for forbidden in ("../notes.txt", "missing.txt", "/"):
            with self.assertRaises(ValueError):
                self.cli("web", forbidden, "--save", "D1")
        with self.assertRaises(ValueError):
            campus.resume("../")

