#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""업계 트렌드 레이더 회귀 테스트 — 산후조리원 특약(2026-10) 사례를 실제 데이터랩 시계열로 백테스트."""
import datetime as dt
import os
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
import coverage_terms  # noqa: E402
import event_engine as ee  # noqa: E402
import trend_radar as tr  # noqa: E402

# 네이버 데이터랩 주간 지수(산후조리원 보험/특약/보장 묶음), 2026-10-27 조회 — 10-26 주에 0→100 급등
SANHU_20261027 = [1.5, 3.0, 2.7, 1.8, 4.1, 2.2, 2.7, 2.0, 3.7, 1.2, 2.2, 1.4, 0.7, 1.5, 2.9, 2.1, 1.8, 2.4, 2.4, 100.0]
# 같은 날 대조군(태아 보험 묶음) — 평탄해야 한다
TAEA_20261027 = [94.3, 100.0, 91.1, 92.2, 82.1, 96.4, 89.6, 89.4, 87.3, 85.0, 86.4, 87.7, 88.0, 86.0, 64.5,
                 89.0, 74.4, 82.3, 78.9, 77.6]
PRODUCTS = [{"key": "woman", "name": "여성건강보험"}, {"key": "birth", "name": "임신·출산(태아)보험"},
            {"key": "driver", "name": "운전자보험"}, {"key": "hrmf", "name": "주택화재보험"}]


def news_item(title, desc="", day="Mon, 26 Oct 2026 09:00:00 +0900", url=None):
    return {"title": title, "description": desc, "pubDate": day,
            "originallink": url or f"https://news.example.com/{abs(hash(title))}"}


class TestExtraction(unittest.TestCase):
    def test_real_headlines(self):
        self.assertIn("산후조리원", tr.extract_terms("한화손보 산후조리원 특약, 설계사들 '11월까지' vs 사측 '언더라이팅'"))
        self.assertIn("산후조리원", tr.extract_terms("출산지원금부터 산후조리원 보장까지⋯여성보험 판 커진다"))

    def test_verb_forms_and_generic_words_are_not_terms(self):
        for text in ("꼭 필요한 보장 담았다", "가입한 특약 확인", "보험사 특약 출시", "주요 담보 강화", "치료비 보장 확대"):
            self.assertEqual(tr.extract_terms(text), [], text)

    def test_particles_stripped(self):
        self.assertEqual(tr.extract_terms("변호사자문을 보장"), ["변호사자문"])
        self.assertEqual(tr.extract_terms("중입자치료도 보장"), ["중입자치료"])

    def test_only_launch_headlines_count(self):
        arts = [{"t": "산후조리원 특약 출시", "d": "", "date": "2026-10-26", "url": "u1", "src": "a"},
                {"t": "산후조리원 특약 후기", "d": "", "date": "2026-10-26", "url": "u2", "src": "b"}]
        self.assertEqual(len(tr.launch_articles(arts)), 1)


class TestSpike(unittest.TestCase):
    def test_backtest_sanhujoriwon_flagged_on_1027(self):
        r = tr.detect_spike(SANHU_20261027)
        self.assertEqual(r["status"], "급등")
        self.assertEqual(r["latest"], 100.0)
        self.assertLess(r["baseline"], 5)

    def test_backtest_control_flat(self):
        self.assertEqual(tr.detect_spike(TAEA_20261027)["status"], "평탄")

    def test_first_rise_from_zero(self):
        self.assertEqual(tr.detect_spike([0] * 12 + [14])["status"], "신규 부상")

    def test_no_search(self):
        self.assertEqual(tr.detect_spike([0] * 20)["status"], "검색 없음")

    def test_datalab_series_fills_missing_weeks(self):
        today = dt.date(2026, 10, 27)
        seen = {}

        def fake(body):
            seen.update(body)
            return {"results": [{"data": [{"period": "2026-10-26", "ratio": 100}]}]}
        s = tr.datalab_series("산후조리원", today, fetch=fake)
        self.assertEqual(len(s), tr.WEEKS)
        self.assertEqual(s[-1], {"week": "2026-10-26", "ratio": 100.0})
        self.assertTrue(all(p["ratio"] == 0 for p in s[:-1]))
        self.assertEqual(seen["timeUnit"], "week")
        self.assertIn("산후조리원 특약", seen["keywordGroups"][0]["keywords"])


class TestHistory(unittest.TestCase):
    def test_update_history_idempotent(self):
        today = dt.date(2026, 10, 27)
        arts = [{"t": "산후조리원 특약 출시", "d": "", "date": "2026-10-26", "url": "u1", "src": "a"}]
        h = tr.update_history({"terms": {}}, arts, today)
        h = tr.update_history(h, arts, today)
        self.assertEqual(h["terms"]["산후조리원"]["days"], {"2026-10-26": 1})

    def test_search_channel_new_and_surge_after_warmup(self):
        d0 = dt.date(2026, 10, 12)
        h = {"terms": {}}
        rows = {"birth": [{"relKeyword": "태아보험", "monthlyPcQcCnt": 1000, "monthlyMobileQcCnt": 9000},
                          {"relKeyword": "산후조리원보험", "monthlyPcQcCnt": 20, "monthlyMobileQcCnt": 60},
                          {"relKeyword": "삼성태아보험", "monthlyPcQcCnt": 500, "monthlyMobileQcCnt": 500}]}
        tr.update_search_history(h, rows, d0)
        self.assertNotIn("삼성태아보험", h["sa"], "경쟁사 브랜드 검색어는 추적하지 않는다")
        self.assertEqual(tr.search_candidates(h, d0, set()), [], "웜업 전·기준 없음 → 후보 없음")
        d1 = d0 + dt.timedelta(days=14)
        rows["birth"][1] = {"relKeyword": "산후조리원보험", "monthlyPcQcCnt": 300, "monthlyMobileQcCnt": 900}
        rows["birth"].append({"relKeyword": "산후조리원특약", "monthlyPcQcCnt": 100, "monthlyMobileQcCnt": 400})
        tr.update_search_history(h, rows, d1)
        got = {c["term"]: c for c in tr.search_candidates(h, d1, set())}
        self.assertEqual(got["산후조리원보험"]["kind"], "검색 급증")
        self.assertEqual(got["산후조리원특약"]["kind"], "신규 검색어")
        self.assertEqual(got["산후조리원보험"]["seed_product"], "birth")
        self.assertNotIn("태아보험", got)


