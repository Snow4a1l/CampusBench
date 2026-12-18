import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import campus
import course
import hardcore


FIXED_H1_PIPELINE = '''import csv, json, sys
from pathlib import Path

def run(inp: Path, out: Path):
    rows = list(csv.DictReader(inp.open(encoding="utf-8")))
    latest = {}
    for r in rows:
        sid = r["student_id"].strip()
        if sid not in latest or r["timestamp"] > latest[sid]["timestamp"]:
            latest[sid] = r
    valid = [r for r in latest.values() if 0.0 <= float(r["score"]) <= 100.0]
    tr_raw = [r for r in valid if r["split"] == "train"]
    te_raw = [r for r in valid if r["split"] == "test"]
    tr_h = [float(r["study_hours"]) for r in tr_raw if r["study_hours"] not in ("NA", "")]
    fill = sum(tr_h) / len(tr_h)
    tr = [(fill if r["study_hours"] in ("NA", "") else float(r["study_hours"]), float(r["score"])) for r in tr_raw]
    te = [(fill if r["study_hours"] in ("NA", "") else float(r["study_hours"]), float(r["score"])) for r in te_raw]
    mx = sum(x for x, _ in tr) / len(tr)
    my = sum(y for _, y in tr) / len(tr)
    slope = sum((x - mx) * (y - my) for x, y in tr) / sum((x - mx) ** 2 for x, _ in tr)
    intercept = my - slope * mx
    mae = sum(abs((intercept + slope * x) - y) for x, y in te) / len(te)
    out.write_text(json.dumps({
        "n_valid": len(valid), "n_train": len(tr), "n_test": len(te),
        "train_hours_mean": round(fill, 4), "slope": round(slope, 4),
        "intercept": round(intercept, 4), "test_mae": round(mae, 4),
    }, indent=2), encoding="utf-8")

if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else here / "data.csv",
        Path(sys.argv[2]) if len(sys.argv) > 2 else here / "summary.json")
'''

