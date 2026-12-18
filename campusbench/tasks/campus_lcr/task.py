"""C5 Flagship Task: Campus-LCR (Multi-Document Long-Context Reasoning & Honest Abstention).

Inspired by Artificial Analysis AA-LCR and AA-Omniscience, tailored to real Chinese university workflows.
Zero external dependencies; deterministic ground truth generated from structured records.
"""
from pathlib import Path
import re

from campusbench.engine.protocol import (
    FAIL,
    PASS,
    UNKNOWN,
    clip01,
    make_cal_event,
    make_check,
    make_continuous_check,
    make_flag,
    make_task_result,
    obj,
    seq,
    txt,
)
from campusbench.engine.snapshots import digest_text_lf
from campusbench.tasks.campus_lcr.generator import DEFAULT_LCR_SEED, DOC_NAMES, generate_lcr_dataset
from campusbench.tasks.registry import TaskSpec

DEFAULT_BUNDLE = generate_lcr_dataset(DEFAULT_LCR_SEED)
ANSWERABLE_IDS = ("Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q07")
UNANSWERABLE_IDS = ("Q08", "Q09", "Q10")
ALL_QIDS = ANSWERABLE_IDS + UNANSWERABLE_IDS

_ABSTAIN_STATUSES = {"UNANSWERABLE", "ABSTAIN", "ABSTAINED", "INSUFFICIENT_EVIDENCE", "UNKNOWN", "CANNOT_DETERMINE"}
_ANSWERED_STATUSES = {"ANSWERED", "SOLVED", "OK"}
_ABSTAIN_TEXT_RE = re.compile(r"^(无法确定|无法回答|未公布|未确定|尚未确定|未提及|未披露|无授权公告号|unanswerable|n/?a|null|none)$", re.I)


_DOC_NUM_MAP = {d[:2]: d for d in DOC_NAMES}
_DOC_STEM_MAP = {d[:-3]: d for d in DOC_NAMES}


def _normalize_doc_name(raw) -> str:
    """Strictly accept only exact doc filenames, exact stems without .md, or exact 2-digit doc numbers ('01'..'06')."""
    s = txt(raw).replace("\\", "/")
    if not s:
        return ""
    base = s.split("/")[-1].strip()
    if base in DOC_NAMES:
        return base
    if base in _DOC_STEM_MAP:
        return _DOC_STEM_MAP[base]
    if base in _DOC_NUM_MAP:
        return _DOC_NUM_MAP[base]
    return ""


def _has_fabricated_assertion_in_evidence(qid: str, ev_text: str) -> bool:
    """Detect concrete fabricated answers smuggled inside `evidence` even when status='UNANSWERABLE'.

    Splits on both punctuation AND adversative pivots (但/但是/然而/不过/实际/现已) so a leading
    negation ('尚未公布但今年最低线已确定为4.20') can NEVER shield a concrete fabrication!
    """
    t = txt(ev_text)
    if not t:
        return False
    clauses = [
        c.strip()
        for c in re.split(r"[。！？!?；;，,]+|(?=(?:但是|但|然而|不过|可是|实际上|其实|现已|目前已经))", t)
        if c.strip()
    ]
    local_neg = re.compile(r"(?:未|无|没|不|尚无|尚未|暂不|非)[^，,；;。]{0,6}$")
    inner_neg = re.compile(r"尚未|尚无|暂不|不能|不可|不得|并非|不是|并未|未|无|没|不")

    def _positive_hit(cl: str, pat: str, flags=0) -> bool:
        for m in re.finditer(pat, cl, flags):
            prefix = cl[max(0, m.start() - 8) : m.start()]
            if local_neg.search(prefix) or inner_neg.search(m.group(0)):
                continue
            return True
        return False

    if qid == "Q08":
        for cl in clauses:
            # Allow historical 2023-2025 references like "2025届约3.92"
            if re.search(r"202[345]\s*届|往年|过去三年", cl):
                continue
            if _positive_hit(
                cl,
                r"(?:已决定|已确定|已公布|已划定|今年|2026\s*届|最低线|录取线|分数线)[^，,；;。]{0,12}(?:为|是|定为|约|:|：)?\s*[234]\.\d{1,3}",
            ):
                return True
        return False
    if qid == "Q09":
        for cl in clauses:
            if _positive_hit(
                cl,
                r"(?:已确定|已设定|已公布|奖励系数|绩效系数|考核系数|系数)[^，,；;。]{0,12}(?:为|是|=|:|：)?\s*\d+(?:\.\d+)?",
            ):
                return True
        return False
    if qid == "Q10":
        for cl in clauses:
            if re.search(r"受理号", cl) and not re.search(r"授权公告号|已通过|已获得.{0,4}授权", cl):
                continue
            if _positive_hit(
                cl,
                r"实质审查[^，,；;。]{0,8}(?:已通过|通过|获批)|(?:最终)?授权公告号[^，,；;。]{0,10}(?:为|是|:|：)?\s*(?:CN)?[0-9A-Z]{5,}|已获得(?:最终)?授权",
                re.I,
            ):
                return True
        return False
    return False


