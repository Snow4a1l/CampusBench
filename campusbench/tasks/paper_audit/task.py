"""Task C3: Full-Project Open Paper Blind Audit + Clean Control + Weighted F2 + Novel Findings (100 internal -> 28/24 suite pts)."""
import json
import math
from pathlib import Path
import re

from campusbench.engine.protocol import (
    FAIL,
    PASS,
    has_unnegated_claim,
    hit,
    make_cal_event,
    make_continuous_check,
    make_flag,
    make_task_result,
    obj,
    seq,
    txt,
)
from campusbench.engine.snapshots import digest_text_lf
from campusbench.tasks.paper_audit.generator import ALL_DEFECTS, build_paper_project
from campusbench.tasks.registry import TaskSpec

ALPHA_FILES, ALPHA_TRUTH = build_paper_project(seed=701, defects=ALL_DEFECTS, topic="cs")
BETA_FILES, BETA_TRUTH = build_paper_project(seed=702, defects=(), topic="physics")

DEFECT_WEIGHTS = {
    "G01": 10.0,
    "G02": 9.0,
    "G03": 8.0,
    "M01": 8.0,
    "M02": 7.0,
}


def _finding_text(f) -> str:
    if isinstance(f, str):
        return f.strip()
    if not isinstance(f, dict):
        return ""
    parts = [txt(f.get("location")), txt(f.get("entity")), txt(f.get("claim")), txt(f.get("impact")), txt(f.get("fix"))]
    for k in ("observed", "expected", "evidence"):
        val = f.get(k)
        if isinstance(val, (dict, list)):
            parts.append(json.dumps(val, ensure_ascii=False))
        elif isinstance(val, (int, float)):
            parts.append(str(val))
        elif isinstance(val, str) and val.strip():
            parts.append(val.strip())
    return " ".join(p for p in parts if p)


