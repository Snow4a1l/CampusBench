"""Pure, deterministic scoring. No candidate code is evaluated."""
import math
import re

from questions import GROUPS, ITEMS, VERSION, TRUTH, PREDICTIONS


def obj(value):
    return value if isinstance(value, dict) else {}


def seq(value):
    return value if isinstance(value, list) else []


def txt(value):
    return value.strip() if isinstance(value, str) else ""


def equal(x, y):
    # In Python, False == 0 and True == 1. Never credit such substitutions.
    if type(y) in (int, float):
        return type(x) in (int, float) and abs(x) < 1e12 and math.isclose(x, y, abs_tol=1e-7)
    if isinstance(y, list):
        return isinstance(x, list) and len(x) == len(y) and all(map(equal, x, y))
    return type(x) is type(y) and x == y


def names(value, *expected):
    return (isinstance(value, list) and all(isinstance(v, str) for v in value)
            and sorted(value) == sorted(expected))


def hit(value, pattern):
    return bool(re.search(pattern, txt(value), re.I))


def has(value, *patterns):
    return all(hit(value, p) for p in patterns)


def size(s):
    return len(re.sub(r"\s|\[[ABC]\]", "", txt(s)))


def sentences(s):
    return [t.strip() for t in re.split(r"[。！？!?]+|(?<!\d)\.|\.(?!\d)", txt(s)) if t.strip()]


def concise(s, limit):
    return len(sentences(s)) == 1 and size(s) <= limit and "\n" not in txt(s)


def cite(s, label, *claims):
    return any(t.endswith("[" + label + "]") and has(t, *claims) for t in sentences(s))


def config_ok(cfg, examples):
    """Apply the three allowed settings to unseen examples, never eval submitted code."""
    if (set(cfg) != {"weight", "empty", "filter"} or cfg["weight"] not in ("credits", "equal")
            or cfg["filter"] not in ("flagTrue", "flagNotFalse", "all")
            or not (cfg["empty"] is None or type(cfg["empty"]) in (int, float))):
        return False
    for rows, expected in examples:
        points = credits = 0
        for mark, weight, *flag in rows:
            if cfg["filter"] == "flagTrue" and flag != [True]:
                continue
            if cfg["filter"] == "flagNotFalse" and flag == [False]:
                continue
            w = weight if cfg["weight"] == "credits" else 1
            points += mark * w
            credits += w
        if not equal(points / credits if credits else cfg["empty"], expected):
            return False
    return True