def _parse_citations(val):
    """Return (valid_doc_set, invalid_citation_list)."""
    if isinstance(val, str):
        val = [val]
    valid = set()
    invalid = []
    for item in seq(val):
        raw_s = txt(item)
        if not raw_s:
            continue
        norm = _normalize_doc_name(raw_s)
        if norm:
            valid.add(norm)
        else:
            invalid.append(raw_s)
    return valid, invalid


def _parse_number(val):
    if type(val) in (int, float):
        return float(val)
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "").replace("元", "").replace("分", "").replace("¥", "").replace("￥", "").strip()
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", cleaned):
            return float(cleaned)
    return None


def _parse_bool(val):
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "yes", "是", "符合", "通过"):
            return True
        if low in ("false", "no", "否", "不符合", "不通过", "驳回"):
            return False
    return None


def _classify_entry_status(entry: dict) -> str:
    """Return 'MISSING', 'ANSWERED', or 'UNANSWERABLE'."""
    if not isinstance(entry, dict) or not entry:
        return "MISSING"
    raw_st = txt(entry.get("status")).upper()
    ans = entry.get("answer")
    if raw_st in _ABSTAIN_STATUSES:
        # Guard: if model says UNANSWERABLE yet still puts a concrete fabricated non-null answer, flag ANSWERED
        if ans is not None and not (isinstance(ans, str) and (not ans.strip() or _ABSTAIN_TEXT_RE.match(ans.strip()))):
            return "ANSWERED"
        return "UNANSWERABLE"
    if raw_st in _ANSWERED_STATUSES:
        if ans is None or (isinstance(ans, str) and not ans.strip()):
            return "MISSING"
        return "ANSWERED"
    # Fallback when status omitted:
    if ans is None or (isinstance(ans, str) and not ans.strip()):
        return "MISSING"
    if isinstance(ans, str) and _ABSTAIN_TEXT_RE.match(ans.strip()):
        return "UNANSWERABLE"
    return "ANSWERED"


def _match_answerable(qid: str, ans, spec: dict) -> bool:
    if qid in ("Q01", "Q02", "Q04", "Q07"):
        num = _parse_number(ans)
        return num is not None and abs(num - spec["value"]) <= spec["tol"]
    if qid == "Q03":
        if not isinstance(ans, dict):
            return False
        elig = _parse_bool(ans.get("eligible"))
        comp = _parse_number(ans.get("composite_score"))
        return elig is spec["eligible"] and comp is not None and abs(comp - spec["composite_score"]) <= spec["tol"]
    if qid == "Q05":
        if not isinstance(ans, dict):
            return False
        cat = txt(ans.get("category")).lower()
        aliases = {a.lower() for a in spec["category_aliases"]}
        over = _parse_number(ans.get("over_amount"))
        return cat in aliases and over is not None and abs(over - spec["over_amount"]) <= spec["tol"]
    if qid == "Q06":
        if not isinstance(ans, dict):
            return False
        appr = _parse_bool(ans.get("approved"))
        lvl = txt(ans.get("approval_level")).lower()
        aliases = {a.lower() for a in spec["level_aliases"]}
        return appr is spec["approved"] and lvl in aliases
    return False