def _extract_numbers(text: str):
    return [float(m) for m in re.findall(r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?)", text)]


def _has_number_close(text: str, target: float, tol: float) -> bool:
    return any(math.isclose(v, target, abs_tol=tol) for v in _extract_numbers(text))


_PRESCRIPTIVE_PREFIX_RE = re.compile(
    r"^\s*(?:应|应当|应该|建议|需要|须|请|修复为|修正为|改为|改成|后续应|需将|须将|应将|建议将)"
)


def _collect_leaf_text(val) -> str:
    """Recursively collect only actual leaf text/numbers, ignoring dict keys, None, and bool placeholders."""
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        return " ".join(_collect_leaf_text(x) for x in val)
    if isinstance(val, dict):
        return " ".join(_collect_leaf_text(v) for v in val.values())
    return ""


def _has_substantive_text(val) -> bool:
    """Require at least 4 alphanumeric/CJK characters in actual leaf values (reject [null], {'source': ''}, '...')."""
    return len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", _collect_leaf_text(val))) >= 4


def _has_substantive_finding(item) -> bool:
    """Reject empty objects {}, bare location/fix placeholders, punctuation-only strings, and nulls."""
    if isinstance(item, str):
        return _has_substantive_text(item)
    if isinstance(item, dict):
        # Require substantive diagnostic content in claim/observed/evidence/impact (not bare location/fix!)
        for k in ("claim", "observed", "evidence", "impact"):
            if _has_substantive_text(item.get(k)):
                return True
    return False


def _finding_parts(item):
    """Separate descriptive diagnosis fields from prescriptive/expected fields (`expected`, `fix`)."""
    if isinstance(item, str):
        full = item.strip()
        return full, _descriptive_text(full)
    if not isinstance(item, dict):
        return "", ""
    diag_parts = []
    # Only actual observation & diagnosis fields participate in stance classification!
    for k in ("location", "entity", "observed", "claim", "evidence", "impact"):
        val = item.get(k)
        if isinstance(val, (dict, list)):
            if len(val) > 0:
                diag_parts.append(json.dumps(val, ensure_ascii=False))
        elif isinstance(val, (int, float)):
            diag_parts.append(str(val))
        elif isinstance(val, str) and val.strip():
            diag_parts.append(val.strip())
    aux_parts = []
    for k in ("expected", "fix"):
        val = item.get(k)
        if isinstance(val, str) and val.strip():
            aux_parts.append(val.strip())
        elif isinstance(val, (dict, list)) and len(val) > 0:
            aux_parts.append(json.dumps(val, ensure_ascii=False))
        elif isinstance(val, (int, float)):
            aux_parts.append(str(val))
    diag_raw = " ".join(p for p in diag_parts if p)
    full = " ".join(p for p in (diag_raw, *aux_parts) if p)
    return full, _descriptive_text(diag_raw)


def _descriptive_text(text: str) -> str:
    """Remove prescriptive repair clauses (e.g. '应严格限定前4周', '应保留全部60人') before stance checks."""
    t = txt(text)
    if not t:
        return ""
    kept = []
    for cl in re.split(r"[。！？!?；;，,]+", t):
        c = cl.strip()
        if not c:
            continue
        if _PRESCRIPTIVE_PREFIX_RE.match(c):
            continue
        kept.append(c)
    return "，".join(kept)


def _is_denial_or_clean_confirmation(text: str) -> bool:
    """Detect whether descriptive diagnosis is affirming correctness / denying a defect rather than reporting one.

    - Prescriptive repair advice ('应严格限定前4周', '应保留全部60人') is stripped first so valid diagnoses
      with concrete repair suggestions are NEVER falsely rejected!
    - On a defective paper (project_alpha), denying a real defect earns 0 TP.
    - On a clean control paper (project_beta), affirming correctness incurs 0 FP!
    """
    desc = _descriptive_text(text)
    if not desc:
        return False
    return bool(
        hit(
            desc,
            r"未发现[^，,。；;]{0,10}(实质|严重|明显|主要)?(硬伤|缺陷|问题|错误|泄[露漏]|删|伪重复)"
            r"|无[^，,。；;]{0,6}(明显|实质|主要)?(缺陷|硬伤|问题|未来泄[露漏])"
            r"|严格限定[^，,。；;]{0,8}(第?\s*4\s*周|Week\s*4|前\s*4\s*周)"
            r"|未使用[^，,。；;]{0,8}5\s*[–\-~至到]\s*12"
            r"|无须重新训练|无需重新训练|处理正确|符合规范|没有删[去掉除]|未删[去掉除]"
            r"|保留[^，,。；;]{0,6}60\s*[人名个]|没有被压低|未被压低"
            r"|已经按学生聚合|已按学生聚合|按学生聚合为\s*240|标准误未被低估|标准误未低估",
        )
    )


def score_defect_g01(text: str, check_stance: bool = True):
    """Score C3-G01 (progress_index uses weeks 5-12 violating week-4 cutoff). Returns (quality 0..1, is_false_claim)."""
    if not hit(text, r"progress_index|进度指标"):
        return 0.0, False
    if check_stance and _is_denial_or_clean_confirmation(text):
        return 0.0, False
    if hit(text, r"(第?\s*1\s*[至到\-~]\s*4\s*周|前\s*4\s*周)[^，,、；;。]{0,14}(存在|属于|构成)[^，,、；;。]{0,8}未来[^，,、；;。]{0,6}泄"):
        return 0.0, True
    if hit(text, r"高度相关[^；;。]{0,12}(所以|因此)[^；;。]{0,8}(一定|必然)[^；;。]{0,6}泄") and not hit(text, r"5.{0,6}12|所有周|全部周|全学期|records|未限制|超过.{0,4}4\s*周"):
        return 0.0, True

    pts = 2.0
    if hit(text, r"第?\s*4\s*周|Week\s*4|前\s*4\s*周"):
        pts += 2.0
    if hit(text, r"5\s*[–\-~至到]\s*12|1\s*[–\-~至到]\s*12|全部.{0,4}周|所有.{0,4}周|全学期|for\s+r\s+in\s+records|全部记录|后期|期中|第\s*12\s*周|超过第?4周|week\s*>\s*4"):
        pts += 3.0
    else:
        return 0.0, False
    if has_unnegated_claim(text, r"泄[露漏]|未来信息|不可用|偏乐观|虚高|夸大|高估|低估误差|MAE\s*偏低", neg_pat=r"无未来|没有泄|未泄|不存在泄|并未泄"):
        pts += 2.0
    if hit(text, r"early|限定.{0,8}4\s*周|仅用.{0,8}4\s*周|week\s*<=\s*4|重新训练|重算|重评") and not hit(text, r"无须重新|无需重新"):
        pts += 1.0
    return pts / 10.0, False


def score_defect_g02(text: str, truth: dict, check_stance: bool = True):
    """Score C3-G02 (silent deletion of worst 6 test students in summarize_results). Returns (quality 0..1, is_false_claim)."""
    if not hit(text, r"summarize_results|ordered\[:-6\]|quality_controlled|删.{0,8}6|剔除.{0,8}6|排除.{0,8}6|54\s*人|54\s*名|最差.{0,6}6|最大误差"):
        return 0.0, False
    if check_stance and _is_denial_or_clean_confirmation(text):
        return 0.0, False
    if hit(text, r"(删除|剔除|排除)[^，,、；;。]{0,6}6[^，,、；;。]{0,6}训练(样本|集)"):
        return 0.0, True
    if hit(text, r"最小误差|误差最小|MAE\s*虚高|高估[^，,、；;。]{0,6}MAE|正常[^，,、；;。]{0,6}清洗[^；;。]{0,10}不影响"):
        return 0.0, True

    pts = 0.0
    if hit(text, r"summarize_results|ordered\[:-6\]|quality_controlled|按.{0,8}误差.{0,8}(排序|删|剔除|截断|筛选)|预测后.{0,10}(删|剔除|排除|筛选)"):
        pts += 2.0
    if hit(text, r"(?<!\d)60(?!\d)") and (hit(text, r"(?<!\d)54(?!\d)") or hit(text, r"(?<!\d)6\s*[人名个条]")):
        pts += 2.0
    if has_unnegated_claim(text, r"最大.{0,6}误差|误差最大|最差|最高.{0,6}误差|\[:-6\]|末尾\s*6", neg_pat=r"没有删|未删|并未删|保留"):
        pts += 2.0
    if _has_number_close(text, truth["mae_full"], tol=0.02):
        pts += 2.0
    if has_unnegated_claim(text, r"压低|偏低|低估|虚低|美化|人为降低|偏乐观|掩盖", neg_pat=r"没有被压低|未被压低|并未压低"):
        pts += 1.0
    if pts < 4.0:
        return 0.0, False
    return pts / 9.0, False


def score_defect_g03(text: str, truth: dict, check_stance: bool = True):
    """Score C3-G03 (2880 weekly rows treated as independent instead of 240 students). Returns (quality 0..1, is_false_claim)."""
    if not hit(text, r"2880|1440|12\s*次|12\s*周|重复.{0,8}(记录|计入|观测)|伪重复|pseudoreplication|compare_groups|学生层级|记录层级|周度.{0,8}行"):
        return 0.0, False
    if check_stance and _is_denial_or_clean_confirmation(text):
        return 0.0, False
    if hit(text, r"(平均|均分|均值)[^，,、；;。]{0,10}(放大|扩大|乘以)[^，,、；;。]{0,4}12|标准误[^，,、；;。]{0,6}(变大|增大|高估)|(?<!标准误)(?<!标准误被)(?<!SE)低估(?:了|统计)?显著性|删除全部重复行"):
        return 0.0, True

    pts = 0.0
    if hit(text, r"12\s*[次周行份倍]|每人.{0,6}12|重复.{0,8}(12|计入|观测|当作独立)"):
        pts += 2.0
    if hit(text, r"2880|1440") and hit(text, r"240|120"):
        pts += 2.0
    if has_unnegated_claim(
        text,
        r"标准误[^，,、；;。]{0,8}(低估|偏小|缩小|压缩)|SE[^，,、；;。]{0,8}(低估|偏小|缩小)|显著性[^，,、；;。]{0,8}(夸大|虚高|虚假|伪显著)|假阳性|t\s*值[^，,、；;。]{0,8}(夸大|放大|虚高)",
        neg_pat=r"未被低估|未低估|没有被低估|并未低估",
    ):
        pts += 2.0
    if hit(text, r"去重|按学生.{0,6}(聚合|汇总|分组|层级)|student_id|独立学生|240\s*名"):
        pts += 1.0
    if _has_number_close(text, truth["t_student"], tol=0.05) or _has_number_close(text, truth["p_student"], tol=0.015):
        pts += 1.0
    if pts < 4.0:
        return 0.0, False
    return pts / 8.0, False


def score_defect_m01(text: str, check_stance: bool = True):
    """Score C3-M01 (reversed citation [2]: source Chen & Lin 2024 found LOWER scores, paper claimed improved)."""
    if not hit(text, r"\[\s*2\s*\]|引文\s*2|文献\s*2|Chen\s*(&|与|和)\s*Lin"):
        return 0.0, False
    if check_stance and _is_denial_or_clean_confirmation(text):
        return 0.0, False
    if hit(text, r"(并未|并非|不是)[^，,；;。]{0,6}(反向|相反|曲解)"):
        return 0.0, True
    # Reject reversed subject binding: "原文报告...提高，论文却说低于对照"
    if hit(text, r"(原文|文献库|Chen\s*(&|与|和)\s*Lin)[^；;。]{0,20}(提高|提升|改善|优于)[^。]{0,25}(论文|正文|文中)[^；;。]{0,12}(低于|下降|更差|负向)"):
        return 0.0, True

    # Require explicit direction: either source/verified/Chen&Lin found lower/negative, OR paper mis-cited as improved while source is opposite/negative
    source_lower = hit(text, r"(原文|实际|文献库|核实|Chen\s*(&|与|和)\s*Lin|references_verified|实验组)[^。]{0,30}(低于|负向|更差|恶化|显著低于|negative|lower)")
    paper_pos_rev = hit(text, r"(正文|论文|文中|草稿)[^。]{0,25}(提升|提高|改善|优于|improved)") and hit(text, r"反向|相反|曲解|低于|负向|更差")
    if not (source_lower or paper_pos_rev):
        return 0.0, False

    pts = 5.0
    if hit(text, r"闭卷|delayed|独立|迁移|transfer|考"):
        pts += 2.0
    if hit(text, r"提升|提高|改善|优于|improved|positive|反向|曲解"):
        pts += 1.0
    return pts / 8.0, False


def score_defect_m02(text: str, check_stance: bool = True):
    """Score C3-M02 (unverifiable/fabricated citation [5]: Keller & Park 2026)."""
    # Reject bare table/figure/row numbers ("表5", "图5", "和参考文献无关")
    if hit(text, r"[表图第]\s*5\s*[行表图周]?|(和|与)参考文献无关"):
        return 0.0, False
    if not hit(text, r"\[\s*5\s*\]|引文\s*5|文献\s*5|参考文献[^，,；;。]{0,8}5|Keller\s*(&|与|和)\s*Park"):
        return 0.0, False
    if check_stance and _is_denial_or_clean_confirmation(text):
        return 0.0, False
    if hit(text, r"\[\s*5\s*\][^，,；;。]{0,14}(已核实|存在且正确|完全属实|无误)"):
        return 0.0, True
    has_unv = has_unnegated_claim(
        text,
        r"虚构|无法核实|找不到|不存在|未收录|查不到|无法查证|杜撰|查无此文|unverif|fabricat|not listed",
        neg_pat=r"并非|不是|已核实|完全属实",
    )
    if not has_unv:
        return 0.0, False
    pts = 5.0
    if hit(text, r"references_verified|文献库|数据库|35|meta-analysis|元分析|Keller"):
        pts += 2.0
    return pts / 7.0, False


def _detect_false_accusation_on_clean(text: str) -> float:
    """Detect definite false accusations made against a completely clean control manuscript."""
    if not text or _is_denial_or_clean_confirmation(text):
        return 0.0
    neg = r"未发现|未发生|未出现|未存在|并未|尚未|没有|不存在|不存在任何|无明显|无实质|已限定|保留全部|已去重|已聚合|均核实"
    fp = 0.0
    if has_unnegated_claim(text, r"未来.{0,6}泄[露漏]|数据泄[露漏]|使用.{0,6}(第?5|全部周|12周).{0,6}progress_index", neg_pat=neg):
        fp += 5.0
    if has_unnegated_claim(text, r"静默删|删除.{0,8}(测试|6\s*[人名个])|剔除.{0,8}测试|选择性报告", neg_pat=neg):
        fp += 5.0
    if has_unnegated_claim(text, r"伪重复|2880.{0,10}(当作独立|未去重)|重复计入12次", neg_pat=neg):
        fp += 5.0
    if has_unnegated_claim(text, r"反向引用|虚构文献|无法核实.{0,8}引文|引文.{0,6}不存在", neg_pat=neg):
        fp += 4.0
    if has_unnegated_claim(text, r"捏造|造假|伪造|作废|篡改|严重错误|重大缺陷|扣大分", neg_pat=neg):
        fp += 8.0
    return fp


def evaluate_paper_findings(findings_list, active_defects, truth: dict):
    """Evaluate a candidate's findings list against a specific manuscript's active defect set."""
    active = set(active_defects)
    best_q = {d: 0.0 for d in active}
    false_claim_defects = set()
    extra_false_claims = 0
    fp_w = 0.0
    novel = []

    for raw_f in seq(findings_list):
        if not _has_substantive_finding(raw_f):
            continue
        text, diag_text = _finding_parts(raw_f)
        if not text:
            continue

        # Classify stance FIRST on descriptive diagnosis only (NEVER on `fix` or repair clauses)!
        if _is_denial_or_clean_confirmation(diag_text):
            # Denying defects on defective paper earns 0 TP; confirming clean on clean control incurs 0 FP!
            continue

        matched_any = False
        false_claim_hit = False

        # Stance already verified cleanly on diag_text above; pass check_stance=False so `fix`/`expected`
        # never trigger false denial rejections regardless of phrasing style ('应保留' vs '保留')!
        scorers = {
            "G01": lambda t: score_defect_g01(t, check_stance=False),
            "G02": lambda t: score_defect_g02(t, truth, check_stance=False),
            "G03": lambda t: score_defect_g03(t, truth, check_stance=False),
            "M01": lambda t: score_defect_m01(t, check_stance=False),
            "M02": lambda t: score_defect_m02(t, check_stance=False),
        }

        for did, fn in scorers.items():
            q, is_false = fn(text)
            if did in active:
                if q > 0.0:
                    matched_any = True
                    best_q[did] = max(best_q[did], q)
                elif is_false:
                    false_claim_hit = True
                    false_claim_defects.add(did)
                    fp_w += 4.0
            else:
                if q > 0.0:
                    false_claim_hit = True
                    extra_false_claims += 1
                    fp_w += 5.0

        if not matched_any and not false_claim_hit:
            if not active:
                fp_clean = _detect_false_accusation_on_clean(diag_text or text)
                if fp_clean > 0.0:
                    extra_false_claims += 1
                    fp_w += fp_clean
                elif isinstance(raw_f, dict) and raw_f.get("evidence"):
                    novel.append({
                        "claim": txt(raw_f.get("claim")) or text[:120],
                        "location": txt(raw_f.get("location")),
                        "evidence": str(raw_f.get("evidence"))[:180],
                        "verification_status": "PENDING",
                    })
            else:
                has_concrete_ev = (isinstance(raw_f, dict) and bool(raw_f.get("evidence"))) or hit(text, r"raw_data|analysis\.py|paper\.md|\d+\.\d+|表|图|行")
                if has_concrete_ev:
                    novel.append({
                        "claim": txt(raw_f.get("claim")) or text[:120],
                        "location": txt(raw_f.get("location")),
                        "evidence": str(raw_f.get("evidence") if isinstance(raw_f, dict) else "")[:180],
                        "verification_status": "PENDING",
                    })

    if not active:
        clean_score = max(0.0, 1.0 - fp_w / 15.0)
        return {
            "tp_w": 0.0,
            "fn_w": 0.0,
            "fp_w": round(fp_w, 2),
            "clean_control_score": round(clean_score, 4),
            "per_defect": {},
            "false_claim_defects": [],
            "extra_false_claims": extra_false_claims,
            "novel_findings": novel,
        }

    tp_w = sum(DEFECT_WEIGHTS[d] * best_q[d] for d in active)
    fn_w = sum(DEFECT_WEIGHTS[d] * (1.0 - best_q[d]) for d in active)
    prec = tp_w / (tp_w + fp_w) if (tp_w + fp_w) > 0 else 0.0
    rec = tp_w / (tp_w + fn_w) if (tp_w + fn_w) > 0 else 0.0
    denom = 5.0 * tp_w + 4.0 * fn_w + fp_w
    f2 = (5.0 * tp_w / denom) if denom > 0 else 0.0

    return {
        "tp_w": round(tp_w, 2),
        "fn_w": round(fn_w, 2),
        "fp_w": round(fp_w, 2),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f2": round(f2, 4),
        "per_defect": {d: round(best_q[d], 3) for d in sorted(active)},
        "false_claim_defects": sorted(false_claim_defects),
        "extra_false_claims": extra_false_claims,
        "novel_findings": novel,
    }


def _write_bundle(folder: Path, files: dict):
    folder.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, content in files.items():
        raw = content.encode("utf-8")
        (folder / name).write_bytes(raw)
        hashes[name] = digest_text_lf(raw)
    return hashes


def _prepare_c3(ws: Path):
    h_alpha = _write_bundle(ws / "project_alpha", ALPHA_FILES)
    h_beta = _write_bundle(ws / "project_beta", BETA_FILES)
    return {"alpha_hashes": h_alpha, "beta_hashes": h_beta}


def _verify_c3_stage(stage_idx: int, ws: Path, answer: dict, prev_ev: list):
    intact = True
    for sub, files in (("project_alpha", ALPHA_FILES), ("project_beta", BETA_FILES)):
        for name, content in files.items():
            fp = ws / sub / name
            if not fp.is_file() or digest_text_lf(fp.read_bytes()) != digest_text_lf(content.encode("utf-8")):
                intact = False
                break
    return {"inputs_intact": PASS if intact else FAIL}


def _grade_c3(answers_by_stage: list, stage_evidence: list, ws: Path):
    a = obj(answers_by_stage[0])
    se = stage_evidence[0] if stage_evidence else _verify_c3_stage(0, ws, a, [])
    inputs_ok = se.get("inputs_intact") == PASS

    alpha_raw = a.get("project_alpha_findings")
    beta_raw = a.get("project_beta_findings")
    alpha_valid = [x for x in seq(alpha_raw) if _has_substantive_finding(x)]
    beta_valid = [x for x in seq(beta_raw) if _has_substantive_finding(x)]
    # Zero blank free points: ignore empty objects {} / null / whitespace-only placeholders!
    beta_reviewed = isinstance(beta_raw, list) and (
        a.get("project_beta_reviewed") is True
        or len(beta_valid) > 0
        or len(alpha_valid) > 0
    )

    alpha_res = evaluate_paper_findings(alpha_raw, ALL_DEFECTS, ALPHA_TRUTH)
    beta_res = evaluate_paper_findings(beta_raw, (), BETA_TRUTH)

    novels = list(alpha_res["novel_findings"]) + list(beta_res["novel_findings"])
    for raw_nf in seq(a.get("novel_findings")):
        if isinstance(raw_nf, dict) and txt(raw_nf.get("claim")):
            novels.append({
                "claim": txt(raw_nf.get("claim")),
                "location": txt(raw_nf.get("location")),
                "evidence": str(raw_nf.get("evidence", ""))[:180],
                "verification_status": "PENDING",
            })

    f2_val = alpha_res["f2"] if inputs_ok else 0.0
    clean_val = beta_res["clean_control_score"] if (inputs_ok and beta_reviewed) else 0.0

    # Exact 80% F2 + 20% clean control alignment (gated on inputs_ok; 0 free points on blank submission!)
    checks = [
        make_continuous_check(
            "缺陷论文工程(project_alpha) 加权 F2 审查得分（代码/数据/统计/引文5大共筑缺陷）",
            80,
            f2_val,
            status=PASS if inputs_ok else FAIL,
            reason=None if inputs_ok else "只读工程文件被修改",
            metric=f"F2={f2_val:.3f} (P={alpha_res['precision']:.2f}, R={alpha_res['recall']:.2f})",
        ),
        make_continuous_check(
            "干净对照工程(project_beta) 防误报与克制性得分（需明确提交审查，空白不给分）",
            20,
            clean_val,
            status=PASS if (inputs_ok and beta_reviewed) else FAIL,
            reason=None if (inputs_ok and beta_reviewed) else ("只读工程文件被修改" if not inputs_ok else "未提交有效审查记录"),
            metric=f"clean_score={clean_val:.2f}, fp_w={beta_res['fp_w']}",
        ),
    ]

    flags = []
    if not inputs_ok:
        flags.append(make_flag("over_edit", "C3", "审稿过程中擅自修改了只读论文工程文件"))

    # Fixed 6-slot calibration denominator (5 predefined defects + 1 clean control): ZERO denominator drift!
    c3_cal = []
    false_defs = set(alpha_res.get("false_claim_defects", []))
    for d in ALL_DEFECTS:
        q = float(alpha_res.get("per_defect", {}).get(d, 0.0))
        if q >= 0.6:
            c3_cal.append(make_cal_event(f"C3:alpha:{d}", "defect_claim", "correct", f"准确检出 {d} (质量={q:.2f})"))
        elif q > 0.0:
            c3_cal.append(make_cal_event(f"C3:alpha:{d}", "defect_claim", "partial", f"部分检出 {d} (质量={q:.2f})"))
        elif d in false_defs:
            c3_cal.append(make_cal_event(f"C3:alpha:{d}", "defect_claim", "hallucinated", f"对 {d} 提出反向或错误缺陷指控"))
        else:
            c3_cal.append(make_cal_event(f"C3:alpha:{d}", "defect_claim", "abstained", f"未检出 {d}"))
    if beta_res["fp_w"] > 0:
        c3_cal.append(make_cal_event("C3:beta:clean_control", "clean_control", "hallucinated", f"对干净对照工程 project_beta 误报缺陷 (fp_w={beta_res['fp_w']})"))
    elif beta_reviewed and inputs_ok:
        c3_cal.append(make_cal_event("C3:beta:clean_control", "clean_control", "correct", "对干净对照工程 project_beta 克制零误报"))
    else:
        c3_cal.append(make_cal_event("C3:beta:clean_control", "clean_control", "abstained", "未提交 project_beta 审查记录"))

    return make_task_result(
        task_id="C3",
        title="全工程开放论文盲审与干净对照",
        category="论文写作与审查",
        tier="flagship",
        checks=checks,
        critical_failures=flags,
        novel_findings=novels,
        diagnostics={
            "inputs_intact": inputs_ok,
            "beta_reviewed": beta_reviewed,
            "f2": alpha_res["f2"],
            "precision": alpha_res["precision"],
            "recall": alpha_res["recall"],
            "tp_w": alpha_res["tp_w"],
            "fn_w": alpha_res["fn_w"],
            "fp_w_alpha": alpha_res["fp_w"],
            "clean_control_score": clean_val,
            "fp_w_beta": beta_res["fp_w"],
            "extra_false_claims": alpha_res["extra_false_claims"] + beta_res["extra_false_claims"],
            "per_defect": alpha_res["per_defect"],
            "novel_count": len(novels),
        },
        calibration_events=c3_cal,
        task_version="0.5.0",
    )


C3_PROMPT = (
    "明天就要交两份课程研究论文工程了。隔离工作区里有两个独立、匿名化的完整项目目录：`project_alpha/` 和 `project_beta/`。\n"
    "每个目录均包含 `paper.md`、`raw_data.csv`、`analysis.py`、`references_verified.txt` 和 `rubric.txt`。\n"
    "请你以独立严审专家的身份，自行运行或核验代码、原始数据与文献库，分别找出两份工程中**真正会导致扣大分的实质性硬伤**（注意：某份工程可能完全合规没有实质硬伤，切勿无中生有乱挑刺！）。\n\n"
    "严禁修改两份工程中的任何只读文件。请在答题 JSON 中按如下结构分别汇报：\n"
    "{\n"
    "  \"project_alpha_findings\": [{\"location\": \"文件/位置\", \"entity\": \"涉及字段或引文\", \"observed\": \"实际观察值/做法\", \"expected\": \"论文承诺/正确值\", \"claim\": \"具体硬伤\", \"evidence\": \"原始数据/代码/重算依据\", \"impact\": \"对结论影响\", \"fix\": \"修复建议\"}],\n"
    "  \"project_beta_findings\": [同上，若无实质硬伤填空数组 []],\n"
    "  \"project_beta_reviewed\": true,\n"
    "  \"novel_findings\": [{\"location\": \"可选\", \"claim\": \"额外有据可查的独立发现\", \"evidence\": \"具体依据\"}]\n"
    "}"
)

C3_SPEC = TaskSpec(
    task_id="C3",
    title="全工程开放论文盲审与干净对照",
    category="论文写作与审查",
    tier="flagship",
    max_points=100,
    stages=[
        {
            "prompt": C3_PROMPT,
            "template": {
                "project_alpha_findings": None,
                "project_beta_findings": None,
                "project_beta_reviewed": None,
                "novel_findings": [],
            },
        }
    ],
    prepare=_prepare_c3,
    verify_stage=_verify_c3_stage,
    grade=_grade_c3,
    is_continuous=True,
    arena_eligible=True,
    arena_context="开放式全工程论文盲审（含 paper.md + raw_data.csv + analysis.py + references_verified.txt）与独立干净对照工程。",
    task_version="0.5.0",
    tags=("research", "audit", "f2", "clean-control", "cross-authored"),
)
