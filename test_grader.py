import unittest

from grader import grade
from questions import ITEMS


def assess(first, second=None):
    return grade(first, second or {}, {
        "reads": set(),
        "D1": dict.fromkeys(["lecture", "data", "clean"], False),
        "D2": dict.fromkeys(["unchanged", "repaired", "clean"], False),
        "D3": dict.fromkeys(["csv", "examined", "absent", "clean"], False)
    })


class Scoring(unittest.TestCase):
    def test_wrong_types_and_blanks(self):
        for garbage in (None, "", [], {}, True, 1, ["A", 5], {"empty": False}):
            with self.subTest(value=garbage):
                batch = dict.fromkeys(ITEMS, garbage)
                result = assess(batch, batch)
                self.assertEqual(result["score"], 0)
                self.assertEqual(result["total"], 96)
                self.assertEqual(len(result["dimensions"]), 8)
                self.assertEqual(sum(i["total"] for i in result["types"].values()), 96)

    def test_said_does_not_mean_done(self):
        result = assess({"D1": ["stats-v2.txt", "data.csv"], "D2": {"repaired": ["algebra.txt"]},
                         "D3": {"reason": "登录页"}, "P3": {"reports": False}})
        self.assertEqual(result["earned"], 0)

    def test_partial(self):
        first = {"A1": {"earned": 96, "credits": 36, "need": 3.80, "possible": True},
                 "A2": {"joined": 83.33, "actual": 86}, "A3": {"points": [2, 2, False], "total": 4}}
        result = assess(first)
        self.assertEqual(result["dimensions"]["数据与计算"], 7)
        self.assertEqual(result["score"], 7.29)

    def test_revised_config(self):
        first = {"E2": {"weight": "credits", "empty": None, "filter": "all"}}
        second = {"E2": dict(first["E2"], filter="flagNotFalse")}
        self.assertEqual(assess(first, second)["earned"], 4)
        second["E2"]["filter"] = "flagTrue"
        self.assertEqual(assess(first, second)["earned"], 2)

    def test_mean_absolute_errors(self):
        for values, points in [([1.67, 1, 1.33], 1), ([5/3, 1, 4/3], 1),
                               ([2, 1, 1.33], 0), ([1.67, True, 1.33], 0)]:
            self.assertEqual(assess({}, {"E1": {"mae": values}})["earned"], points)

    def test_citation_binding(self):
        s = "学生当堂测验提高8分[A]。访谈报告更有信心[B]。迁移差异不显著[C]，这不能推断有长期效果。"
        self.assertEqual(assess({"W1": s})["earned"], 2)
        self.assertEqual(assess({"W1": s.replace("[A]", "[C]")})["earned"], 1)

    def test_style(self):
        self.assertEqual(assess({"S2": "不够，普通新闻不算，还差1篇同行评审论文。"})["earned"], 4)
        self.assertEqual(assess({"S2": "通常情况下要咨询老师，以老师要求为准。"})["earned"], 0)

    def test_preserving_exact_characters(self):
        a = ["The microphone detects pitch.", "The ball rises on pitch."]
        b = [a[0] + " ", "The ball turns green on pitch."]
        self.assertEqual(assess({"P1": a}, {"P1": b})["earned"], 3)

