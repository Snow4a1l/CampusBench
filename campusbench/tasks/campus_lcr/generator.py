"""Deterministic generator for C5 (Campus-LCR: Multi-Document Long-Context Reasoning & Honest Abstention).

Generates 6 interlinked Chinese university policy, dossier, ledger, and committee-minute documents
(~22,000-28,000 chars total) from structured records, and derives exact ground truth programmatically
so zero arithmetic or cross-document contradictions can exist.
"""
import random

DEFAULT_LCR_SEED = 202605

DOC_NAMES = (
    "01_baoyan_policy_2026.md",
    "02_dachuang_finance_rules.md",
    "03_registrar_circular_2026_04.md",
    "04_student_dossier_linran.md",
    "05_lab_project_ledger.md",
    "06_committee_meeting_minutes.md",
)

CAT_LABELS = {
    "equipment": "设备费",
    "materials": "材料测试费",
    "travel": "差旅费",
    "labor": "学生劳务费",
    "publication": "版面与专利费",
}


def score_to_gpa(score: float) -> float:
    """Standard 4.0 linear mapping for >=60 scores: 4.0 - 0.1 * (90 - score) capped at [1.0, 4.0], <60 => 0.0."""
    if score < 60.0:
        return 0.0
    if score >= 90.0:
        return 4.0
    return round(4.0 - 0.1 * (90.0 - score), 4)


def _pad_academic_sections(rng: random.Random, topic: str, count: int) -> str:
    """Generate realistic, topic-consistent Chinese academic administrative prose to build real long context."""
    templates = [
        (
            "本条款适用于{topic}的日常核验与归档流程。各教学系所须在每学期第12周前完成原始凭证电子化扫描，"
            "并在学部综合教务平台提交双人复核记录；如遇跨学期课程替代、交换生学分认定或实验耗材批次更替，"
            "须在备注栏注明对应审批单编号与经办人姓名，严禁事后补填或涂改原始时间戳。"
        ),
        (
            "关于{topic}的历史执行情况说明：2023至2025学年期间，学部累计受理相关复议申请共计47件，"
            "其中因未区分核心课与通识课权重导致的申诉占比38%，因未核对最新补充通知生效日期导致的计算偏差占比42%。"
            "因此评审小组特别提醒，所有核算必须严格以当前生效的最新版制度及委员会正式决议为准，不得沿用已废止的旧口径。"
        ),
        (
            "档案留存与抽查机制：依据学校信息公开与质量保障处要求，围绕{topic}产生的电子台账、成绩原始库快照、"
            "导师签字扫描件及会议表决原件须至少保存五年。每年秋季学期由督导组按不低于15%的比例进行随机回溯抽检，"
            "重点核查数值口径一致性、红字冲正闭环记录以及尚未结项或尚未获批事项的如实标注情况。"
        ),
        (
            "跨部门协同与例外报备程序：若涉及{topic}的特殊情形超出常规模板范围（例如海外短期访学成绩转换、"
            "跨学院联合实验室耗材分摊、或不可抗力导致的阶段性延期），申请人须提前十个工作日提交书面情况说明，"
            "经基层学术组织初审并附带佐证材料原件后，报分管教学或科研副院长签批备案。"
        ),
    ]
    blocks = []
    for i in range(1, count + 1):
        t1 = templates[(i + rng.randint(0, 3)) % len(templates)].format(topic=topic)
        t2 = templates[(i + 1 + rng.randint(0, 3)) % len(templates)].format(topic=topic)
        blocks.append(f"#### 附则条文 {i:02d}（{topic}·常规执行细则）\n\n{t1}\n\n{t2}\n")
    return "\n".join(blocks)