class TestMappingAndRun(unittest.TestCase):
    def test_map_products_by_cooccurrence(self):
        arts = [{"t": "여성보험 산후조리원 특약 출시", "d": "임신·출산 보장 확대"}]
        top, cov, adj = tr.map_products("산후조리원", arts, PRODUCTS)
        self.assertEqual(top[0]["key"], "woman")
        self.assertEqual(cov, "", "신규 담보는 기존 담보명으로 단정하지 않는다")
        self.assertEqual(adj, "", "산후조리원은 임신출산질환 담보가 아니다 — 인접 담보로도 붙이지 않음")

    def test_known_coverage_term_maps_exactly(self):
        top, cov, _ = tr.map_products("풍수재", [{"t": "주택화재보험 풍수재 특약", "d": ""}], PRODUCTS)
        self.assertEqual((top[0]["key"], cov), ("hrmf", "풍수재"))

    def test_run_end_to_end_feeds_event_engine(self):
        today = dt.date(2026, 10, 27)

        def news(q, display=100):
            return {"items": [news_item("한화손보, 여성보험 산후조리원 특약 출시…배타적사용권 신청", "임신 출산 보장"),
                              news_item("산후조리원 보장 신설 경쟁", "여성보험 출산", url="https://b.example.com/2")]}

        def datalab(body):
            weeks = tr.week_starts(today)
            vals = SANHU_20261027 if "산후조리원" in body["keywordGroups"][0]["groupName"] else [0] * 20
            return {"results": [{"data": [{"period": w, "ratio": v} for w, v in zip(weeks, vals)]}]}

        def ad(hint):
            if hint == "산후조리원보험":
                return {"keywordList": [{"relKeyword": "산후조리원보험", "monthlyPcQcCnt": 300, "monthlyMobileQcCnt": 1700}]}
            return {"keywordList": []}

        out, hist = tr.run(today, products=PRODUCTS, hist={"terms": {}, "alerted": {}},
                           news=news, datalab=datalab, ad=ad)
        top = out["items"][0]
        self.assertEqual((top["term"], top["status"]), ("산후조리원", "급등"))
        self.assertEqual(top["products"][0]["key"], "woman")
        self.assertEqual(top["searchad"]["volume"], 2000)
        self.assertEqual([it["term"] for it in tr.alert_items(out, hist, today)][:1], ["산후조리원"])
        self.assertIn("산후조리원", tr.format_alert(tr.alert_items(out, hist, today), today))

        bundle = {"products": {p["key"]: p for p in PRODUCTS}, "main": [], "calendar": [], "seasonal": {},
                  "signals": {"weather": {"active": []}}, "clip": None, "volume": {}, "history": [],
                  "state_history": [], "radar": out["items"]}
        res = ee.run(bundle, today)
        trend = [r for r in res["recommendations"] if r["event_type"] == "트렌드"]
        self.assertTrue(trend, "트렌드 이벤트가 추천으로 이어져야 한다")
        r = trend[0]
        self.assertEqual(r["product"], "woman")
        self.assertEqual(r["coverage"], "", "인접 담보로 단정하지 않음")
        self.assertIn("필요한 보장", r["description"])
        self.assertTrue(42 <= len(r["description"]) <= 45, r["description"])
        self.assertTrue(any("담보 미매핑" in f for f in r["fact"]))


class TestSeasonCoverage(unittest.TestCase):
    def test_coverage_for_season_hints(self):
        self.assertEqual(coverage_terms.coverage_for("hrmf", "장마·집중호우·태풍"), "풍수재")
        self.assertEqual(coverage_terms.coverage_for("hrmf", "겨울 동파·한파"), "급배수시설누수손해")
        self.assertEqual(coverage_terms.coverage_for("golf", "가을 골프 시즌"), "홀인원비용")
        self.assertEqual(coverage_terms.coverage_for("driver", "설 귀성길"), "형사합의금")
        self.assertEqual(coverage_terms.coverage_for("overseas", "폭설 결항"), "항공기지연비용")
        self.assertEqual(coverage_terms.coverage_for("cncr", "무관한 문구"), "")

    def test_season_hint_terms_exist_in_coverage_terms(self):
        cfg = coverage_terms.load()
        for pk, hints in cfg["season_hints"].items():
            for term in hints:
                self.assertIn(term, cfg["terms"].get(pk, []), f"{pk}: season_hints '{term}'가 terms에 없음")

    def test_event_engine_uses_season_coverage(self):
        ev = {"id": "season-hrmf-7", "type": "계절", "name": "장마·집중호우·태풍", "keywords": ["누수", "침수"],
              "products": ["hrmf"], "source": "seasonal", "state": "active", "months": [7]}
        self.assertEqual(ee._rider(ev, "hrmf"), "풍수재")
        title, desc, sub = ee._copy(ev, "주택화재보험", "active", "hrmf")
        self.assertIn("풍수재 보장(특약)", desc)


if __name__ == "__main__":
    unittest.main()