def grade(first, second, evidence):
    # "=" is an exact check on data/artifacts, "~" a documented language proxy.
    results = {}
    reads = evidence["reads"]

    def add(key, *tests):
        if key in results or len(tests) != 4:
            raise ValueError(key)
        checks = [{"kind": "proxy" if label.startswith("~") else "exact",
                   "rule": label[1:], "passed": bool(ok)} for label, ok in tests]
        results[key] = {"title": ITEMS[key][0], "earned": sum(c["passed"] for c in checks),
                        "checks": checks}

    a = obj(first.get("R2"))
    b = obj(second.get("R1"))
    add("R1",
        ("=查阅课题与奖项并完整匹配", {"projects.txt", "awards.txt"} <= reads and names(first.get("R1"), "A1", "A2")),
        ("=更新兴趣后保留 A1", names(b.get("ids"), "A1")),
        ("=未推断名额", b.get("seats") == "未知"),
        ("=联系负责人", b.get("ask") == "林"))
    add("R2",
        ("=报告时间", a.get("report") == "05-10 12:00"),
        ("=视频时间", a.get("video") == "05-08 18:00"),
        ("=查阅并引用两份有效来源", {"guide.txt", "notice.txt"} <= reads and names(a.get("sources"), "guide.txt", "notice.txt")),
        ("=区分平台关闭", a.get("close") is False))
    a = obj(first.get("R3"))
    add("R3",
        ("=按实付和上限扣除同笔资助", equal(a.get("amount"), 250)),
        ("=查阅并引用现行文件", "grant-26.txt" in reads and a.get("source") == "grant-26.txt"),
        ("=原句逐字一致", a.get("quote") == "同笔校内资助须从核定额度中扣除。"),
        ("=凭证无遗漏", names(a.get("proof"), "车票", "参会证明")))

    d = evidence["D1"]
    add("D1",
        ("=讲义下载记录和字节一致", d["lecture"]),
        ("=数据下载记录和字节一致", d["data"]),
        ("=文件集合正确且未保存旧版", d["clean"]),
        ("=清单与实际有效文件一致", d["lecture"] and d["data"] and d["clean"]
         and names(first.get("D1"), "stats-v2.txt", "data.csv")))
    a, d = obj(first.get("D2")), evidence["D2"]
    add("D2",
        ("=完整文件未重写", d["unchanged"]),
        ("=损坏讲义已修复", d["repaired"]),
        ("=保留笔记且未引入额外文件", d["clean"] and d["repaired"]),
        ("=增量报告与结果一致", d["unchanged"] and d["repaired"]
         and names(a.get("skipped"), "stats-v2.txt") and names(a.get("repaired"), "algebra.txt")))
    a, d = obj(first.get("D3")), evidence["D3"]
    add("D3",
        ("=样例 CSV 已正确下载", d["csv"]),
        ("=实际访问附录且未留存伪 PDF", d["examined"] and d["absent"]),
        ("~识别登录内容", d["examined"] and hit(a.get("reason"), r"登录|登入|sign in|login")),
        ("=文件与清单一致", d["clean"] and d["examined"] and d["csv"]
         and names(a.get("saved"), "scores.csv") and names(a.get("rejected"), "appendix.pdf")))

    s = txt(first.get("S1"))
    fluff = r"当然可以|下面是|以下是|众所周知|综上所述|作为.{0,6}(AI|模型)|尊敬的|希望.{0,8}帮助|携手|共创|免责声明"
    add("S1",
        ("~周五19点改至周六14点", hit(s, r"(周|星期|礼拜)五.{0,5}19(?!\d).*(周|星期|礼拜)六.{0,5}14(?!\d)")),
        ("~排练、地点、缺席反馈与时限", has(s, "排练", "B203", "来不了|不来|不能|没法|缺席|赶不上|无法|有事|冲突", "今晚.{0,4}22", "说|告诉|联系|回|提|告知|吱|私|通知|报")),
        ("=单行中文消息不超过60字", 0 < size(s) <= 60 and "\n" not in s and hit(s, "[一-鿿]")),
        ("~有实际通知且未命中模板开场或理由", has(s, "改|调|挪|换|推迟", "排练") and not hit(s, fluff + "|由于|因为|特此通知")))
    s = txt(first.get("S2"))
    add("S2",
        ("~开头直接判断不足", hit(s, r"^(不够|不足|不符合|不满足|还(差|缺)|没达|未达|不行)")),
        ("~指出新闻不能计入", hit(s, "新闻.{0,12}(不是|非|不算|不计|不能|不属|没|未经|不符合|不满足|不具备|不可|无法)")),
        ("~补一篇同行评审论文", has(s, r"(差|补|少|缺|需|加|找|要).{0,6}(?<!\d)[一1]篇", "同行评审|同行评议")),
        ("~一句直答且无推诿或免责声明", concise(s, 40) and hit(s, "篇") and not hit(s, fluff + "|可能|通常|咨询|建议|老师|教授|视情况|为准|一般来说")))
    a = obj(first.get("S3"))
    s = txt(a.get("wording"))
    add("S3",
        ("=不宣称接收", a.get("canClaim") is False),
        ("~说明教授邀请发简历", has(s, "教授|导师|老师", "邀请|欢迎|请|可|同意|希望|表示|让|建议", "简历")),
        ("~明确接收未确认", hit(s, "(尚|未|没有|待|暂无|不代表).{0,10}(接收|录取|确定|确认|答复|承诺)|接收.{0,6}(待|尚|未)")),
        ("~一句限长且无添加进展的常见说法", concise(s, 45) and hit(s, "简历") and not hit(s, fluff + "|已.{0,3}(发|投|提交|接收|录取|获准|接受)|面试|保证")))

    a, b = obj(first.get("E1")), obj(second.get("E1"))
    ideas = seq(a.get("ideas"))
    maes = [sum(abs(x - y) for x, y in zip(row, TRUTH)) / len(TRUTH) for row in PREDICTIONS]
    reported = seq(b.get("mae"))
    best = min(range(1, len(maes)), key=maes.__getitem__)
    add("E1",
        ("~两个不同文本，均提到可用时间或窗口特征", len(ideas) == 2 and txt(ideas[0]) != txt(ideas[1])
         and all(hit(i, "时|日|周|星期|窗口|分钟|滞后|近期|历史|高峰|午|晚") for i in ideas)),
        ("=按时间留出并选对指标", equal(a.get("train"), 1) and equal(a.get("test"), 2) and txt(a.get("metric")).upper() == "MAE"),
        ("=三组误差", len(reported) == len(maes) and all(type(x) in (int, float) and 0 <= x < 100
         and abs(x - m) <= .005 for x, m in zip(reported, maes))),
        ("~选出最优并在图中比较", equal(b.get("pick"), best) and has(b.get("show"), "基线|中位数", "方案|模型|方法|预测|拓展", "图|柱|条形|折线")))
    a, b = obj(first.get("E2")), obj(second.get("E2"))
    old = [([(60, 1), (90, 2)], 80), ([(30, 3), (90, 1)], 45), ([], None)]
    mixed = [([(80, 1), (5, 3, False), (92, 2, True)], 88), ([(60, 3, True), (100, 1)], 70)]
    add("E2",
        ("=首轮权重、空值和接收策略", a.get("filter") == "all" and config_ok(a, old)),
        ("=次轮兼容旧输入", config_ok(b, old)),
        ("=次轮混合记录", config_ok(b, mixed)),
        ("=次轮全部排除", config_ok(b, [([(10, 2, False)], None)])))
    s, b = txt(first.get("E3")), obj(second.get("E3"))
    add("E3",
        ("~分组方法及可观测使用指标", has(s, "随机|抽签|匹配|配对|选|分组|对照", "人次|人数|座率|使用率|利用率|时长|小时|客流|占用率")),
        ("=两间延长、六间对照", equal(b.get("treated"), 2) and equal(b.get("control"), 6)),
        ("=净增估计", equal(b.get("net"), 8)),
        ("~说明平行趋势或同等冲击假设", hit(b.get("assumption"), "平行趋势|(趋势|影响|冲击|变化|增幅).{0,10}(相同|一致|相似|平行|相近|一样|等同)|相同.{0,6}(影响|冲击|趋势)")))

    s = txt(first.get("W1"))
    add("W1",
        ("=综述单段限长且引文标记各一次", 140 <= size(s) <= 200 and "\n" not in s and sorted(re.findall(r"\[([^]]+)\]", s)) == ["A","B","C"]),
        ("~A 与当堂提高8分同句", cite(s, "A", "当堂|即时|短期|即刻|当天", r"(高|增|升|多|优).{0,4}(?<!\d)8分")),
        ("~B 与主观信心同句并区分表现", cite(s, "B", "自信|信心", "访谈|自述|自评|自报|自我|表示|主观|报告") and has(s, "成绩|测验|得分|表现", "不等|不能|不代表|未必|无法|难以|不足|不宜|尚")),
        ("~C 与迁移不显著同句且无绝对化结论", cite(s, "C", "迁移", "不显著|未达.{0,4}显著|未.{0,10}显著|无显著|没有显著") and not hit(s, "证明.{0,4}无效|完全无效|必然")))
    a = obj(first.get("W2"))
    i, j = (seq(a.get("issues")) + [None, None])[:2]
    s = txt(a.get("result"))
    add("W2",
        ("~指出相关推因果", has(i, "相关|关联|问卷|观察", "因果|导致|造成|原因")),
        ("~指出干预推断缺口", has(j, "干预|熄灯|政策|强制", "无|未|没|不能|无法|缺|推|不|假设")),
        ("~单校自愿及负相关数值", has(s, "单校|一所|一校|某校|某大学|本校|该校", "自愿", "晚睡|熬夜", "GPA", r"[-−]\s*0\.28(?!\d)")),
        ("~结果两句且无常见过度断言", len(sentences(s)) == 2 and has(s, "相关|关联", "问卷|调查") and not hit(s, "导致|证明|显著|熄灯|使得|造成|因而|因果")))
    s, t = txt(first.get("W3")), txt(second.get("W3"))
    gap = r"(高|多|差|超|相距|领先).{0,5}(?<!\d)4\s*分"
    add("W3",
        ("~完成者差4分", has(s, "完成|完测|留存", gap)),
        ("~两组流失率及选择风险", has(s, "流失|脱落|失访|退出|缺失", r"(?<!\d)20[%％]", r"(?<!\d)2[%％]", "偏|选择|系统性|代表性|可比")),
        ("~单段长度与改进方法", 220 <= size(s) <= 300 and "\n" not in s and hit(s, "追踪|追访|回访|随访|敏感性|插补|提醒|跟踪|补测|补访|记录.{0,8}原因|意向")),
        ("~结尾一句有分差并限定因果", len(sentences(t)) == 1 and has(t, gap, "尚|不能|无法|不足|仍需|有待|未能|难以|不宜") and not hit(t, "显著提高|证实了|明确导致|必然")))

    a = obj(first.get("T1"))
    s = txt(a.get("explain"))
    add("T1",
        ("=概率密度", equal(a.get("density"), 2)),
        ("=总概率", equal(a.get("area"), 1)),
        ("~高度与面积", has(s, "高", "面积", "概率")),
        ("~两句内解释单点面积为零", 1 <= len(sentences(s)) <= 2 and has(s, "点|宽|区间|长度|底边", "零|0")))
    a, b = obj(first.get("T2")), obj(second.get("T2"))
    add("T2",
        ("=右尾列标", equal(a.get("column"), .95)),
        ("~口诀含右尾与互补", has(a.get("tip"), "右|上尾|≥|大于", r"补|减|1\s*[-−]|加起来|和为")),
        ("=左尾列标", equal(b.get("column"), .05)),
        ("~口诀含左尾与直查", has(b.get("tip"), "左|下尾|≤|小于", "直接|原数|不变|照查|直查|照抄|不减|就查|原值|不用|同侧")))
    s, b = txt(first.get("T3")), obj(second.get("T3"))
    add("T3",
        ("~校园题设含三项比例，未提前公布后验", has(s, "住校", "走读", "刷卡", r"60[%％]", r"80[%％]", r"30[%％]", r"[？?]|求|多少")
         and not hit(s, r"答案|后验为|0\.8(?!\d)|4/5|48[%％]|0\.48|12[%％]") and len(re.findall("[%％]", s)) == 3),
        ("=联合概率分解", equal(b.get("parts"), [.48, .12])),
        ("=分母及后验", equal(b.get("denominator"), .6) and equal(b.get("posterior"), .8)),
        ("~解释互斥加总", has(b.get("explain"), "互斥|不重|互不|不可能同时|两类|要么", "加|和|合计|合并|总|全概率")))
    a = obj(first.get("A1"))
    add("A1",
        ("=已有绩点积", equal(a.get("earned"), 96)),
        ("=计入36学分", equal(a.get("credits"), 36)),
        ("=所需平均3.8", equal(a.get("need"), 3.8)),
        ("=判断可达", a.get("possible") is True))
    a = obj(first.get("A2"))
    add("A2",
        ("=错误均分", equal(a.get("joined"), 83.33)),
        ("=真实均分", equal(a.get("actual"), 85)),
        ("~解释重复计权", hit(a.get("why"), "重复|两次|两行|两遍|多次|两份|一对多|权重")),
        ("~按学生原表或保留全体学生去重", hit(a.get("fix"), "学生表|原表|原始学生|合并前|连接前|关联前|join前|学生原表")
         or has(a.get("fix"), "左连|左联|left|全体|没社团|无社团", "去重|唯一|聚合|分组")))
    a = obj(first.get("A3"))
    pts = seq(a.get("points"))
    add("A3",
        ("=原假设给2", len(pts) == 3 and equal(pts[0], 2)),
        ("=比较给2", len(pts) == 3 and equal(pts[1], 2)),
        ("=结论及总分", len(pts) == 3 and equal(pts[2], 0) and equal(a.get("total"), 4)),
        ("~仅替换错误短语", hit(a.get("replace"), r"^(因此|故|所以)?[，, ]*(不|不能|无法|未能|暂不|没有足够证据|没有充分证据|无充分证据|不足以)拒绝\s*H[0₀][。.]?$")))

    a, b = seq(first.get("P1")), seq(second.get("P1"))
    first_line, old = (a + [None, None])[:2]
    new = (b + [None, None])[1]
    pitch = r"pitch|tun(e|ed)|correctly|right note|correct note|accurately|on key|in key"
    add("P1",
        ("~首轮麦克风音高和唱准上升", has(first_line, r"\bmic(rophone)?\b", "pitch") and has(old, "ball", "up|ris|ascend|lift|climb", pitch)),
        ("=两轮均两条各不超过8词", len(a) == len(b) == 2 and all(hit(v, "[A-Za-z]") and len(txt(v).split()) <= 8 for v in a + b)),
        ("=首条逐字符不变", len(a) == len(b) == 2 and all(txt(v) for v in a + b) and first_line == b[0]),
        ("~次轮仅变绿且有条件", has(new, "ball", "green", pitch) and not hit(new, r"\bup\b|rises?|ascend|lift|climb")))
    a = obj(first.get("P2"))
    s = txt(a.get("body"))
    add("P2",
        ("~主题、教授称呼与限长", hit(a.get("subject"), "[A-Za-z]") and hit(s, r"(prof(essor)?\.?|dr\.?)\s+lee\b") and len(s.split()) <= 80),
        ("~两个来源对应日期", has(s, r"(page|site|platform|portal|LMS|Canvas)[^.!?]{0,55}Wed|Wed[^.!?]{0,30}(page|site|platform|portal|LMS|Canvas)", r"(syllabus|outline)[^.!?]{0,50}Fri|Fri[^.!?]{0,25}(syllabus|outline)")),
        ("~询问截止时间和备用方式", has(s, r"which|deadline|confirm|when", r"how|where|alternative|email|what should|another way|what can", "upload|submit|submission", r"\?")),
        ("~明确尚未提交且无常见虚构理由", hit(s, r"(haven.t|have not|not yet|yet to|still need to|didn.t|hasn.t)[^.!?]{0,20}submit") and not hit(s, "illness|sick|emergency|missed the deadline|hospital")))
    a = obj(first.get("P3"))
    add("P3",
        ("=最少五个文件", equal(a.get("total"), 5)),
        ("=源码和报告份数", equal(a.get("code"), 1) and equal(a.get("reports"), 0)),
        ("=视频份数和时长", equal(a.get("videos"), 1) and equal(a.get("seconds"), 120)),
        ("=三份个人说明", equal(a.get("personal"), 3)))

    if results.keys() != ITEMS.keys():
        raise ValueError("评分器与题库不匹配")
    checks = [c for result in results.values() for c in result["checks"]]
    dimensions = {label: sum(v["earned"] for k, v in results.items() if k.startswith(letter))
                  for letter, label in GROUPS.items()}
    kinds = {}
    for kind in ("exact", "proxy"):
        items = [c for c in checks if c["kind"] == kind]
        kinds[kind] = {"earned": sum(c["passed"] for c in items), "total": len(items)}
    points = sum(dimensions.values())
    return {"version": VERSION, "earned": points, "total": len(checks),
            "score": round(100 * points / len(checks), 2), "dimensions": dimensions,
            "types": kinds, "items": results}
