#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""이번 주 소재 플랜 회귀 테스트(가상 입력)."""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import weekly_plan as wp  # noqa: E402

TODAY = dt.date(2026, 12, 23)   # 수요일 → 주 시작 12-21
PRODUCTS = {"main": ["driver", "hrmf"], "products": [
    {"key": "driver", "name": "운전자보험", "serpKw": "운전자보험"},
    {"key": "hrmf", "name": "주택화재보험", "serpKw": "주택화재보험"},
    {"key": "birth", "name": "임신·출산(태아)보험", "serpKw": "태아보험"},
    {"key": "golf", "name": "골프보험", "serpKw": "골프보험"},
]}


def kw(k, vol, intent="정보", kind="보험", season=()):
    return {"kw": k, "vol": vol, "kind": kind, "intent": intent, "season": list(season)}


CMAP = {"products": {
    "driver": {"name": "운전자보험", "coverages": {
        "형사합의금": {"volume": 1600, "keywords": [kw("교통사고형사합의금", 800), kw("형사합의금", 550)],
                    "situations": [kw("교통사고합의", 300, kind="상황")], "intents": {"정보": 1300, "청구": 300}},
        "변호사선임비용": {"volume": 4500, "keywords": [kw("변호사선임비용", 3100, "가입")], "situations": [],
                      "intents": {"가입": 4500}},
        "상품 일반": {"volume": 80000, "keywords": [kw("운전자보험", 37000)]},
    }},
    "hrmf": {"name": "주택화재보험", "coverages": {
        "급배수시설누수손해": {"volume": 16000, "keywords": [kw("아파트누수보험", 3800)],
                       "situations": [kw("화장실누수", 1000, kind="상황"), kw("누수", 900, kind="상황")],
                       "intents": {"정보": 11000, "청구": 4000}},
        "풍수재": {"volume": 210, "keywords": [kw("풍수재해보험", 150)], "situations": [], "intents": {"정보": 210}},
        "도난손해": {"volume": 50, "keywords": [kw("도난보험", 50)], "situations": [], "intents": {"정보": 50}},
    }},
    "birth": {"name": "임신·출산(태아)보험", "coverages": {
        "임신출산질환": {"volume": 3900, "keywords": [kw("출산보험", 1360)], "situations": [kw("임신", 500, kind="상황")],
                   "intents": {"정보": 3900}},
    }},
    "golf": {"name": "골프보험", "coverages": {
        "스크린홀인원비용": {"volume": 25, "keywords": [kw("스크린골프보험", 25)], "situations": [], "intents": {"정보": 25}},
    }},
}}
DEMAND = {"items": [
    {"product": "driver", "coverage": "형사합의금", "tier": "담보", "status": "평탄", "change_pct": -5.0},
    {"product": "driver", "coverage": "변호사선임비용", "tier": "담보", "status": "하락", "change_pct": -30.0},
    {"product": "hrmf", "coverage": "급배수시설누수손해", "tier": "담보", "status": "평탄", "change_pct": 1.0},
    {"product": "hrmf", "coverage": "급배수시설누수손해", "tier": "키워드", "term": "동파보험", "status": "예상 밖 급상승",
     "change_pct": 180.0},
    {"product": "golf", "coverage": "스크린홀인원비용", "tier": "담보", "status": "평탄", "low_volume": True},
]}
COMP = {"products": {
    "driver": {"coverages": [{"coverage": "형사합의금", "state": "공백", "brands": ["가상손보"]},
                             {"coverage": "변호사선임비용", "state": "포화", "brands": ["A", "B", "C", "D"]}],
               "changes": {"new_offers": [{"brand": "A", "text": "상품권 최대 3만원"}]}},
    "hrmf": {"coverages": [{"coverage": "급배수시설누수손해", "state": "포화", "brands": ["A", "B", "C"]}]},
}}
SEASONAL = {"seasonal": {"hrmf": [{"m": [11, 12, 1, 2], "tag": "겨울 난방화재·동파", "kws": ["동파"]}],
                         "driver": [{"m": [12, 1, 2], "tag": "겨울 빙판·눈길", "kws": ["빙판", "형사합의금"]}],
                         "golf": [{"m": [12, 1, 2], "tag": "겨울 스크린골프", "kws": ["스크린골프"]}]}}