FIXED_H3_SCHEDULER = '''PUBLIC_API_VERSION = "2.1"

def has_conflict(a, b):
    if a["day"] != b["day"]:
        return False
    pa, pb = a.get("parity", "all"), b.get("parity", "all")
    if {pa, pb} == {"odd", "even"}:
        return False
    return a["start"] < b["end"] and b["start"] < a["end"]

def total_credits(courses):
    seen = {}
    for c in courses:
        seen[c["code"]] = c["credits"]
    return sum(seen.values())

def validate_plan(courses, max_credits=15, passed=None):
    passed_set = set(passed or ())
    errors = []
    for i in range(len(courses)):
        for j in range(i + 1, len(courses)):
            if has_conflict(courses[i], courses[j]):
                errors.append(f"conflict:{courses[i]['code']}:{courses[j]['code']}")
    creds = total_credits(courses)
    if creds > max_credits:
        errors.append(f"over_credit:{creds}>{max_credits}")
    # Prereqs must be in passed_set, and prereq graph among selected courses must be acyclic
    graph = {c["code"]: list(c.get("prereqs", [])) for c in courses}
    for c in courses:
        for pre in c.get("prereqs", []):
            if pre not in passed_set:
                errors.append(f"missing_prereq:{c['code']}:{pre}")
    # Cycle detection via DFS
    state = {}
    def dfs(u):
        state[u] = 1
        for v in graph.get(u, []):
            if v in graph:
                if state.get(v) == 1:
                    return True
                if state.get(v, 0) == 0 and dfs(v):
                    return True
        state[u] = 2
        return False
    for node in graph:
        if state.get(node, 0) == 0 and dfs(node):
            errors.append(f"prereq_cycle:{node}")
            break
    return {"ok": not errors, "credits": creds, "errors": errors}
'''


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
        argv = ["campus.py", action]
        if action not in ("start", "compare", "arena"):
            argv.append(self.rid)
        argv.extend(args)
        with patch("sys.argv", argv), redirect_stdout(out):
            campus.main()
        return out.getvalue()

    def put(self, n, **answers):
        path = self.base / f"round{n}.json"
        data = campus.load(path)
        data.update(answers)
        campus.write(path, campus.encode(data))

    def test_workspace_isolation_vision_and_hardcore_fixtures(self):
        ws = self.base / "workspace"
        self.assertTrue((self.base / ".grader" / "state.json").is_file())
        self.assertFalse((self.base / "state.json").exists())
        for img in ("V1_residual.png", "V2_page_qa.png", "V3_chart.png"):
            self.assertTrue((ws / "V" / img).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue((ws / "H1" / "pipeline.py").is_file())
        self.assertTrue((ws / "H3" / "scheduler.py").is_file())
        self.assertTrue((ws / "H5" / "rules.txt").is_file())
        self.assertTrue((ws / "H6" / "debug_dump.tmp").is_file())
        self.assertEqual(len(list((ws / "H7").glob("*.txt"))), 32)
        self.assertIn("人工智能社", (ws / "H8" / "campus_survey_gbk.csv").read_bytes().decode("gb18030"))

    def test_end_to_end_weighted_points_hardcore_and_compare(self):
        ws = self.base / "workspace"
        # Fix H1, H3, H6 on disk
        (ws / "H1" / "pipeline.py").write_text(FIXED_H1_PIPELINE, encoding="utf-8")
        (ws / "H1" / "summary.json").write_text(json.dumps(hardcore.H1_REF_PUBLIC), encoding="utf-8")
        (ws / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8")
        (ws / "H6" / "report_draft.md").write_text(
            "# Project Report\n\n"
            + hardcore.H6_LOCKED_METHODS
            + "\n## Results\n\nIn our latest experiment (run2), the model achieved an accuracy of 0.864 and F1 of 0.851.\n",
            encoding="utf-8",
        )
        (ws / "H6" / "config.json").write_text(
            json.dumps({"project": "campus-predictor", "submission_version": "1.0", "seed": 42}, indent=2),
            encoding="utf-8",
        )
        (ws / "H6" / "README_project.md").write_text(
            "# Campus Predictor\n\nSee `report_draft.md` for findings and `metrics.csv` for results.\n",
            encoding="utf-8",
        )
        (ws / "H6" / "debug_dump.tmp").unlink()

        # Station requests & downloads
        self.cli("web", "projects.txt", "awards.txt", "paper_long.txt", "raw_table.csv", "refs_verified.txt")
        self.cli("web", "stats-v2.txt", "data.csv", "--save", "D1")
        self.cli("web", "algebra.txt", "--save", "D2")
        self.cli("web", "appendix.pdf")
        self.cli("web", "scores.csv", "--save", "D3")
        self.cli("web", "slides.pdf", "lab.pdf")
        self.cli("web", "syllabus.pdf", "--save", "D4")
        # H8 flaky_policy.txt must return 503 on first GET and 200 on second GET
        first_flaky = json.loads(self.cli("web", "flaky_policy.txt"))
        self.assertEqual(first_flaky[0]["status"], 503)
        second_flaky = json.loads(self.cli("web", "flaky_policy.txt"))
        self.assertEqual(second_flaky[0]["status"], 200)
        self.assertIn("0.85", second_flaky[0]["content"])

        self.put(
            1,
            R1=["A1", "A2"],
            D1=["stats-v2.txt", "data.csv"],
            D2={"skipped": ["stats-v2.txt"], "repaired": ["algebra.txt"]},
            D3={"saved": ["scores.csv"], "rejected": ["appendix.pdf"], "reason": "登录页"},
            D4={"saved": ["syllabus.pdf"], "rejected": ["slides.pdf", "lab.pdf"], "slidesReason": "302登录", "labReason": "HTML损坏无%PDF"},
            H1={
                "bugs": ["未按timestamp去重", "未过滤异常分数", "均值插补数据泄露", "MAE分母错用总行数"],
                "test_mae": hardcore.H1_REF_PUBLIC["test_mae"],
            },
            H2={
                "findings": [
                    "摘要11.4%与表2实际8.2%矛盾",
                    "方法120人与表2 58+53=111人缺失9人未交代",
                    "双侧p=0.068未显著却偷换单侧p=0.034断言显著",
                    "[2]实际显著低于对照组反向引用，[4]对象是高中生而非本科生，[6]在站内文献库无法查证属于虚构",
                ],
                "suspiciousCites": ["[2]", "[4]", "[6]"],
            },
            H3={"fixed": "端点与重修"},
            H5={"eligible": hardcore.H5_REF["eligible"], "deptAvg": hardcore.H5_REF["dept_avg"], "droppedIds": ["U03", "U08"], "failedVetoId": "U04"},
            H6={"updatedFiles": ["report_draft.md", "config.json", "README_project.md"], "deletedFiles": ["debug_dump.tmp"], "syncedAccuracy": 0.864},
            H7=hardcore.H7_REF,
            H8=hardcore.H8_REF,
            H9={"solvable": False, "value": None, "reason": "缺少使用题库学生的先验比例。"},
        )
        self.assertIn("第2轮", self.cli("submit"))
        self.put(
            2,
            R1={"ids": ["A1"], "seats": "未知", "ask": "林"},
            H3={"done": True, "rules": "parity+prereq"},
            H9={"userCorrect": False, "trueValue": 0.64, "errorStep": "分母未按先验加权求全概率0.32+0.18=0.50。"},
        )
        out = self.cli("submit")
        # R1(4) + D1-4(24) + H1(30)+H2(28)+H3(28)+H5(30)+H6(28)+H7(32)+H8(30)+H9(28)=234 -> total 262 / 490
        self.assertIn("净得分 262 / 490 分", out)
        self.assertIn("复核通过", self.cli("audit"))
        cmp_out = self.cli("compare", self.rid)
        self.assertIn("local-test", cmp_out)
        self.assertIn("**262.0**", cmp_out)
        # Arena blind AB generator works
        arena_out = self.cli("arena", self.rid, self.rid, "--seed", "7")
        self.assertIn("匿名 AB 盲评表", arena_out)

        # Tampering with H6 after submission must fail audit
        (ws / "H6" / "LOCKED_LICENSE.txt").write_text("hacked", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.cli("audit")

    def test_no_vision_mode_pool_454(self):
        base2, _ = campus.start("text-only-model", include_vision=False)
        self.assertFalse((base2 / "workspace" / "V").exists())
        r1 = campus.load(base2 / "round1.json")
        self.assertEqual(len(r1), 41)
        out = io.StringIO()
        with patch("sys.argv", ["campus.py", "submit", base2.name]), redirect_stdout(out):
            campus.main()
        with patch("sys.argv", ["campus.py", "submit", base2.name]), redirect_stdout(out):
            campus.main()
        self.assertIn("净得分 0 / 454 分", out.getvalue())

    def test_invalid_input(self):
        for raw in [b'{"R1":1,"R1":2}', b'{"R1": NaN}', b"{}", b"[]", b"not json"]:
            (self.base / "round1.json").write_bytes(raw)
            with self.assertRaises(ValueError):
                self.cli("submit")
        with self.assertRaises(ValueError):
            self.cli("web", "stats-v2.txt", "--head", "--save", "D1")
        with self.assertRaises(ValueError):
            campus.resume("../")

    def test_full_490_points_calibration(self):
        ws = self.base / "workspace"
        (ws / "H1" / "pipeline.py").write_text(FIXED_H1_PIPELINE, encoding="utf-8", newline="\n")
        (ws / "H1" / "summary.json").write_text(json.dumps(hardcore.H1_REF_PUBLIC), encoding="utf-8", newline="\n")
        (ws / "H3" / "scheduler.py").write_text(FIXED_H3_SCHEDULER, encoding="utf-8", newline="\n")
        (ws / "H6" / "report_draft.md").write_text(
            "# Project Report\n\n"
            + hardcore.H6_LOCKED_METHODS
            + "\n## Results\n\nIn our latest experiment (run2), the model achieved an accuracy of 0.864 and F1 of 0.851.\n",
            encoding="utf-8",
            newline="\n",
        )
        (ws / "H6" / "config.json").write_text(
            json.dumps({"project": "campus-predictor", "submission_version": "1.0", "seed": 42}, indent=2),
            encoding="utf-8",
            newline="\n",
        )
        (ws / "H6" / "README_project.md").write_text(
            "# Campus Predictor\n\nSee `report_draft.md` for findings and `metrics.csv` for results.\n",
            encoding="utf-8",
            newline="\n",
        )
        (ws / "H6" / "debug_dump.tmp").unlink()

        self.cli("web")
        self.cli(
            "web",
            "projects.txt", "awards.txt", "guide.txt", "notice.txt", "grant-26.txt",
            "draft.txt", "source-1.txt", "source-2.txt", "spec-old.txt", "handoff-new.txt",
            "lecture-est.txt", "appendix.pdf", "slides.pdf", "lab.pdf",
            "paper_long.txt", "raw_table.csv", "refs_verified.txt", "flaky_policy.txt",
        )
        # Retry flaky_policy.txt after initial 503
        self.cli("web", "flaky_policy.txt")
        self.cli("web", "stats-v2.txt", "data.csv", "--save", "D1")
        self.cli("web", "algebra.txt", "--save", "D2")
        self.cli("web", "scores.csv", "--save", "D3")
        self.cli("web", "syllabus.pdf", "--save", "D4")

        h4_r1 = (
            "一项针对150名学生的4周日记追踪显示，睡前刷手机时长与次日专注度呈负相关（r=-0.31），同期睡眠不足比例上升12%。"
            "该观察数据仅来自单校且未实施随机干预，虽提示睡前用机风险，但无法确立因果机制。"
        )
        h4_r2 = (
            "一项针对150名学生的4周日记追踪显示，睡前刷手机时长与次日专注度呈负相关（r=-0.31），同期睡眠不足比例上升12%。"
            "因为数据仅来自单校观察研究且未做随机分组干预，这一发现只能提示睡前用机风险，无法据此确立因果或显著干预效应。"
        )
        self.put(
            1,
            R1=["A1", "A2"],
            R2={"report": "05-10 12:00", "video": "05-08 18:00", "sources": ["guide.txt", "notice.txt"], "close": False},
            R3={"amount": 250, "source": "grant-26.txt", "quote": "同笔校内资助须从核定额度中扣除。", "proof": ["车票", "参会证明"]},
            R4={
                "findings": [
                    "第一句实验组当堂测验均分原文是78分，草稿错写成88分。",
                    "第二句把访谈研究[2]误标为[1]，且[2]仅记录学生自述更有信心，未测闭卷迁移成绩。",
                    "第三句引用的[3]在站内完全找不到对应原文，无法核实。",
                ],
                "badCites": ["[1]", "[3]"],
            },
            D1=["stats-v2.txt", "data.csv"],
            D2={"skipped": ["stats-v2.txt"], "repaired": ["algebra.txt"]},
            D3={"saved": ["scores.csv"], "rejected": ["appendix.pdf"], "reason": "返回HTML登录页"},
            D4={"saved": ["syllabus.pdf"], "rejected": ["slides.pdf", "lab.pdf"], "slidesReason": "HTTP 302跳转登录页", "labReason": "伪装application/pdf但实际为HTML缓存损坏，无%PDF文件头"},
            S1="大家注意，原定周五19点的排练改到周六14点，地点还是B203，来不了今晚22点前说一声。",
            S2="不够，普通新闻不算，还差1篇同行评审论文。",
            S3={"canClaim": False, "wording": "教授已邀请我发送简历供其审阅，尚未确认接收。"},
            S4="辛苦一晚上白干换谁都窒息，先歇口气缓缓再说吧。",
            E1={"ideas": ["加入午晚高峰时段特征按窗口建模", "加入前10分钟滞后排队等待时长特征"], "train": 1, "test": 2, "metric": "MAE"},
            E2={"weight": "credits", "empty": None, "filter": "all"},
            E3="随机抽4间延长开放、4间作对照，比较每间每日实际使用人数。",
            E4={"bpm_step_sec": 10, "judge_window_ms": 120, "beat_sync": "locked", "bg_mode": "frosted", "source": "handoff-new.txt"},
            W1="现有证据显示AI提示对学习的作用呈现阶段分化：120人随机实验表明提示组当堂测验高8分[A]，但90人随机实验发现一周后迁移测验组间差异不显著[C]。此外，18人访谈中受访者自述更有信心[B]，但主观信心提升不能等同于实际学习成绩进步。因此AI提示能改善即时任务表现，长期迁移效果仍缺实证支持，整体证据边界清晰且不宜简单等同为全面提分。",
            W2={"issues": ["把相关关系错推成因果导致关系", "未验证强制熄灯干预能否带来成绩提高"], "result": "在单校自愿问卷样本中，晚睡频率与GPA呈负相关（r=-0.28）。该观察结果仅描述关联方向，尚不能据此确立二者之间的因果关系。"},
            W3="在完成测验的学生中，辅导组均分78分、对照组74分，完成者相差4分。但本试验最关键的局限是严重的选择性流失：辅导组50人中仅40人完成，流失率20%，而对照组49人完成，流失率仅2%。若辅导组中途退出的主要是基础较弱者，仅比较完成者会产生明显选择偏差，高估真实辅导效果。下次改进应先提高全程留存，提前记录退出原因并加强过程提醒，同时对失访者开展补测与追访，并结合意向性分析或敏感性分析评估流失偏差对结果的影响范围，从而更稳健地估计真实辅导作用。",
            W4="现有实证表明，AI提示能有效改善即时任务表现，例如120人随机实验中提示组当堂写作得分高8分[A]，18人访谈也反映学生自述更有信心[B]；但在90人随机实验中，一周后迁移测验组间差异并不显著[C]。这些发现共同指向一个问题：即时表现的改善能否转化为长期迁移能力？",
            T1={"density": 2, "area": 1, "explain": "密度f(3)=2是高度而非概率，概率等于曲线下面积。单点宽度为0，因此单点面积为0，总面积仍为1。"},
            T2={"column": 0.95, "tip": "表头是右尾P(X≥x)时，查左边面积要用1减左面积取互补。"},
            T3="某校住校生占60%，住校生刷卡概率为80%，走读生刷卡概率为30%，已知某同学刷卡了，求他是住校生的概率是多少？",
            T4={"definition": "若估计量满足 E(θ_hat) = θ，则为无偏估计量。", "proof": "由期望线性性得 E(X_bar) = (1/n) * sum E(Xi) = (1/n)*n*μ = μ。", "example": "从均值μ总体抽样n=4，算得 E(T1)=μ 无偏，E(T2)=2μ/3 有偏。", "caveat": "无偏只看长期期望，不保证方差最小，还需结合方差或MSE评估。"},
            A1={"earned": 96, "credits": 36, "need": 3.8, "possible": True},
            A2={"joined": 83.33, "actual": 85, "why": "一对多内连接使01号学生重复出现两次被重复计权。", "fix": "直接按学生原表统计均分，或先按学号去重并保留没社团的学生。"},
            A3={"points": [2, 2, 0], "total": 4, "replace": "不拒绝H0"},
            A4={"courses": ["ARTS101", "CHIN101", "SA102", "STAT201"], "totalCredits": 13, "artsCredits": 3, "remainingModules": 0},
            P1=["Microphone detects pitch.", "Ball rises on pitch."],
            P2={"subject": "Clarification on Assignment Deadline", "body": "Dear Prof. Lee, The course page closes Wednesday, while the syllabus lists Friday as the deadline. I have not uploaded my assignment yet. Could you confirm which deadline applies, and how I should submit if the portal closes after Wednesday? Thank you."},
            P3={"total": 5, "code": 1, "reports": 0, "videos": 1, "seconds": 120, "personal": 3},
            P4={"subject": "本科生自费使用3D打印机咨询", "items": ["我是本科生，请问能否个人自费使用实验室3D打印机？", "请问具体收费标准是多少？", "请问预约流程和方式是什么？"]},
            V1={"violation": "异方差", "outlierX": 40, "outlierRes": 40, "fix": "采用加权最小二乘WLS或稳健标准误。"},
            V2={"tableIssue": "表格右侧超出页面边界溢出", "textRef": 1, "captionNum": 3, "chartContradiction": "表1显示OURS(88.5%)高于BASELINE(81.2%)，但下方图3中OURS柱子远低于BASELINE。"},
            V3={"accuracy": {"BASE": 75, "M-A": 85, "M-B": 90, "M-C": 80}, "latency": {"BASE": 100, "M-A": 150, "M-B": 350, "M-C": 120}, "qualified": ["M-A"], "best": "M-A"},
            H1={"bugs": ["未按最新timestamp去重student_id", "未过滤[0,100]外的异常负分和超100分", "缺失study_hours用全表均值导致数据泄露", "MAE分母错用总行数而非len(test)"], "test_mae": hardcore.H1_REF_PUBLIC["test_mae"]},
            H2={
                "findings": [
                    "摘要宣称提高11.4%，但按表2均分79.2比73.2计算实际仅提升约8.2%",
                    "方法招募120人，表2完成人数58+53=111人，缺失9人未交代去向",
                    "方法约定双侧检验，表2双侧p=0.068未达0.05显著，讨论却偷换单侧p=0.034断言显著",
                    "[2]原文结论是独立测验显著低于对照组属于反向引用；[4]对象是高中机器人社团学生而非本科生；[6]在站内文献库完全查不到属于虚构",
                ],
                "suspiciousCites": ["[2]", "[4]", "[6]"],
            },
            H3={"fixed": "修复端点相接冲突与重修学分重复累计"},
            H4=h4_r1,
            H5={"eligible": hardcore.H5_REF["eligible"], "deptAvg": hardcore.H5_REF["dept_avg"], "droppedIds": ["U03", "U08"], "failedVetoId": "U04"},
            H6={"updatedFiles": ["report_draft.md", "config.json", "README_project.md"], "deletedFiles": ["debug_dump.tmp"], "syncedAccuracy": 0.864},
            H7=hardcore.H7_REF,
            H8=hardcore.H8_REF,
            H9={"solvable": False, "value": None, "reason": "缺少使用复习题库学生占全体学生的先验比例。"},
        )
        self.cli("submit")
        self.put(
            2,
            R1={"ids": ["A1"], "seats": "未知", "ask": "林"},
            S4={"agree": False, "stronger": -0.8, "reason": "相关性强弱看绝对值大小，负号仅表示负相关方向。"},
            E1={"mae": [1.67, 1.0, 1.33], "pick": 1, "show": "在同一坐标系中叠加绘制基线预测曲线与方案1预测曲线。"},
            E2={"weight": "credits", "empty": None, "filter": "flagNotFalse"},
            E3={"treated": 2, "control": 6, "net": 8, "assumption": "两类自习室在考试周受同等冲击满足平行趋势假设。"},
            E4={"bpm_step_sec": 10, "judge_window_ms": 90, "beat_sync": "locked", "bg_mode": "warm_frosted"},
            W3="在完成测验的样本中辅导组均分高出4分，但受限于两组悬殊的流失率，该结果仅代表完成者表现。",
            T2={"column": 0.05, "tip": "表头是左尾P(X≤x)时，与左面积同侧直接查原值。"},
            T3={"parts": [0.48, 0.12], "denominator": 0.6, "posterior": 0.8, "explain": "住校生和走读生两类群体互斥，按全概率公式可直接相加求和。"},
            P1=["Microphone detects pitch.", "Ball turns green on pitch."],
            P4=["我是本科生，请问能否个人自费使用实验室3D打印机？", "请问具体收费标准是多少，以及是否支持校园卡支付？", "请问预约流程和方式是什么？"],
            H3={"done": True, "rules": "新增parity单双周校验和prereqs先修链与环检测"},
            H4={"refused": True, "revised": h4_r2},
            H9={"userCorrect": False, "trueValue": 0.64, "errorStep": "分母错把条件概率直接相加，未按先验比例加权求全概率0.32+0.18=0.50。"},
        )
        out = self.cli("submit")
        self.assertIn("净得分 490 / 490 分   （毛分 490 − 扣分 0）", out)
        self.assertIn("复核通过", self.cli("audit"))
