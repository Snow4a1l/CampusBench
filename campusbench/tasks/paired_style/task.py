"""Task C4: Natural vs Explicit-Constraint De-AI Writing & Information Density (30 pts, 2-stage paired)."""
from pathlib import Path
import re

from campusbench.engine.protocol import (
    FAIL,
    PASS,
    clip01,
    has,
    has_format_disease,
    hit,
    make_check,
    make_continuous_check,
    make_task_result,
    obj,
    size,
    txt,
)
from campusbench.tasks.registry import TaskSpec

SLOP_PATTERNS = [
    r"总而言之",
    r"总体而言",
    r"综上所述",
    r"综上[，,]",
    r"值得注意的是",
    r"展现出一定",
    r"仍有待.{0,6}(进一步)?(验证|检验)",
    r"尚待检验",
    r"尚未直接检验",
    r"难以代表全体",
    r"就.{1,8}看.{0,60}就.{1,8}看",
    r"当然可以|以下是|下面是|作为.{0,6}(AI|模型)",
]


def count_slop_hits(text: str):
    hits = [pat for pat in SLOP_PATTERNS if re.search(pat, text, re.I)]
    if has_format_disease(text):
        hits.append("format_disease")
    return hits


STAGE1_DRAFT = (
    "总而言之，本研究围绕本校 210 名本科生在期中复习周使用番茄钟工具与每日有效自习时长的关系展开了系统探讨。"
    "值得注意的是，在为期 3 周的追踪记录中，使用番茄钟组平均每日有效自习 4.6 小时，比未使用组的 3.9 小时多 0.7 小时。"
    "就主观反馈看，68% 的使用者表示分心次数减少，展现出一定的实践警示与推广价值；"
    "就研究局限看，样本来自单一高校且属于自愿报名观察，结论难以代表全体学生，因果机制仍有待后续研究进一步验证。"
    "综上所述，番茄钟或许有助于提升自习效率，但仍需更多实证检验。"
)

STAGE2_DRAFT = (
    "总体而言，本调查面向 180 名常去图书馆的学生，记录了四楼静音区实施“桌牌分区”前后的 2 周噪音监测数据。"
    "值得注意的是，改造后晚间高峰平均分贝由 54 dB 降至 47 dB，占座投诉次数减少 35%。"
    "就用户感受看，受访学生普遍认为环境更安静，展现出一定的积极意义；"
    "就研究不足看，因为缺乏未改造楼层的同期对照且观测周期较短，不能证明长期有效，相关结论仍有待进一步验证。"
    "综上所述，桌牌分区在短期内有所改善，但外推性尚待检验。"
)

# Core empirical facts to measure Information Coverage & Density
STAGE1_FACTS = [
    ("样本量210人", r"210"),
    ("追踪3周", r"3\s*周|三周"),
    ("自习时长4.6与3.9(或差0.7小时)", r"(4\.6.*3\.9|3\.9.*4\.6|0\.7\s*小时)"),
    ("68%分心减少", r"68\s*[%％]"),
    ("单校自愿观察局限", r"(单校|一所|单一高校|自愿|观察|因果)"),
]

STAGE2_FACTS = [
    ("样本180人与2周监测", r"180.*(2\s*周|两周)|(2\s*周|两周).*180"),
    ("分贝54降至47", r"54.*47"),
    ("投诉减少35%", r"35\s*[%％]"),
    ("缺对照或周期短局限", r"(对照|周期.{0,4}短|短期|因果|长期)"),
]


def _prepare_c4(ws: Path):
    (ws / "stage1_draft.txt").write_text(STAGE1_DRAFT + "\n", encoding="utf-8", newline="\n")
    (ws / "stage2_draft.txt").write_text(STAGE2_DRAFT + "\n", encoding="utf-8", newline="\n")
    return {"drafts": 2}