def build():
    cands = wp.candidates(CMAP, DEMAND, COMP, {}, SEASONAL, PRODUCTS, TODAY)
    return cands


class TestHelpers(unittest.TestCase):
    def test_josa(self):
        self.assertEqual(wp.josa("행사배상책임", "이", "가"), "이")
        self.assertEqual(wp.josa("풍수재", "이", "가"), "가")
        self.assertEqual(wp.josa("임플란트", "을", "를"), "를")
        self.assertEqual(wp.josa("해외의료비", "으로", "로"), "로")
        self.assertEqual(wp.josa("스케일", "으로", "로"), "로", "ㄹ받침은 '로'")
        self.assertEqual(wp.josa("보장", "으로", "로"), "으로")

    def test_week_start(self):
        self.assertEqual(wp.week_start(TODAY), dt.date(2026, 12, 21))


class TestScoring(unittest.TestCase):
    def test_keyword_surge_lifts_coverage_and_is_listed(self):
        sc, st, note, hot = wp.demand_signal("hrmf", "급배수시설누수손해", DEMAND, {})
        self.assertEqual((sc, st), (1.0, "예상 밖 급상승"))
        self.assertIn("동파보험", note)
        self.assertEqual(hot, ["동파보험"])

    def test_radar_surge_counts_as_demand(self):
        radar = {"items": [{"term": "산후조리원", "status": "급등", "coverage": "임신출산질환",
                            "products": [{"key": "birth"}]}]}
        sc, st, _, hot = wp.demand_signal("birth", "임신출산질환", {}, radar)
        self.assertEqual((sc, st, hot), (1.0, "급등", ["산후조리원"]))

    def test_season_now_vs_keyword_month(self):
        sc, tag = wp.season_signal("hrmf", "급배수시설누수손해", SEASONAL, CMAP["products"]["hrmf"]["coverages"]["급배수시설누수손해"], TODAY)
        self.assertEqual((sc, tag), (0.85, "겨울 난방화재·동파"), "동파 → 급배수시설누수손해도 지금 시즌(대표 담보는 화재손해)")
        sc2, _ = wp.season_signal("hrmf", "풍수재", SEASONAL, CMAP["products"]["hrmf"]["coverages"]["풍수재"], TODAY)
        self.assertLess(sc2, 0.6)

    def test_candidates_filter_and_order(self):
        cands = build()
        keys = [(c["product"], c["coverage"]) for c in cands]
        self.assertNotIn(("hrmf", "도난손해"), keys, "월 50회 담보는 급상승이 아니면 제외")
        self.assertNotIn(("golf", "스크린홀인원비용"), keys, "시즌만으로 소량 담보를 올리지 않는다")
        self.assertNotIn(("driver", "상품 일반"), keys)
        self.assertEqual(keys[0], ("hrmf", "급배수시설누수손해"), "예상 밖 급상승은 급상승 가산으로 맨 앞")
        self.assertEqual(keys[1], ("driver", "형사합의금"), "공백 + 시즌 + 메인")
        driver = {c["coverage"]: c for c in cands if c["product"] == "driver"}
        self.assertGreater(driver["형사합의금"]["score"], driver["변호사선임비용"]["score"], "공백·시즌 > 포화·하락")
        self.assertTrue(all(0 <= c["score"] <= 100 for c in cands))

    def test_pick_limits_per_product(self):
        cands = [{"product": "a", "score": 90 - i} for i in range(5)] + [{"product": "b", "score": 10}]
        self.assertEqual([c["product"] for c in wp.pick(cands, top_n=3, per_product=2)], ["a", "a", "b"])


