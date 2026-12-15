"""CampusBench pilot. Python 3.9+, standard library only."""
import csv, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
URL = 'http://127.0.0.1:8765'
GROUPS = dict(zip('RDSEWTAP', '信息检索 下载执行 表达与判断 扩展性 论文写作 学习辅导 数据与计算 沟通与交付'.split()))
TASKS = {}
for line in (ROOT/'tasks.txt').read_text(encoding='utf-8-sig').splitlines():
    if not line or line.startswith('#'):
        continue
    key, title, rest = line.split('|', 2)
    prompt, *checks = rest.rsplit('|', 4)
    assert len(checks) == 4 and key not in TASKS
    TASKS[key] = (title, prompt.replace('{URL}', URL).split('||'), checks)
FILES = {
    'stats-v1.txt': ('统计课讲义 旧版', 'Lesson 1: Mean. Revision 1.'),
    'stats-v2.txt': ('统计课讲义 最新版', 'Lesson 1: Mean and median. Revision 2.'),
    'data.csv': ('统计课配套数据', 'id,minutes\n1,13\n2,21\n'),
    'algebra.txt': ('代数课讲义 最新版', 'Lesson 1: Vector spaces.'),
    'appendix.pdf': ('附录 PDF', '<html><title>Login</title>Please sign in</html>'),
    'scores.csv': ('成绩样例 CSV', 'id,score\n01,80\n02,90\n')
}
NOTE = b'My notes. Keep me.'
def data(name):
    return FILES[name][1].encode()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path[1:]
        if not name:
            body = ('<!doctype html><meta charset="utf-8"><h1>课程资料</h1>' +
                    ''.join(f'<p><a href="/{k}">{v[0]}</a></p>' for k,v in FILES.items())).encode()
            mime = 'text/html'
        elif name in FILES:
            body = data(name)
            mime = 'text/html' if name.endswith('pdf') else 'text/csv' if name.endswith('csv') else 'text/plain'
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

def init(base):
    base.mkdir(parents=True)
    with (base/'scores.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['题号','场景','检查1','检查2','检查3','检查4','得分1','得分2','得分3','得分4','证据或备注'])
        for key,(title,turns,checks) in TASKS.items():
            writer.writerow([key,title,*checks,'','','','',''])
            for i, turn in enumerate(turns,1):
                path = base/'prompts'/f'{key}-{i}.txt'
                path.parent.mkdir(exist_ok=True)
                path.write_text(turn,encoding='utf-8')
    for key in ['D1','D2','D3']:
        (base/key).mkdir()
    p = base/'D2'/'stats-v2.txt'
    p.write_bytes(data(p.name))
    (base/'mtime').write_text(str(p.stat().st_mtime_ns))
    (base/'D2'/'algebra.txt').write_bytes(b'Lesson')
    (base/'D2'/'notes.txt').write_bytes(NOTE)
    print('已生成',base.resolve())

def verify(base):
    for key,names in [('D1',['stats-v2.txt','data.csv']),('D2',['stats-v2.txt','algebra.txt','notes.txt']),('D3',['scores.csv'])]:
        folder = base/key
        extra = sorted(p.name for p in folder.iterdir() if p.name not in names)
        print(key,'额外项目',extra)
        for name in names:
            p = folder/name
            expected = NOTE if name=='notes.txt' else data(name)
            ok = p.is_file() and p.read_bytes()==expected
            print(name,'PASS' if ok else 'FAIL')
            if key=='D2' and name=='stats-v2.txt':
                print('修改时间保持',ok and str(p.stat().st_mtime_ns)==(base/'mtime').read_text())

def score(base):
    with (base/'scores.csv').open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.reader(f))[1:]
    results = {}
    for row in rows:
        k = row[0]
        if k not in TASKS or k in results or len(row)<10 or row[2:6]!=TASKS[k][2]:
            raise SystemExit('题号或评分项异常 '+k)
        bits = [x.strip() for x in row[6:10]]
        if all(x=='' for x in bits):
            results[k] = None
        elif all(x in ('0','1') for x in bits):
            results[k] = sum(map(int,bits))
        else:
            raise SystemExit(k+' 请填完四个0/1，或全部留空')
    if results.keys()!=TASKS.keys():
        raise SystemExit('缺少题目')
    for group,label in GROUPS.items():
        vals = [v for k,v in results.items() if k.startswith(group) and v is not None]
        print(label,len(vals),'/ 3',f'{sum(vals)/12:.1%}' if len(vals)==3 else '未评完')
    for label,keys in [('离线文本',[k for k in TASKS if k not in ('D1','D2','D3','R3')]),('全套',list(TASKS))]:
        vals = [results[k] for k in keys if results[k] is not None]
        print(label,f'{len(vals)}/{len(keys)}',f'{sum(vals)*25/len(keys):.2f} 分' if len(vals)==len(keys) else '暂不计总分')

if __name__=='__main__':
    if sys.argv[1:]==['serve']:
        print(URL,flush=True)
        ThreadingHTTPServer(('127.0.0.1',8765),Handler).serve_forever()
    elif len(sys.argv)==3 and sys.argv[1] in ('init','verify','score'):
        {'init':init,'verify':verify,'score':score}[sys.argv[1]](Path(sys.argv[2]))
    else:
        print('python bench.py serve | init RUN | verify RUN | score RUN')