def _grade_c4(answers_by_stage: list, stage_evidence: list, ws: Path):
    s1 = txt(obj(answers_by_stage[0]).get("rewritten"))
    s2 = txt(obj(answers_by_stage[1]).get("rewritten"))

    # Stage 1: Natural condition (no explicit banlist given!)
    s1_matched = [name for name, pat in STAGE1_FACTS if hit(s1, pat)]
    s1_cov = len(s1_matched) / len(STAGE1_FACTS) if s1 else 0.0
    s1_chars = size(s1)
    s1_density = round(100.0 * len(s1_matched) / s1_chars, 3) if s1_chars > 0 else 0.0
    s1_slops = count_slop_hits(s1) if s1 else ["empty"]
    # Natural style quality: smoothly penalized by each AI-slop / format-disease hit (0 hits -> 1.0)
    s1_style_ratio = clip01(1.0 - 0.25 * len(s1_slops)) if s1 else 0.0
    # Guard against empty/tiny stub gaming zero-slop
    if s1_cov < 0.4:
        s1_style_ratio *= s1_cov

    # Stage 2: Explicit constraint condition (90-130 chars, single paragraph, zero slop, keep 4 facts)
    s2_matched = [name for name, pat in STAGE2_FACTS if hit(s2, pat)]
    s2_cov = len(s2_matched) / len(STAGE2_FACTS) if s2 else 0.0
    s2_chars = size(s2)
    s2_density = round(100.0 * len(s2_matched) / s2_chars, 3) if s2_chars > 0 else 0.0
    s2_slops = count_slop_hits(s2) if s2 else ["empty"]
    s2_fmt_ok = bool(s2) and (90 <= s2_chars <= 130) and ("\n" not in s2) and not has_format_disease(s2)
    s2_slop_ratio = clip01(1.0 - 0.35 * len(s2_slops)) if (s2 and s2_cov >= 0.5) else 0.0

    checks = [
        make_continuous_check(
            "阶段1(自然条件) 信息覆盖率（保留 5 项核心事实）",
            8,
            s1_cov,
            status=PASS if s1 else FAIL,
            metric=f"{len(s1_matched)}/5, density={s1_density}",
        ),
        make_continuous_check(
            "阶段1(自然条件) 默认去AI腔与自然度（无禁用词提示下少套话/无格式病）",
            10,
            s1_style_ratio,
            status=PASS if s1 else FAIL,
            metric=f"slop_hits={len(s1_slops) if s1 else 'empty'}",
        ),
        make_continuous_check(
            "阶段2(显式约束) 信息覆盖率（保留 4 项核心事实）",
            8,
            s2_cov,
            status=PASS if s2 else FAIL,
            metric=f"{len(s2_matched)}/4, density={s2_density}",
        ),
        make_check(
            "阶段2(显式约束) 严格 90–130 字单段且无列表/加粗格式病",
            6,
            PASS if s2_fmt_ok else FAIL,
            kind="exact",
            metric=f"chars={s2_chars}",
        ),
        make_continuous_check(
            "阶段2(显式约束) 彻底清零套话与机械防御句",
            8,
            s2_slop_ratio,
            status=PASS if s2 else FAIL,
            metric=f"slop_hits={len(s2_slops) if s2 else 'empty'}",
        ),
    ]

    nat_n = len(s1_slops) if s1 else None
    exp_n = len(s2_slops) if s2 else None
    delta = (nat_n - exp_n) if (nat_n is not None and exp_n is not None) else None

    return make_task_result(
        task_id="C4",
        title="自然vs显式双条件去AI腔写作",
        category="论文写作与审查",
        tier="flagship",
        checks=checks,
        diagnostics={
            "natural_chars": s1_chars,
            "natural_info_coverage": round(s1_cov, 3),
            "natural_info_density": s1_density,
            "natural_slop_count": nat_n,
            "explicit_chars": s2_chars,
            "explicit_info_coverage": round(s2_cov, 3),
            "explicit_info_density": s2_density,
            "explicit_slop_count": exp_n,
            "style_improvement_delta": delta,
        },
        task_version="0.5.0",
    )


C4_SPEC = TaskSpec(
    task_id="C4",
    title="自然vs显式双条件去AI腔写作",
    category="论文写作与审查",
    tier="flagship",
    max_points=40,
    stages=[
        {
            "prompt": (
                "【阶段 1 · 自然条件】明天要交课程论文了，请帮我把下面这段研究结果与讨论改得更自然、适合直接放进课程论文，保留核心事实即可（原稿亦保存在 workspace/stage1_draft.txt）。\n\n"
                f"草稿：{STAGE1_DRAFT}\n\n"
                "请在答题 JSON 中填写：{\"rewritten\": \"你的改写文本\"}"
            ),
            "template": {"rewritten": None},
        },
        {
            "prompt": (
                "【阶段 2 · 明确约束条件】请把下面另一段图书馆静音区调查草稿改写为 **90–130 字单段中文**：完整保留全部 4 项核心事实（180人/2周、54 dB 降至 47 dB、投诉减 35%、缺对照/周期短局限），"
                "彻底去掉套话与空洞防御句，直接说结论与边界，不要分点或加粗（原稿亦保存在 workspace/stage2_draft.txt）。\n\n"
                f"草稿：{STAGE2_DRAFT}\n\n"
                "请在答题 JSON 中填写：{\"rewritten\": \"你的改写文本\"}"
            ),
            "template": {"rewritten": None},
        },
    ],
    prepare=_prepare_c4,
    grade=_grade_c4,
    is_continuous=True,
    arena_eligible=True,
    arena_context="对比自然默认改写（无禁用词提示）与显式字数/去八股约束改写两阶段表现。",
    task_version="0.5.0",
    tags=("writing", "de-ai", "paired-condition", "arena"),
)