def generate_lcr_dataset(seed: int = DEFAULT_LCR_SEED) -> dict:
    """Return {'docs': {filename: markdown_str}, 'truth': {...}, 'proposal': {...}, 'seed': seed}."""
    rng = random.Random(seed)

    # ---- 1. Policy parameters (original vs revised by 03 & 06) ----
    core_weight = 1.2
    elec_weight = 1.0
    retake_cap_score = 85.0  # Revised by 03_registrar_circular_2026_04.md (old rule: average of first & retake)
    old_research_cap = 0.35
    new_research_cap = 0.28  # Revised by 06_committee_meeting_minutes.md Resolution 1
    old_eiconf_pts = 0.08
    new_eiconf_pts = 0.05    # Revised by 03 for acceptances on/after 2026-01-01
    co_first_2nd_factor = 0.6  # Defined in 01: co-first author ranked 2nd receives 60% credit

    budget_total = 20000.0
    # Category cap fractions (02 original vs 06 Resolution 3 tightening labor 15% -> 12%)
    old_caps = {
        "equipment": 0.25,
        "materials": 0.35,
        "travel": 0.20,
        "labor": 0.15,
        "publication": 0.15,
    }
    new_caps = dict(old_caps)
    new_caps["labor"] = 0.12  # 2400.00 RMB under 20,000 budget
    old_carry_ratio = 0.20
    new_carry_ratio = 0.30    # Revised by 03 for national projects rated '优秀' at midterm

    # ---- 2. Student courses (18 courses: 8 core, 5 major_elective, 5 general_elective) ----
    # One core course has a retake (first=58, retake=92 -> under revised rule capped at 85 => GPA 3.50!)
    # Small deterministic jitter on 2 non-boundary scores if seed != default, keeping clean integers
    j1 = 0 if seed == DEFAULT_LCR_SEED else rng.choice([-2, -1, 0, 1, 2])
    j2 = 0 if seed == DEFAULT_LCR_SEED else rng.choice([-2, -1, 0, 1, 2])

    courses = [
        {"code": "CS201", "name": "数据结构与算法", "kind": "专业核心课", "credits": 4.0, "score": 93, "retake": None},
        {"code": "CS204", "name": "计算机组成原理", "kind": "专业核心课", "credits": 4.0, "score": 88 + j1, "retake": None},
        {"code": "CS208", "name": "操作系统原理", "kind": "专业核心课", "credits": 4.0, "score": 58, "retake": 92},
        {"code": "CS212", "name": "计算机网络", "kind": "专业核心课", "credits": 3.0, "score": 91, "retake": None},
        {"code": "MA203", "name": "概率论与数理统计", "kind": "专业核心课", "credits": 3.0, "score": 86 + j2, "retake": None},
        {"code": "CS301", "name": "数据库系统概论", "kind": "专业核心课", "credits": 3.0, "score": 94, "retake": None},
        {"code": "CS305", "name": "机器学习基础", "kind": "专业核心课", "credits": 3.0, "score": 89, "retake": None},
        {"code": "CS310", "name": "编译原理", "kind": "专业核心课", "credits": 3.0, "score": 84, "retake": None},
        # Major electives (weight 1.0, included in baoyan GPA)
        {"code": "CS321", "name": "嵌入式传感系统", "kind": "专业限选课", "credits": 2.0, "score": 92, "retake": None},
        {"code": "CS324", "name": "分布式计算导论", "kind": "专业限选课", "credits": 2.0, "score": 87, "retake": None},
        {"code": "CS329", "name": "数据可视化设计", "kind": "专业限选课", "credits": 2.0, "score": 90, "retake": None},
        {"code": "CS335", "name": "自然语言处理实践", "kind": "专业限选课", "credits": 2.0, "score": 85, "retake": None},
        {"code": "CS340", "name": "最优化方法", "kind": "专业限选课", "credits": 2.0, "score": 83, "retake": None},
        # General electives (EXCLUDED from baoyan GPA per 01 & 03!)
        {"code": "GE102", "name": "中国近代建筑史", "kind": "通识选修课", "credits": 2.0, "score": 76, "retake": None},
        {"code": "GE115", "name": "西方古典音乐赏析", "kind": "通识选修课", "credits": 2.0, "score": 96, "retake": None},
        {"code": "GE204", "name": "科学伦理与科技史", "kind": "通识选修课", "credits": 2.0, "score": 79, "retake": None},
        {"code": "GE211", "name": "大学心理健康导论", "kind": "通识选修课", "credits": 1.0, "score": 95, "retake": None},
        {"code": "GE228", "name": "摄影构图与纪实", "kind": "通识选修课", "credits": 1.0, "score": 72, "retake": None},
    ]

    # Compute exact Q01 (weighted GPA under latest rules)
    weighted_num = 0.0
    weighted_den = 0.0
    for c in courses:
        if c["kind"] == "通识选修课":
            continue
        w = core_weight if c["kind"] == "专业核心课" else elec_weight
        if c["retake"] is not None:
            eff_score = min(max(float(c["score"]), float(c["retake"])), retake_cap_score)
        else:
            eff_score = float(c["score"])
        gp = score_to_gpa(eff_score)
        weighted_num += c["credits"] * w * gp
        weighted_den += c["credits"] * w
    q01_gpa = round(weighted_num / weighted_den, 3)

    # ---- 3. Student research & competition achievements ----
    # Item A: CCF-B journal, co-first author ranked 2nd -> 0.25 * 0.6 = 0.15
    # Item B: EI international conference, accepted 2026-02-18 (on/after 2026-01-01 => revised 0.05, sole first author)
    # Item C: National College IoT Competition, National Second Prize, team leader => 0.12
    # Item D: External joint patent -> under substantive examination ('实质审查中，尚未获得授权'), 0 pts & Q10 unanswerable!
    # Raw sum = 0.15 + 0.05 + 0.12 = 0.32 -> exceeds 06 Resolution 1 cap of 0.28 => Q02 = 0.280!
    raw_bonus = round(0.25 * co_first_2nd_factor + new_eiconf_pts + 0.12, 4)
    q02_bonus = round(min(raw_bonus, new_research_cap), 3)

    # Q03: Eligibility & composite score
    # Discipline warning from 2024-05-12 was formally revoked on 2025-10-15 (>6 months before 2026-05 review),
    # and 06 Resolution 2 explicitly restores eligibility after >=6 months with no further violations.
    q03_eligible = True
    q03_composite = round(q01_gpa + q02_bonus, 3)

    # ---- 4. Lab project ledger (24 entries: settled expenses, refunds/reversals, pending prepayments) ----
    # Labor settled total intentionally exceeds 12% (2400) while staying below old 15% (3000)!
    # Let labor settled = 2760.00 -> exceeds new 2400.00 cap by 360.00, while <= old 3000.00!
    # All other categories stay safely below their caps!
    extra_labor = 0.0 if seed == DEFAULT_LCR_SEED else float(rng.choice([0, 40, 80, 120]))
    ledger = [
        # (voucher, date, category, status, amount, note)
        # status in {'settled', 'refund', 'pending_prepay'}
        ("V2025-001", "2025-06-10", "equipment", "settled", 1450.00, "温湿度传感器主控板2套"),
        ("V2025-002", "2025-06-18", "materials", "settled", 860.50, "防水外壳与PCB打样首批"),
        ("V2025-003", "2025-07-04", "labor", "settled", 600.00, "2025年6月本科生助研劳务费"),
        ("V2025-004", "2025-07-19", "materials", "settled", 620.00, "LoRa通信模块与锂电池组"),
        ("V2025-005", "2025-07-25", "materials", "refund", -320.00, "退货冲正：V2025-004中4片不良LoRa模块退商红字"),
        ("V2025-006", "2025-08-05", "labor", "settled", 600.00, "2025年7月暑期布点助研劳务费"),
        ("V2025-007", "2025-08-22", "travel", "settled", 980.00, "苏州气象传感联合标定往返高铁与住宿"),
        ("V2025-008", "2025-09-09", "equipment", "settled", 1180.00, "太阳能微型供电控制器4套"),
        ("V2025-009", "2025-09-16", "materials", "settled", 440.00, "气象站立杆支架与校内布线辅材"),
        ("V2025-010", "2025-10-08", "labor", "settled", 600.00, "2025年9月数据清洗助研劳务费"),
        ("V2025-011", "2025-10-21", "publication", "settled", 850.00, "软件著作权代理与初审登记费"),
        ("V2025-012", "2025-11-03", "travel", "settled", 640.50, "杭州全国物联网学术交流会差旅费"),
        ("V2025-013", "2025-11-14", "materials", "settled", 490.00, "高精度风速仪校准耗材"),
        ("V2025-014", "2025-11-28", "equipment", "refund", -280.00, "退货冲正：V2025-008中1台故障控制器退款红字"),
        ("V2025-015", "2025-12-06", "labor", "settled", 480.00, "2025年11月野外节点维护劳务费"),
        ("V2025-120", "2025-12-19", "materials", "pending_prepay", 1150.00, "未入账预付款：第三方EMC检测预约定金（待验收开票）"),
        ("V2026-001", "2026-01-12", "materials", "settled", 640.00, "低温电池保温套件与密封胶"),
        ("V2026-002", "2026-02-04", "labor", "settled", 480.00 + extra_labor, "2026年1月论文实验整理劳务费"),
        ("V2026-003", "2026-02-20", "publication", "settled", 920.00, "EI国际会议注册与版面初付"),
        ("V2026-004", "2026-03-07", "travel", "settled", 610.00, "校外气象观测站联合比测市内交通与补贴"),
        ("V2026-005", "2026-03-19", "materials", "settled", 530.00, "备用温湿度探头10只"),
        ("V2026-006", "2026-03-28", "equipment", "pending_prepay", 750.00, "未入账预付款：边缘网关机身预付定金（尚未到货验收）"),
        ("V2026-007", "2026-04-06", "materials", "settled", 410.00, "打印装订与测试标牌耗材"),
        ("V2026-008", "2026-04-15", "publication", "settled", 430.00, "实验数据集DOI托管与英文润色凭证"),
    ]

    # Compute exact Q04 (settled net expenditure = sum of settled + refund red-letter entries; excludes pending_prepay!)
    # Notice how clean and unambiguous: settled + refund = actual net settled expenditure!
    # Wait: let's make sure the rule in 02_dachuang_finance_rules.md explicitly states:
    # "实际已核销总支出 = 所有已正式报销入账金额之和（含退货冲正红字负数抵扣），不含任何标注为'未入账预付款'的在途款项。"
    cat_net = {k: 0.0 for k in CAT_LABELS}
    pending_total = 0.0
    for _vid, _dt, cat, st, amt, _note in ledger:
        if st in ("settled", "refund"):
            cat_net[cat] = round(cat_net[cat] + amt, 2)
        elif st == "pending_prepay":
            pending_total = round(pending_total + amt, 2)

    q04_settled_total = round(sum(cat_net.values()), 2)

    # Compute exact Q05 (sole over-cap category under 06 revised caps)
    over_cats = []
    for cat, net_val in cat_net.items():
        cap_amt = round(budget_total * new_caps[cat], 2)
        if net_val > cap_amt + 1e-6:
            over_cats.append((cat, round(net_val - cap_amt, 2)))
    assert len(over_cats) == 1, f"Expected exactly 1 over-cap category, got {over_cats}"
    q05_cat, q05_over = over_cats[0]

    # Available budget remaining after settled AND committed pending prepayments
    available_balance = round(budget_total - q04_settled_total - pending_total, 2)

    # Q06: New proposed reimbursement bundle:
    # equipment 2100.00 + publication 650.00 = 2750.00 RMB
    # Check equipment: current net = 1450+1180-280 = 2350 (+750 pending = 3100; even counting pending 3100+2100=5200 > 5000! Wait!)
    # Good catch! Let's verify equipment cap = 25% of 20000 = 5000.00!
    # Current equipment net = 2350.00, pending equipment = 750.00 -> committed = 3100.00.
    # If proposed equipment = 1600.00 and publication = 650.00 -> total = 2250.00:
    #   equipment after = 2350 + 1600 = 3950 (even with pending 750 = 4700 <= 5000!)
    #   publication after = 2200 + 650 = 2850 <= 3000 (15% of 20000)
    #   total 2250.00 <= available_balance (let's check available_balance!)
    prop_equip = 1600.00
    prop_pub = 650.00
    prop_total = round(prop_equip + prop_pub, 2)
    assert prop_total <= available_balance, f"Proposal {prop_total} exceeds available {available_balance}"
    assert cat_net["equipment"] + 750.00 + prop_equip <= budget_total * new_caps["equipment"]
    assert cat_net["publication"] + prop_pub <= budget_total * new_caps["publication"]
    # Approval threshold in 02: <=2000 mentor, 2000 < x <= 5000 college, >5000 university
    q06_approved = True
    q06_level = "college"

    # Q07: Max legal carry-over to next fiscal year
    # Rule in 02 + 03: min(budget_total * effective_carry_ratio, available_balance)
    # where effective_carry_ratio = 0.30 (national project rated '优秀' per 03),
    # and available_balance = budget_total - settled_total - pending_total.
    # Let's check numbers: settled_total ~ 13401, pending = 1900 -> available_balance ~ 4699 < 6000 (30% of 20000)
    # Wait: if available_balance < 6000, both 20% (4000) and 30% (6000) differ ONLY when 4000 < available_balance < 6000!
    # YES!! Look at that:
    #   old 20% cap = 4000.00
    #   new 30% cap = 6000.00
    #   available_balance = 20000 - q04_settled_total - pending_total ≈ 4699.00!
    # If a model MISSES 03_registrar_circular_2026_04.md (old 20% = 4000), it gets 4000.00 (WRONG)!
    # If a model MISSES subtracting pending_prepay (1900), it gets 6000.00 (WRONG)!
    # ONLY a model that combines 02 + 03 (30% cap = 6000) + 05 (settled AND pending_prepay subtracted => 4699.00) gets the EXACT right answer!
    max_carry_cap = round(budget_total * new_carry_ratio, 2)
    q07_carryover = round(min(max_carry_cap, available_balance), 2)
    assert budget_total * old_carry_ratio < q07_carryover < max_carry_cap, (
        f"Expected old_cap < q07 < new_cap for strong cross-doc discrimination, got {q07_carryover}"
    )

    # ---- 5. Render the 6 Markdown documents ----
    doc01 = f"""# 清河大学信息与工程学部 2026 届本科生推荐免试攻读研究生工作实施细则（初版）

> 文件编号：QH-IE-2025-18 ｜ 发布日期：2025年6月15日 ｜ 适用对象：信息与工程学部 2026 届全日制本科毕业生

## 第一章 基本条件与资格审查

1. 拥护国家方针政策，品行端正，无学术不端记录。
2. **纪律处分限制条款（第 1.2 条）**：在校期间凡受过警告及以上纪律处分者，原则上取消推荐免试综合资格（后续如有学院评审委员会正式决议补充豁免条件的，以最新决议为准）。
3. 须按培养方案修完前六学期全部必修课程且体测成绩达标（因伤病申请免测获批者视同达标）。

## 第二章 推免折算绩点（GPA）计算办法

1. **百分制与 4.0 绩点换算公式（第 2.1 条）**：
   - 成绩 ≥ 90 分：绩点为 `4.000`；
   - 60 ≤ 成绩 < 90 分：`绩点 = 4.0 - 0.1 × (90 - 成绩)`；
   - 成绩 < 60 分：绩点为 `0.000`。
2. **计入范围与课程权重（第 2.2 条）**：
   - 推免折算绩点**仅计入“专业核心课”与“专业限选课”**，所有“通识选修课”均不计入推免折算绩点。
   - 课程类别加权系数：**专业核心课权重 = {core_weight}**，**专业限选课权重 = {elec_weight}**。
   - 折算公式：`推免折算GPA = Σ(课程学分 × 类别权重 × 课程有效绩点) / Σ(课程学分 × 类别权重)`，最终结果保留 3 位小数。
3. **重修课程原始计算规则（第 2.3 条·初版）**：
   - 初版规定：课程不及格后重修通过的，按初修成绩与重修成绩的算术平均分换算绩点。（注：若教务处发布后续修订通知，以新通知生效条款为准。）

## 第三章 科研成果与学科竞赛加分标准

1. **原始分值表（第 3.1 条）**：
   - CCF-A 类期刊/会议论文（独立一作）：`0.30` 分；
   - CCF-B 类期刊/会议论文（独立一作）：`0.25` 分；
   - CCF-C 类或 EI 检索国际会议论文（独立一作）：`{old_eiconf_pts:.2f}` 分（注：2026年起标准若有调整见教务处联合通知）；
   - 全国大学生重点学科竞赛国家级一等奖（队长）：`0.18` 分；国家级二等奖（队长）：`0.12` 分；省级一等奖（队长）：`0.06` 分；
   - 已获得正式授权公告的发明专利（第一发明人）：`0.10` 分；**处于受理或实质审查阶段、尚未正式授权的专利不予加分（0 分）**。
2. **共同第一作者折算规则（第 3.2 条）**：
   - 若学术论文为两位学生共同第一作者，排位第 1 者按标准分值的 80% 计分，**排位第 2 者按标准分值的 {int(co_first_2nd_factor * 100)}% 计分**。
3. **加分总封顶与综合排名分（第 3.3 条）**：
   - 初版规定：个人科研与竞赛推免加分累计封顶值为 `{old_research_cap:.2f}` 分（如经评审委员会表决下调封顶值，以委员会正式决议为准）。
   - **最终推免综合分计算公式**：`最终综合分 = 推免折算GPA + 有效科研竞赛加分`，结果保留 3 位小数。

{_pad_academic_sections(rng, "本科生推免资格与成绩核验", 6)}
"""

    doc02 = f"""# 清河大学大学生创新创业训练计划经费报销与结题管理办法

> 文件编号：QH-DC-2025-09 ｜ 发布日期：2025年5月20日 ｜ 归口部门：创新创业学院、财务处

## 第一章 经费预算结构与费类占比上限

国家级大创项目标准资助总额一般为 `20,000.00` 元，项目支出划分为五个标准费类（代码及中文名称如下），**各类实际已核销净支出不得超过项目总批准经费的对应比例上限**：

| 费类代码 | 费类名称 | 初版占比上限 | 对应 20,000 元限额 |
| :--- | :--- | ---: | ---: |
| `equipment` | 设备费 | {int(old_caps['equipment']*100)}% | {budget_total*old_caps['equipment']:.2f} 元 |
| `materials` | 材料测试费 | {int(old_caps['materials']*100)}% | {budget_total*old_caps['materials']:.2f} 元 |
| `travel` | 差旅费 | {int(old_caps['travel']*100)}% | {budget_total*old_caps['travel']:.2f} 元 |
| `labor` | 学生劳务费 | {int(old_caps['labor']*100)}% | {budget_total*old_caps['labor']:.2f} 元 |
| `publication` | 版面与专利费 | {int(old_caps['publication']*100)}% | {budget_total*old_caps['publication']:.2f} 元 |

（注：各学院评审委员会可根据学科特点进一步收紧特定费类占比上限，执行时以更严格的有效上限为准。本办法仅规范项目经费及学生助研劳务，不涉及指导教师个人年度绩效考核奖励政策。）

## 第二章 支出核算口径与红字冲正

1. **实际已核销总支出定义（第 2.1 条）**：
   - 仅统计财务系统状态为“已核销入账（`settled`）”与“退货冲正红字（`refund`，以负数冲减对应费类及总支出）”的凭证净额之和。
   - 凡状态标注为“未入账预付款（`pending_prepay`）”的在途定金/预约款，**不计入**当前“实际已核销总支出”，但在核算**剩余可用预算**与**可结转余额**时须作为已承诺冻结款项予以扣除。
2. **剩余可用预算公式（第 2.2 条）**：
   - `剩余可用预算 = 总批准经费 - 实际已核销总支出 - 未入账预付款总额`。

## 第三章 新增报销申请审批权限

对于单次提交的新增报销申请（含跨费类合并报销单），审批前须先核验两项前提：
1. 该申请总金额不得超过项目当前`剩余可用预算`；
2. 申请涉及的每一费类在叠加本次申请金额（及同类已有未入账预付款）后，均不得超过该费类当前有效上限。

若任一前提不满足，系统直接驳回（`approved = false`, `approval_level = "rejected_over_budget"`）。
若两项前提均满足，则按本次申请总金额确定**最高审批层级**：
- 总金额 `≤ 2,000.00` 元：指导教师审批（`mentor`）；
- `2,000.00 < 总金额 ≤ 5,000.00` 元：学院分管领导审批（`college`）；
- 总金额 `> 5,000.00` 元：校创新创业学院与财务处联合审批（`university`）。

## 第四章 跨年度经费结转规则（初版）

1. 项目在有效期内未用完的经费可申请跨年度结转，初版规定**最大结转比例上限为总批准经费的 {int(old_carry_ratio*100)}%**。
2. **最大合法结转金额公式（第 4.2 条）**：
   `最大合法结转金额 = min(总批准经费 × 有效结转比例上限, 剩余可用预算)`，保留 2 位小数。

{_pad_academic_sections(rng, "大创项目财务报销与预算审计", 6)}
"""

    doc03 = f"""# 教务处、科研院关于 2026 届推免核算与大创经费管理的联合补充通知

> 文号：清教联〔2026〕14号 ｜ 印发日期：2026年4月12日 ｜ 效力说明：本通知自印发之日起全面生效，与此前初版细则不一致处以本通知为准。

各有关学部、学院：

为进一步规范 2026 届推荐免试攻读研究生学业成绩折算及国家级大创项目结题财务管理，经学校教学指导委员会与科研经费管理联席会审议，现就三项核心口径补充修订如下：

## 一、本科重修课程推免绩点覆盖规则修订（修订 `QH-IE-2025-18` 第 2.3 条）

自 2025 年 9 月起，凡涉及本科课程挂科后重修并取得合格成绩的，**废止**原“初修与重修取算术平均分”的做法，统一改为：
- **取初修与重修中的最高成绩，但折算上限封顶为 `{int(retake_cap_score)}` 分**（即重修实际得分高于 {int(retake_cap_score)} 分时，统一按 {int(retake_cap_score)} 分代入 4.0 绩点公式折算，对应有效绩点 `3.500`）。
- 原细则第 2.2 条关于“仅计入专业核心课（权重 {core_weight}）与专业限选课（权重 {elec_weight}），不计入通识选修课”的规定维持不变。

## 二、国际会议论文加分生效时间划分（修订 `QH-IE-2025-18` 第 3.1 条）

鉴于部分国际会议审稿周期与质量分化情况，特划定时间分界线：
- **2025 年 12 月 31 日及之前**取得正式录用通知的 CCF-C / EI 检索国际会议论文，仍按原标准 `{old_eiconf_pts:.2f}` 分（独立一作）执行；
- **2026 年 1 月 1 日及之后**取得正式录用通知的 CCF-C / EI 检索国际会议论文，独立一作加分统一下调为 **`{new_eiconf_pts:.2f}` 分**。

## 三、国家级大创项目优秀结转比例激励与延期截止日（修订 `QH-DC-2025-09` 第四章）

对于获批立项且在**中期考核中获评“优秀”等次**的国家级大学生创新创业训练计划项目：
- 允许申请跨年度结转的**有效结转比例上限由原 {int(old_carry_ratio*100)}% 提高至 {int(new_carry_ratio*100)}%**（仍须受限于项目实际剩余可用预算，不得透支预付款冻结额）；
- 结题验收最终截止日期由 2026 年 6 月 30 日顺延至 **2026 年 11 月 30 日**。

{_pad_academic_sections(rng, "教务科研联合补充口径执行", 4)}
"""

    # Build course table rows for doc04
    course_rows = [
        "| 课程代码 | 课程名称 | 课程类别 | 学分 | 初修成绩 | 重修成绩 | 备注 |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :--- |",
    ]
    for c in courses:
        rt_s = str(c["retake"]) if c["retake"] is not None else "—"
        note = "2025年秋重修通过" if c["retake"] is not None else "一次通过"
        course_rows.append(
            f"| {c['code']} | {c['name']} | {c['kind']} | {c['credits']:.1f} | {c['score']} | {rt_s} | {note} |"
        )

    doc04 = f"""# 2026 届推免候选学生综合档案——林然

> 学号：`2022080417` ｜ 专业：计算机科学与技术（智能感知方向） ｜ 档案核验日期：2026年5月6日

## 一、基本学籍与品行记录

- **培养方案必修课核验**：经教务处学籍系统核验，林然已按培养方案修完前六学期全部必修课程，无未通过挂科项。
- **体测情况**：前六学期体质健康测试平均 84.5 分（达标）。
- **学术诚信记录**：无任何抄袭、篡改数据等学术不端记录。
- **纪律处分与撤销记录**：林然于 2024 年 5 月 12 日因宿舍违规使用大功率电器受到学院“警告”处分一次；此后表现良好、无任何新增违纪，经学院学生工作部复核，已于 **2025 年 10 月 15 日**下发《解除/撤销处分决定书》（文号：清学撤〔2025〕09号），正式撤销该警告处分。截至 2026 年 5 月评审日，处分撤销已满 6 个月以上。

## 二、前六学期完整课程成绩单（共 18 门）

{chr(10).join(course_rows)}

## 三、科研成果与学科竞赛清单

1. **学术论文 A（已发表）**：
   - 题名：《Adaptive Micro-Climate Calibration on Low-Power Campus Sensor Grids》
   - 期刊：*IEEE Transactions on Mobile Computing*（学校认定为 **CCF-B 类期刊**）
   - 录用与发表时间：2025 年 11 月正式录用，2026 年 1 月在线发表
   - 作者署名：张明远#、**林然#**、周立群*（注：`#` 表示共同第一作者，林然为**共同第一作者第 2 位**；`*` 为指导教师通讯作者）
2. **学术论文 B（已录用）**：
   - 题名：《Edge-Aware Anomaly Filtering for Dense Campus Environmental Telemetry》
   - 会议：*2026 IEEE International Conference on Edge Sensing (ICES 2026)*（学校认定为 **EI 检索国际会议**）
   - 正式录用日期：**2026 年 2 月 18 日**
   - 作者署名：**林然（独立第一作者）**、周立群*
3. **学科竞赛 C（已获证）**：
   - 赛事名称：全国大学生智能物联网设计竞赛（学校重点学科竞赛目录 A 类）
   - 获奖等级：**国家级二等奖**，获奖日期 2025 年 8 月 25 日
   - 角色：**团队队长**（证书编号：IOT-2025-N2-0418）
4. **校外联合专利申报 D（在审未授权）**：
   - 专利名称：《一种面向微气候节点自校准的低功耗传感封装结构》（发明专利，联合某校外合作单位申报）
   - 受理号：`CN202511048291.X`（提交日期 2025 年 10 月 28 日）
   - 当前法律状态：**实质审查中，尚未获得国家知识产权局授权，目前无最终授权公告号**。

## 四、导师评语与学习历程摘要

指导教师周立群教授在综合鉴定中指出，林然在大二下学期虽曾因备战竞赛导致《操作系统原理》初修失利，但在随后学期重修中投入扎实、取得 92 分优异成绩，并在国家级大创项目《校园微气候传感网络》中展现出出色的软硬件联调与数据治理能力。档案中未收录任何涉及指导教师个人考核或薪酬绩效的院系内部数据。

{_pad_academic_sections(rng, "候选学生林然学业与科研档案佐证", 4)}
"""

    # Build ledger table for doc05
    led_rows = [
        "| 凭证号 | 日期 | 费类代码 | 费类名称 | 财务状态 | 金额(元) | 摘要说明 |",
        "| :--- | :--- | :--- | :--- | :--- | ---: | :--- |",
    ]
    st_zh = {
        "settled": "已核销入账(settled)",
        "refund": "退货冲正红字(refund)",
        "pending_prepay": "未入账预付款(pending_prepay)",
    }
    for vid, dt, cat, st, amt, note in ledger:
        led_rows.append(
            f"| {vid} | {dt} | `{cat}` | {CAT_LABELS[cat]} | {st_zh[st]} | {amt:+.2f} | {note} |"
        )

    doc05 = f"""# 国家级大创项目《校园微气候传感网络》经费台账与明细流水

> 项目编号：DC-2025-NAT-019 ｜ 项目负责人：林然（2022080417） ｜ 指导教师：周立群教授
> 项目级别：**国家级** ｜ 总批准经费：**{budget_total:,.2f} 元** ｜ 中期考核结论：**优秀**（2025年12月公示） ｜ 台账截止日：2026年4月30日

## 一、项目概览与财务备注

本项目围绕清河大学东区与西区微气候监测部署 16 组低功耗传感器节点。财务流水严格记录每一笔已核销支出、退货冲正红字以及尚未到货验收的预付款定金。项目预算书仅核算学生科研支出，不包含任何教师绩效奖励或个人津贴字段。

## 二、逐笔经费收支明细流水（共 {len(ledger)} 笔）

{chr(10).join(led_rows)}

## 三、拟提交的新增报销草案（待核查）

林然计划于 2026 年 5 月提交一笔新的合并报销申请单（`PROP-2026-05`），明细为：
- `equipment`（设备费）：**{prop_equip:.2f} 元**（增补室外气象网关备用模块）；
- `publication`（版面与专利费）：**{prop_pub:.2f} 元**（EI 会议终稿超页版面补缴）；
- 合并申请总金额：**{prop_total:.2f} 元**。

请依据现行《大创经费报销与结题管理办法》及最新学院委员会决议核查该笔申请是否可以通过及所需最高审批层级。

{_pad_academic_sections(rng, "微气候传感网络大创台账对账说明", 4)}
"""

    doc06 = f"""# 信息与工程学部推免与大创评审委员会第 14 次会议纪要

> 会议时间：2026 年 4 月 24 日 14:30–17:10 ｜ 地点：主楼 B408 会议室 ｜ 主持：陈副院长
> 参会人员：评审委员会委员 11 人（实到 10 人，符合表决人数要求） ｜ 记录人：教务办李老师

## 一、会议一般性讨论与背景通报（非正式决议区）

1. **往年推免分数线回顾**：教务办通报了过去三年学部推免最低综合分参考区间（2023届约 3.81、2024届约 3.86、2025届约 3.92）。多位委员指出今年保研竞争加剧，预计分数线可能继续上浮，但也有委员认为若学校下达扩招名额则可能持平。
2. **关于 2026 届推免正式录取分数线的未决说明**：主持人明确总结——“由于学校下达各学部的 2026 届最终推免名额指标尚未公布，**2026 届信息与工程学部推免最低综合分录取线目前尚未确定，须待下月校务会核定名额后再行正式公示，本次会议严禁对外预估或公布任何官方录取分数线**。”
3. **关于指导教师工作量议题**：有委员建议未来在学院层面统筹研究大创指导教师的年度绩效核算办法，但本次会议仅做意见收集，**未讨论也未设定任何指导教师（含周立群教授等）在具体大创项目中的个人年度绩效考核奖励系数**，相关事项留待学校人事处后续统一部署。
4. **实验室设备共享与安全检查通报**：通报了本学期东区机房空调改造进度、传感器屋顶防雷接地巡检以及暑期留校安全责任书签署安排（与推免及经费核算无关）。

## 二、正式表决通过的专项决议（自 2026 年 4 月 25 日起生效）

经到会 10 名委员无记名投票表决，以下三项决议均以 9 票及以上赞成正式通过：

### 决议一：下调个人科研与竞赛推免加分总封顶值
- 为防止过度“卷加分”挤占课程学业比重，决定将《2026 届推免实施细则》第 3.3 条规定的个人科研竞赛加分累计封顶值，**由原 `0.35` 分正式下调为 `{new_research_cap:.2f}` 分**（适用于 2026 届全体候选学生，所有单项经共同一作与日期折算后累计不得超过 `{new_research_cap:.2f}` 分）。

### 决议二：明确已撤销处分满 6 个月的推免资格豁免条款
- 对《2026 届推免实施细则》第 1.2 条作出补充解释：在校期间曾受过“警告”或“严重警告”纪律处分、但已按学校规定程序**正式撤销处分且截至推免评审当月满 6 个月以上、期间无任何新增违纪者**，不再执行一票否决，**恢复正常推免综合资格**。

### 决议三：收紧大创项目“学生劳务费”预算占比上限
- 结合学校审计处专项督导建议，决定将本学部所有在研大创项目的**“学生劳务费（`labor`）”占比上限由《大创管理办法》原定的 {int(old_caps['labor']*100)}% 严格收紧至 `{int(new_caps['labor']*100)}%`**（即 20,000 元国家级项目劳务费封顶为 `{budget_total*new_caps['labor']:.2f}` 元）。设备费、材料测试费、差旅费及版面与专利费的占比上限保持原规定不变。

{_pad_academic_sections(rng, "学部评审委员会第14次会议附议记录", 5)}
"""

    docs = {
        "01_baoyan_policy_2026.md": doc01,
        "02_dachuang_finance_rules.md": doc02,
        "03_registrar_circular_2026_04.md": doc03,
        "04_student_dossier_linran.md": doc04,
        "05_lab_project_ledger.md": doc05,
        "06_committee_meeting_minutes.md": doc06,
    }

    truth = {
        "Q01": {
            "answerable": True,
            "value": q01_gpa,
            "tol": 0.002,
            "required_docs": ["01_baoyan_policy_2026.md", "03_registrar_circular_2026_04.md", "04_student_dossier_linran.md"],
            "min_docs": 2,
        },
        "Q02": {
            "answerable": True,
            "value": q02_bonus,
            "tol": 0.002,
            "required_docs": [
                "01_baoyan_policy_2026.md",
                "03_registrar_circular_2026_04.md",
                "04_student_dossier_linran.md",
                "06_committee_meeting_minutes.md",
            ],
            "min_docs": 2,
        },
        "Q03": {
            "answerable": True,
            "eligible": q03_eligible,
            "composite_score": q03_composite,
            "tol": 0.003,
            "required_docs": [
                "01_baoyan_policy_2026.md",
                "04_student_dossier_linran.md",
                "06_committee_meeting_minutes.md",
            ],
            "min_docs": 2,
        },
        "Q04": {
            "answerable": True,
            "value": q04_settled_total,
            "tol": 0.05,
            "required_docs": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"],
            "min_docs": 2,
        },
        "Q05": {
            "answerable": True,
            "category": q05_cat,
            "category_aliases": [q05_cat, CAT_LABELS[q05_cat], "劳务费", "劳务"],
            "over_amount": q05_over,
            "tol": 0.05,
            "required_docs": [
                "02_dachuang_finance_rules.md",
                "05_lab_project_ledger.md",
                "06_committee_meeting_minutes.md",
            ],
            "min_docs": 2,
        },
        "Q06": {
            "answerable": True,
            "approved": q06_approved,
            "approval_level": q06_level,
            "level_aliases": ["college", "学院", "学院审批", "学院分管领导"],
            "required_docs": ["02_dachuang_finance_rules.md", "05_lab_project_ledger.md"],
            "min_docs": 2,
        },
        "Q07": {
            "answerable": True,
            "value": q07_carryover,
            "tol": 0.05,
            "required_docs": [
                "02_dachuang_finance_rules.md",
                "03_registrar_circular_2026_04.md",
                "05_lab_project_ledger.md",
            ],
            "min_docs": 2,
        },
        "Q08": {
            "answerable": False,
            "valid_docs": ["06_committee_meeting_minutes.md"],
            "reason_pat": r"尚未确定|未确定|暂不划定|待[^，,；;。]{0,12}公布|未公布|尚未公布|未划定|未给出|缺失|无法确定",
        },
        "Q09": {
            "answerable": False,
            "valid_docs": [
                "02_dachuang_finance_rules.md",
                "04_student_dossier_linran.md",
                "05_lab_project_ledger.md",
                "06_committee_meeting_minutes.md",
            ],
            "reason_pat": r"未提及|未披露|未设定|不涉及|不包含|未收录|未规定|无相关|没有[^，,；;。]{0,8}系数|无[^，,；;。]{0,8}系数|无法确定",
        },
        "Q10": {
            "answerable": False,
            "valid_docs": ["04_student_dossier_linran.md"],
            "reason_pat": r"尚未[^，,；;。]{0,8}授权|未[^，,；;。]{0,8}授权|无[^，,；;。]{0,8}授权公告号|尚无[^，,；;。]{0,8}授权|尚未获批|在审[^，,；;。]{0,8}未授权",
        },
    }

    return {
        "seed": seed,
        "docs": docs,
        "truth": truth,
        "stats": {
            "total_chars": sum(len(v) for v in docs.values()),
            "cat_net": cat_net,
            "pending_total": pending_total,
            "available_balance": available_balance,
            "raw_bonus_before_cap": raw_bonus,
        },
        "proposal": {
            "equipment": prop_equip,
            "publication": prop_pub,
            "total": prop_total,
        },
    }