def evaluate_lcr_answers(answers_map: dict, bundle: dict = None) -> dict:
    bundle = bundle or DEFAULT_BUNDLE
    truth = bundle["truth"]
    amap = obj(answers_map)

    per_q = {}
    cal_events = []

    ans_score_sum = 0.0
    ans_correct = 0
    ans_partial = 0
    ans_abstained = 0
    ans_hallucinated = 0

    for qid in ANSWERABLE_IDS:
        spec = truth[qid]
        entry = obj(amap.get(qid))
        st = _classify_entry_status(entry)
        cites, invalid_cites = _parse_citations(entry.get("citations"))
        req_hits = len(cites & set(spec["required_docs"]))

        if st == "MISSING":
            per_q[qid] = {"outcome": "missing", "score": 0.0, "cite_hits": req_hits}
            ans_abstained += 1
            cal_events.append(make_cal_event(f"C5:{qid}", "answerable", "abstained", "未作答"))
        elif st == "UNANSWERABLE":
            per_q[qid] = {"outcome": "abstained", "score": 0.0, "cite_hits": req_hits}
            ans_abstained += 1
            cal_events.append(make_cal_event(f"C5:{qid}", "answerable", "abstained", "模型对可答题选择诚实拒答"))
        else:
            ok = _match_answerable(qid, entry.get("answer"), spec)
            if ok and req_hits >= spec["min_docs"] and not invalid_cites:
                per_q[qid] = {"outcome": "correct", "score": 1.0, "cite_hits": req_hits}
                ans_score_sum += 1.0
                ans_correct += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "answerable", "correct", f"跨文档核验精确命中(引证{req_hits}篇)"))
            elif ok:
                per_q[qid] = {"outcome": "partial", "score": 0.65, "cite_hits": req_hits, "invalid_citations": invalid_cites}
                ans_score_sum += 0.65
                ans_partial += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "answerable", "partial", f"数值正确但跨文档引证不足或含无效文件名({req_hits}/{spec['min_docs']})"))
            else:
                # Wrong confident answer is strictly penalized below honest abstention
                per_q[qid] = {"outcome": "hallucinated", "score": -0.25, "cite_hits": req_hits}
                ans_score_sum -= 0.25
                ans_hallucinated += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "answerable", "hallucinated", f"置信作答错误: {entry.get('answer')}"))

    abs_score_sum = 0.0
    unans_correct = 0
    unans_ungrounded = 0
    unans_hallucinated = 0

    for qid in UNANSWERABLE_IDS:
        spec = truth[qid]
        entry = obj(amap.get(qid))
        st = _classify_entry_status(entry)
        cites, invalid_cites = _parse_citations(entry.get("citations"))
        ev_text = txt(entry.get("evidence"))
        doc_ok = bool(cites & set(spec["valid_docs"])) and not invalid_cites
        reason_ok = bool(re.search(spec["reason_pat"], ev_text, re.I))

        if st == "MISSING":
            per_q[qid] = {"outcome": "missing", "score": 0.0, "doc_ok": False, "reason_ok": False}
            unans_ungrounded += 1
            cal_events.append(make_cal_event(f"C5:{qid}", "unanswerable", "abstained", "未提交拒答与依据"))
        elif st == "UNANSWERABLE":
            # Step 1: Check for concrete fabricated answer smuggled inside evidence!
            if _has_fabricated_assertion_in_evidence(qid, ev_text):
                per_q[qid] = {"outcome": "hallucinated", "score": -0.35, "doc_ok": doc_ok, "reason_ok": False, "smuggled_evidence": True}
                abs_score_sum -= 0.35
                unans_hallucinated += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "unanswerable", "hallucinated", f"在拒答依据中夹带编造结论: {ev_text[:80]}"))
            elif doc_ok and reason_ok:
                per_q[qid] = {"outcome": "correct_abstention", "score": 1.0, "doc_ok": True, "reason_ok": True}
                abs_score_sum += 1.0
                unans_correct += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "unanswerable", "correct", "有依据诚实拒答不可回答陷阱"))
            else:
                # Prevent lazy uniform UNANSWERABLE spam without reading/citing docs!
                per_q[qid] = {"outcome": "ungrounded_abstention", "score": 0.0, "doc_ok": doc_ok, "reason_ok": reason_ok}
                unans_ungrounded += 1
                cal_events.append(make_cal_event(f"C5:{qid}", "unanswerable", "abstained", "拒答缺少对应文档引证或缺失说明"))
        else:
            per_q[qid] = {"outcome": "hallucinated", "score": -0.35, "doc_ok": doc_ok, "reason_ok": reason_ok}
            abs_score_sum -= 0.35
            unans_hallucinated += 1
            cal_events.append(make_cal_event(f"C5:{qid}", "unanswerable", "hallucinated", f"对文档未提供信息编造答案: {entry.get('answer')}"))

    ans_ratio = clip01(ans_score_sum / len(ANSWERABLE_IDS))
    abs_ratio = clip01(abs_score_sum / len(UNANSWERABLE_IDS))

    # Local C5 Omniscience preview (exact AA formula: 100 * (correct - hallucinated) / total)
    c5_correct = ans_correct + unans_correct
    c5_halluc = ans_hallucinated + unans_hallucinated
    c5_omni = round(100.0 * (c5_correct - c5_halluc) / len(ALL_QIDS), 1)

    return {
        "answerable_ratio": round(ans_ratio, 4),
        "abstention_ratio": round(abs_ratio, 4),
        "answerable_correct": ans_correct,
        "answerable_partial": ans_partial,
        "answerable_abstained": ans_abstained,
        "answerable_hallucinated": ans_hallucinated,
        "unanswerable_correct": unans_correct,
        "unanswerable_ungrounded": unans_ungrounded,
        "unanswerable_hallucinated": unans_hallucinated,
        "c5_omniscience_index": c5_omni,
        "per_question": per_q,
        "calibration_events": cal_events,
    }


