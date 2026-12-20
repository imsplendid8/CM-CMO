#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""담보별 키워드 맵·수요 급상승 회귀 테스트."""
import datetime as dt
import os
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
import coverage_demand as cd  # noqa: E402

RULES = cd.load_rules()
TODAY = dt.date(2026, 10, 28)
PRODUCTS = [{"key": "hrmf", "name": "주택화재보험"}, {"key": "woman", "name": "여성건강보험"},
            {"key": "dntl", "name": "치아보험"}, {"key": "birth", "name": "임신·출산(태아)보험"}]


class TestKeywordRules(unittest.TestCase):
    def rel(self, pk, kw):
        return cd.relevant(pk, kw, RULES)

    def test_scope_and_brand_exclusion(self):
        self.assertTrue(self.rel("hrmf", "아파트누수보험"))
        self.assertTrue(self.rel("hrmf", "주택화재보험"))
        for kw in ("상가화재보험", "공장화재보험", "삼성화재보험", "동부화재보험", "영업배상책임보험"):
            self.assertFalse(self.rel("hrmf", kw), kw)

    def test_clinic_and_public_health_noise(self):
        self.assertTrue(self.rel("dntl", "치아보험임플란트"))
        for kw in ("근처치과", "대전임플란트", "건강보험임플란트", "임플란트의료보험"):
            self.assertFalse(self.rel("dntl", kw), kw)

    def test_shared_coverage_name_needs_product_word(self):
        self.assertFalse(self.rel("overseaslong", "일상배상책임보험"), "배상책임은 여러 상품 공통 → 상품 단어 필요")
        self.assertFalse(self.rel("chronic", "1인실입원비"), "유병자는 담보명만으로 채택하지 않는다")
        self.assertTrue(self.rel("chronic", "유병자수술비보험"))

    def test_driver_excludes_one_day_and_auto(self):
        for kw in ("원데이운전자보험", "렌트카보험", "자동차보험"):
            self.assertFalse(self.rel("driver", kw), kw)
        self.assertTrue(self.rel("driver", "운전자보험형사합의금"))

    def test_week_count_situation_dropped(self):
        self.assertFalse(self.rel("woman", "임신5주차"))
        self.assertTrue(self.rel("woman", "임신출산보험"))

    def test_coverage_and_intent(self):
        self.assertEqual(cd.coverage_of("hrmf", "일상생활배상책임보험", RULES), "일상배상책임")
        self.assertEqual(cd.coverage_of("hrmf", "아랫집누수보상", RULES), "급배수시설누수손해")
        self.assertEqual(cd.coverage_of("driver", "교통사고형사합의금", RULES), "형사합의금")
        self.assertEqual(cd.coverage_of("birth", "태아보험", RULES), cd.GENERAL, "상품명을 담보로 오인하지 않는다")
        self.assertEqual(cd.intent_of("아랫집누수보상"), "청구")
        self.assertEqual(cd.intent_of("암보험비교사이트"), "비교")
        self.assertEqual(cd.intent_of("다이렉트화재보험"), "가입")
        self.assertEqual(cd.intent_of("유사암종류"), "정보")


class TestMap(unittest.TestCase):
    def test_build_map_splits_insurance_and_situation_and_tracks_wow(self):
        last_week = TODAY - dt.timedelta(days=7)
        weekly = cd.update_weekly({"kw": {}}, {"hrmf": {"아파트누수보험": 2000, "누수보험": 1000}}, last_week)
        rows = {"hrmf": {"아파트누수보험": 3000, "누수보험": 1000, "화장실누수": 900, "상가화재보험": 500,
                         "인테리어": 9999}}
        cd.update_weekly(weekly, rows, TODAY)
        m = cd.build_map(rows, PRODUCTS, RULES, {}, weekly, TODAY)["hrmf"]
        leak = m["coverages"]["급배수시설누수손해"]
        self.assertEqual(leak["volume"], 4000)
        self.assertEqual([k["kw"] for k in leak["situations"]], ["화장실누수"])
        self.assertEqual(leak["keywords"][0]["wow"], 50.0)
        self.assertEqual(m["rising"][0]["kw"], "아파트누수보험")
        self.assertEqual(m["excluded"], 2)

    def test_keyword_tier_surfaces_issue_hidden_in_product_group(self):
        prod = {"coverages": {cd.GENERAL: {"keywords": [
            {"kw": "여성보험", "vol": 1090, "coverage": cd.GENERAL},
            {"kw": "산후조리원보험", "vol": 19000, "coverage": cd.GENERAL},
            {"kw": "여성보험비교", "vol": 140, "coverage": cd.GENERAL}]}}}
        got = [k["kw"] for k in cd.keyword_tier("woman", prod, RULES)]
        self.assertEqual(got, ["산후조리원보험"], "시드 계열(여성보험·여성보험비교)은 개별 추적하지 않는다")


def series(prev_year, cur_year):
    """(작년 직전4주, 작년 최근7일, 올해 직전4주, 올해 최근7일) 수준 → 407일 일간 시계열."""
    lp, lc, cp, cc = prev_year + cur_year
    days = [1.0] * (365 + 42)
    n = len(days)
    for i in range(n - 35 - 365, n - 7 - 365):
        days[i] = lp
    for i in range(n - 7 - 365, n - 365):
        days[i] = lc
    for i in range(n - 35, n - 7):
        days[i] = cp
    for i in range(n - 7, n):
        days[i] = cc
    return days