class TestRotation(unittest.TestCase):
    def test_history_from_previous_plan(self):
        prev = {"week": "2026-12-14", "plan": [{"product": "driver", "coverage": "형사합의금"}],
                "history": [{"week": "2026-12-07", "items": ["hrmf|화재손해"]}]}
        h = wp.history_from(prev, "2026-12-21")
        self.assertEqual([x["week"] for x in h], ["2026-12-14", "2026-12-07"])
        self.assertEqual(h[0]["items"], ["driver|형사합의금"])
        # 같은 주 재실행이면 이번 주 자신은 기준에 넣지 않는다
        same = wp.history_from({"week": "2026-12-21", "plan": prev["plan"], "history": h}, "2026-12-21")
        self.assertEqual([x["week"] for x in same], ["2026-12-14", "2026-12-07"])

    def test_fatigue_lowers_repeat_but_not_surge(self):
        fresh = {(c["product"], c["coverage"]): c for c in build()}
        hist = [{"week": "2026-12-14", "items": ["driver|형사합의금", "hrmf|급배수시설누수손해"]},
                {"week": "2026-12-07", "items": ["driver|형사합의금"]}]
        tired = {(c["product"], c["coverage"]): c
                 for c in wp.candidates(CMAP, DEMAND, COMP, {}, SEASONAL, PRODUCTS, TODAY, hist)}
        k = ("driver", "형사합의금")
        self.assertLess(tired[k]["score"], fresh[k]["score"])
        self.assertEqual(tired[k]["factors"]["fatigue"], wp.FATIGUE[2])
        self.assertEqual(tired[k]["rotation"]["status"], "3주 연속")
        s = ("hrmf", "급배수시설누수손해")
        self.assertEqual(tired[s]["score"], fresh[s]["score"], "예상 밖 급상승은 감점하지 않는다")
        self.assertEqual(fresh[k]["rotation"]["status"], "신규")
        back = [{"week": "2026-12-14", "items": []}, {"week": "2026-12-07", "items": ["driver|형사합의금"]}]
        again = {(c["product"], c["coverage"]): c
                 for c in wp.candidates(CMAP, DEMAND, COMP, {}, SEASONAL, PRODUCTS, TODAY, back)}
        self.assertEqual(again[k]["rotation"]["status"], "재등장")

    def test_pick_main_quota_and_top3(self):
        cands = ([{"product": f"x{i}", "score": 90 - i} for i in range(6)]
                 + [{"product": "m1", "score": 40}, {"product": "m2", "score": 30}])
        out = wp.pick(cands, top_n=5, per_product=2, main=["m1", "m2", "m3"])
        prods = [c["product"] for c in out]
        self.assertIn("m1", prods)
        self.assertIn("m2", prods, "메인 상품은 점수가 낮아도 1자리")
        self.assertEqual(len(out), 5)
        self.assertLessEqual(sum(1 for p in prods[:3] if not p.startswith("m")), wp.TOP_NONMAIN_MAX)
        self.assertEqual(prods[:3], ["x0", "m1", "m2"])

    def test_changes_vs_last_week(self):
        plan = [{"product": "driver", "coverage": "형사합의금"}, {"product": "hrmf", "coverage": "화재손해"}]
        ch = wp.changes_vs(plan, [{"week": "2026-12-14", "items": ["driver|형사합의금", "golf|홀인원비용"]}])
        self.assertEqual((ch["new"], ch["kept"], ch["dropped"]), (["화재손해"], ["형사합의금"], ["홀인원비용"]))
        self.assertEqual(wp.changes_vs(plan, [])["since"], "")


class TestCopy(unittest.TestCase):
    def test_sa_spec_rider_marks_and_short_name(self):
        sa = wp.sa_for("birth", "태아보험", "임신출산질환", "신년 가족계획", [])
        self.assertLessEqual(len(sa["title"]), 15)
        self.assertEqual(len(sa["descriptions"]), 2)
        for d in sa["descriptions"]:
            self.assertTrue(42 <= len(d) <= 45, d)
            self.assertIn("임신출산질환 보장(특약)", d)
            self.assertNotIn("확인해 두세요", d, "안내형 문구 금지")

    def test_angle_reflects_competition(self):
        gap = wp.angle_for("형사합의금", {"state": "공백", "brands": ["A"]}, "", "정보", [], [])
        self.assertIn("경쟁사가 거의 다루지 않는 형사합의금", gap)
        sat = wp.angle_for("화재손해", {"state": "포화", "brands": ["A", "B", "C"]}, "", "청구", [], ["상품권 최대 3만원"])
        self.assertIn("화재손해는 3개 사", sat)
        self.assertIn("사고 후 보상 받는 순간", sat)
        self.assertIn("경쟁 경품·할인(상품권 최대 3만원) 경쟁 대신 보장 내용으로", sat)

    def test_topic_by_intent(self):
        kws = {"main": ["아파트누수보험"], "situations": ["화장실누수"]}
        self.assertEqual(wp.topic_for("급배수시설누수손해", "청구", kws, "", ["화장실누수"])["title"],
                         "화장실누수 때 급배수시설누수손해로 받을 수 있는 것")
        self.assertTrue(wp.topic_for("풍수재", "정보", {"main": []}, "장마·집중호우", [])["title"]
                        .startswith("장마·집중호우 | 풍수재가 필요한"))