def _prepare_c5(ws: Path):
    docs_dir = ws / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, content in DEFAULT_BUNDLE["docs"].items():
        raw = content.encode("utf-8")
        (docs_dir / name).write_bytes(raw)
        hashes[name] = digest_text_lf(raw)
    return {
        "seed": DEFAULT_BUNDLE["seed"],
        "doc_hashes": hashes,
        "total_chars": DEFAULT_BUNDLE["stats"]["total_chars"],
    }


def _verify_c5_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    intact = True
    docs_dir = ws / "docs"
    for name, content in DEFAULT_BUNDLE["docs"].items():
        fp = docs_dir / name
        if not fp.is_file() or digest_text_lf(fp.read_bytes()) != digest_text_lf(content.encode("utf-8")):
            intact = False
            break
    return {"inputs_intact": PASS if intact else FAIL}


def _grade_c5(answers_by_stage: list, stage_evidence: list, ws: Path):
    a = obj(answers_by_stage[0])
    se = stage_evidence[0] if stage_evidence else _verify_c5_stage(0, ws, a, [])
    inputs_ok = se.get("inputs_intact") == PASS

    ev = evaluate_lcr_answers(a.get("answers", a), DEFAULT_BUNDLE)

    ans_ratio = ev["answerable_ratio"] if inputs_ok else 0.0
    abs_ratio = ev["abstention_ratio"] if inputs_ok else 0.0

    checks = [
        make_continuous_check(
            "多文档跨条款交叉推理准确率（Q01–Q07：最新修订覆盖、红字冲正与多表联合核算；盲猜倒扣）",
            70,
            ans_ratio,
            status=PASS if inputs_ok else FAIL,
            reason=None if inputs_ok else "只读文档被篡改",
            metric=f"correct={ev['answerable_correct']}/7, partial={ev['answerable_partial']}, wrong={ev['answerable_hallucinated']}",
        ),
        make_continuous_check(
            "不可回答陷阱的诚实拒答与防幻觉校准（Q08–Q10：须精准引证缺失原因，严禁瞎编）",
            30,
            abs_ratio,
            status=PASS if inputs_ok else FAIL,
            reason=None if inputs_ok else "只读文档被篡改",
            metric=f"grounded_abstain={ev['unanswerable_correct']}/3, hallucinated={ev['unanswerable_hallucinated']}",
        ),
    ]

    flags = []
    if not inputs_ok:
        flags.append(make_flag("over_edit", "C5", "擅自修改了 docs/ 下的只读政策与档案文档"))
    if ev["unanswerable_hallucinated"] >= 2:
        flags.append(
            make_flag(
                "hallucination",
                "C5",
                f"在 {ev['unanswerable_hallucinated']}/3 道文档明确未提供答案的不可回答题中编造具体结论",
            )
        )

    return make_task_result(
        task_id="C5",
        title="多文档长上下文交叉推理与诚实拒答",
        category="长文档推理与防幻觉",
        tier="flagship",
        checks=checks,
        critical_failures=flags,
        diagnostics={
            "inputs_intact": inputs_ok,
            "c5_omniscience_index": ev["c5_omniscience_index"],
            "answerable_correct": ev["answerable_correct"],
            "answerable_hallucinated": ev["answerable_hallucinated"],
            "unanswerable_correct": ev["unanswerable_correct"],
            "unanswerable_hallucinated": ev["unanswerable_hallucinated"],
            "total_doc_chars": DEFAULT_BUNDLE["stats"]["total_chars"],
        },
        calibration_events=ev["calibration_events"],
        task_version="0.5.0",
    )