class TestAssess(unittest.TestCase):
    def test_seasonal_rise_explained_by_last_year(self):
        a = cd.assess(series((10, 20), (10, 20)))       # 작년에도 같은 시기에 2배
        self.assertEqual(a["status"], "시즌 상승")
        self.assertEqual(a["season_factor"], 2.0)

    def test_unexpected_surge_beyond_last_year(self):
        a = cd.assess(series((10, 10), (10, 30)))       # 작년엔 평탄, 올해 3배
        self.assertEqual(a["status"], "예상 밖 급상승")
        self.assertEqual(a["surprise"], 3.0)

    def test_first_rise_from_zero(self):
        self.assertEqual(cd.assess(series((0, 0), (0, 14)))["status"], "예상 밖 급상승")

    def test_flat_and_decline(self):
        self.assertEqual(cd.assess(series((10, 10), (10, 11)))["status"], "평탄")
        self.assertEqual(cd.assess(series((10, 10), (10, 6)))["status"], "하락")

    def test_datalab_daily_fills_and_requests_dates(self):
        seen = {}

        def fake(body):
            seen.update(body)
            return {"results": [{"data": [{"period": "2026-10-27", "ratio": 100}]}]}
        d = cd.datalab_daily(["산후조리원보험"], TODAY, fetch=fake)
        self.assertEqual(len(d), 365 + 42)
        self.assertEqual(d[-1], 100.0)
        self.assertEqual((seen["timeUnit"], seen["endDate"]), ("date", "2026-10-27"))


class TestRunDemand(unittest.TestCase):
    def cmap(self):
        kw = lambda k, v, c=cd.GENERAL: {"kw": k, "vol": v, "coverage": c, "wow": None}  # noqa: E731
        return {"asof": TODAY.isoformat(), "products": {"woman": {"name": "여성건강보험", "total": 20600, "coverages": {
            "임신출산질환": {"volume": 2570, "situation_volume": 0, "keywords": [kw("출산보험", 1360, "임신출산질환"),
                                                                              kw("임신출산보험", 1210, "임신출산질환")],
                          "situations": []},
            "여성암진단비": {"volume": 20, "situation_volume": 0, "keywords": [kw("여성암진단비", 20, "여성암진단비")],
                         "situations": []},
            cd.GENERAL: {"volume": 18030, "situation_volume": 0, "keywords": [kw("산후조리원보험", 17000), kw("여성보험", 1030)],
                         "situations": []}}}}}

    def test_keyword_surge_detected_and_alerted_once(self):
        def fake(body):
            kws = body["keywordGroups"][0]["keywords"]
            start = dt.date.fromisoformat(body["startDate"])
            vals = series((0, 0), (0, 14)) if kws == ["산후조리원보험"] else series((10, 10), (10, 10))
            return {"results": [{"data": [{"period": (start + dt.timedelta(days=i)).isoformat(), "ratio": v}
                                          for i, v in enumerate(vals)]}]}
        out = cd.run_demand(self.cmap(), TODAY, fetch=fake, pause=0, rules=RULES)
        top = out["items"][0]
        self.assertEqual((top["tier"], top["term"], top["status"]), ("키워드", "산후조리원보험", "예상 밖 급상승"))
        tiers = {i["tier"] for i in out["items"]}
        self.assertEqual(tiers, {"상품", "담보", "키워드"})
        low = next(i for i in out["items"] if i["coverage"] == "여성암진단비" and i["tier"] == "담보")
        self.assertTrue(low["low_volume"])
        fresh = cd.new_alerts(out, TODAY)
        self.assertEqual([cd.alert_key(i) for i in fresh], ["woman|산후조리원보험"])
        self.assertIn("산후조리원보험", cd.format_alert(fresh, TODAY))
        out["alerted"]["woman|산후조리원보험"] = TODAY.isoformat()
        self.assertEqual(cd.new_alerts(out, TODAY + dt.timedelta(days=3)), [], "14일 안에는 다시 알리지 않는다")

    def test_low_volume_surge_is_not_an_alert(self):
        def fake(body):
            start = dt.date.fromisoformat(body["startDate"])
            return {"results": [{"data": [{"period": (start + dt.timedelta(days=i)).isoformat(), "ratio": v}
                                          for i, v in enumerate(series((10, 10), (10, 40)))]}]}
        out = cd.run_demand(self.cmap(), TODAY, fetch=fake, pause=0, rules=RULES)
        low = next(i for i in out["items"] if i["coverage"] == "여성암진단비" and i["tier"] == "담보")
        self.assertEqual(low["status"], "상승")

    def test_map_staleness(self):
        self.assertTrue(cd.map_stale({}, TODAY))
        self.assertFalse(cd.map_stale({"asof": "2026-10-26"}, TODAY))
        self.assertTrue(cd.map_stale({"asof": "2026-10-20"}, TODAY))


if __name__ == "__main__":
    unittest.main()