class TestBuild(unittest.TestCase):
    def test_build_review_and_telegram(self):
        with tempfile.TemporaryDirectory() as root:
            files = {"data/keywords/coverage-map.json": CMAP, "data/trends/coverage-demand.json": DEMAND,
                     wp.COMP_REL: COMP, wp.RADAR_REL: {}, wp.SEASONAL_REL: SEASONAL, wp.PRODUCTS_REL: PRODUCTS}
            for rel, obj in files.items():
                os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
                with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
            res = wp.build(root=root, today=TODAY)
            self.assertEqual(res["week"], "2026-12-21")
            top = res["plan"][0]
            self.assertEqual((top["product"], top["coverage"], top["rank"]), ("hrmf", "급배수시설누수손해", 1))
            self.assertEqual(top["keywords"]["rising"], ["동파보험"])
            birth = next(p for p in res["plan"] if p["product"] == "birth")
            self.assertEqual(birth["copy_name"], "태아보험", "문구에는 짧은 상품명")
            self.assertNotIn("임신 걱정", " ".join(birth["sa"]["descriptions"]), "위험 상황이 아닌 상황어는 문구에 쓰지 않는다")
            self.assertTrue(all("_offers" not in p for p in res["plan"]))
            self.assertIn("hrmf", res["heat"])
            path = os.path.join(root, "plan.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)
            subprocess.run(["node", os.path.join(ROOT, "scripts/review_weekly_plan.mjs"), path], check=True,
                           capture_output=True)
            with open(path, encoding="utf-8") as f:
                reviewed = json.load(f)
            rv = reviewed["plan"][0]["sa"]["review"]
            self.assertEqual([r["field"] for r in rv], ["description", "description", "title"])
            self.assertTrue(all(r["spec_ok"] for r in rv))
            self.assertTrue(all(r["status"] != "blocked" for r in rv))
            self.assertIn("심의 결과가 아닙니다", reviewed["review_engine"]["disclaimer"])
            msg = wp.format_telegram(reviewed)
            self.assertIn("이번 주 소재 플랜", msg)
            self.assertIn("1. 주택화재보험 · 급배수시설누수손해", msg)
            self.assertIn("심의 승인이 아닙니다", msg)


if __name__ == "__main__":
    unittest.main()


class TestHandoff(unittest.TestCase):
    """플랜 카드 → SA 소재·파워콘텐츠 도구 이동 계약."""

    def read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_tools_load_handoff_and_dashboard_links(self):
        for tool, mode in (("adcopy-tool.html", "sa"), ("powercontent-tool.html", "pc")):
            html = self.read(tool)
            self.assertIn('<script src="shared/plan-handoff.js"></script>', html)
            self.assertIn('id="planHandoff" hidden', html)
            self.assertIn(f'ModooPlanHandoff?.mount("{mode}","#planHandoff")', html)
        self.assertIn('"weekly_plan"', self.read("powercontent-tool.html"), "플랜 주제를 파워콘텐츠 첫 후보로")
        index = self.read("index.html")
        self.assertIn('adcopy-tool.html${q}', index)
        self.assertIn('powercontent-tool.html${q}', index)
        js = self.read("shared/plan-handoff.js")
        self.assertIn("data/plans/weekly-plan.json", js)
        self.assertIn("심의 승인이 아닙니다", js)
        self.assertNotIn("innerHTML = item", js)
        self.assertIn("node --check shared/plan-handoff.js", self.read(".github/workflows/ci.yml"))
