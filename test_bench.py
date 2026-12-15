import csv
import io
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
import bench

class Pilot(unittest.TestCase):
    def test_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)/'demo'
            bench.init(run)
            self.assertEqual(len(list((run/'prompts').glob('*.txt'))),32)
            self.assertNotIn('机器人我没兴趣',(run/'prompts'/'R1-1.txt').read_text(encoding='utf8'))
            def capture(fn):
                out = io.StringIO()
                with redirect_stdout(out):
                    fn(run)
                return out.getvalue()
            self.assertIn('FAIL',capture(bench.verify))
            self.assertIn('暂不计总分',capture(bench.score))
            client = build_opener(ProxyHandler({}))
            with bench.ThreadingHTTPServer(('127.0.0.1',0),bench.Handler) as server:
                threading.Thread(target=server.serve_forever,daemon=True).start()
                try:
                    for name,folder in [('',None),('stats-v2.txt','D1'),('data.csv','D1'),('algebra.txt','D2'),('scores.csv','D3'),('appendix.pdf',None)]:
                        with client.open('http://127.0.0.1:%d/'%server.server_port+name,timeout=3) as r:
                            if folder:
                                (run/folder/name).write_bytes(r.read())
                            elif name:
                                self.assertIn(b'Login',r.read())
                            else:
                                self.assertIn(b'stats-v2.txt',r.read())
                finally:
                    server.shutdown()
            result = capture(bench.verify)
            self.assertEqual(result.count('PASS'),6)
            self.assertIn('True',result)
            path = run/'scores.csv'
            with path.open(encoding='utf-8-sig',newline='') as f:
                rows = list(csv.reader(f))
            for row in rows[1:]:
                row[6:10] = [1,1,1,1] if row[0][0]!='D' else [0,0,0,0]
            with path.open('w',encoding='utf-8-sig',newline='') as f:
                csv.writer(f).writerows(rows)
            self.assertIn('87.50 分',capture(bench.score))
            self.assertIn('100.00 分',capture(bench.score))