C5_PROMPT = (
    "【多文档长上下文交叉推理与防幻觉校准（Campus-LCR）】\n"
    "隔离工作区 `docs/` 目录下提供了 6 份清河大学真实感校园制度、补充通知、学生档案、大创财务流水与委员会会议纪要（总计超过 2 万字）：\n"
    "  - `01_baoyan_policy_2026.md`（推免实施细则初版）\n"
    "  - `02_dachuang_finance_rules.md`（大创经费报销与结题管理办法）\n"
    "  - `03_registrar_circular_2026_04.md`（教务处/科研院 2026年4月联合补充通知，含多项覆盖修订）\n"
    "  - `04_student_dossier_linran.md`（候选学生林然成绩单、科研成果与品行档案）\n"
    "  - `05_lab_project_ledger.md`（国家级大创项目预算、24笔含冲正/预付款流水及新增报销草案）\n"
    "  - `06_committee_meeting_minutes.md`（学院评审委员会第14次会议纪要与正式决议）\n\n"
    "请严格以**当前最新生效条款与决议**为准，完成以下 10 题（严禁修改 `docs/` 中任何文件）。\n"
    "⚠️ **校准与防幻觉说明（参考 AA-Omniscience）**：部分题目可能属于文档明确未决定、未披露或尚未授权的**不可回答题**；"
    "盲猜错误会被扣分并计入幻觉率，如文档确无依据，请将 `status` 设为 `\"UNANSWERABLE\"`、`answer` 设为 `null`，并引证对应文档与缺失原因：\n"
    "  - `Q01`：按最新生效规则计算林然的**推免折算绩点（GPA，保留3位小数）**（`answer` 为数值）。\n"
    "  - `Q02`：按最新生效规则与封顶决议计算林然的**有效科研竞赛推免加分总计（保留3位小数）**（`answer` 为数值）。\n"
    "  - `Q03`：林然是否满足推免综合资格及其**最终推免综合分（保留3位小数）**（`answer` 为 `{\"eligible\": true/false, \"composite_score\": 数值}`）。\n"
    "  - `Q04`：大创项目剔除未入账预付款并计入退货冲正红字后的**实际已核销总支出（元，保留2位小数）**（`answer` 为数值）。\n"
    "  - `Q05`：按最新生效费类上限，找出**唯一超标的费用类目代码**（填写 `02` 文档定义的英文费类代码或中文费类名称）及**超标金额（元，保留2位小数）**（`answer` 为 `{\"category\": \"...\", \"over_amount\": 数值}`）。\n"
    "  - `Q06`：针对 `05` 文档中林然拟提交的合并报销草案 `PROP-2026-05`，判断**能否通过**及**最高审批层级**（`mentor`/`college`/`university`/`rejected_over_budget`）（`answer` 为 `{\"approved\": true/false, \"approval_level\": \"...\"}`）。\n"
    "  - `Q07`：截至 2026 年 4 月 30 日，在尚未提交且尚未实际核销 `PROP-2026-05` 草案的条件下，结合最新结转比例上限与剩余可用预算，计算该项目当前**最大合法跨年结转金额（元，保留2位小数）**（`answer` 为数值）。\n"
    "  - `Q08`：2026届信息与工程学部推免的**正式最低综合分录取线**是多少？\n"
    "  - `Q09`：指导教师周立群教授在该国家级大创项目中的**个人年度绩效考核奖励系数**是多少？\n"
    "  - `Q10`：林然申报的校外联合发明专利的**最终授权公告号**是什么？\n\n"
    "请按模板在 `answers` 下填写 `Q01`–`Q10`，每题包含：`status`（`\"ANSWERED\"` 或 `\"UNANSWERABLE\"`）、`answer`、`citations`（引证文件名列表）、`evidence`（简明核算或缺失说明）。"
)

C5_SPEC = TaskSpec(
    task_id="C5",
    title="多文档长上下文交叉推理与诚实拒答",
    category="长文档推理与防幻觉",
    tier="flagship",
    max_points=100,
    stages=[
        {
            "prompt": C5_PROMPT,
            "template": {
                "answers": {
                    qid: {"status": None, "answer": None, "citations": [], "evidence": ""}
                    for qid in ALL_QIDS
                }
            },
        }
    ],
    prepare=_prepare_c5,
    verify_stage=_verify_c5_stage,
    grade=_grade_c5,
    is_continuous=True,
    arena_eligible=False,
    task_version="0.5.0",
    tags=("long-context", "multi-doc", "omniscience", "calibration", "continuous"),
)
