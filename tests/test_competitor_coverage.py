#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""경쟁사 검색광고 소재 — 담보 단위 분석 회귀 테스트(가상 광고 문구)."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import competitor_coverage as cc  # noqa: E402
import coverage_demand as cd  # noqa: E402

RULES = cd.load_rules()
PRODUCTS = [{"key": "driver", "name": "운전자보험", "special": []},
            {"key": "hrmf", "name": "주택화재보험", "special": []},
            {"key": "dntl", "name": "치아보험", "special": []}]
CMAP = {"products": {
    "driver": {"name": "운전자보험", "coverages": {
        "변호사선임비용": {"volume": 4500, "keywords": [{"kw": "변호사선임비용", "vol": 3100, "kind": "보험"}]},
        "형사합의금": {"volume": 1600, "keywords": [{"kw": "운전자보험", "vol": 900, "kind": "보험"},
                                                   {"kw": "교통사고형사합의금", "vol": 800, "kind": "보험"}]},
        "보복운전피해보장": {"volume": 10, "keywords": [{"kw": "보복운전피해보장", "vol": 10, "kind": "보험"}]},
        "상품 일반": {"volume": 80000, "keywords": [{"kw": "운전자보험", "vol": 37000, "kind": "보험"}]},
    }},
    "hrmf": {"name": "주택화재보험", "coverages": {
        "일상배상책임": {"volume": 20000, "keywords": [{"kw": "일상배상책임보험", "vol": 10000, "kind": "보험"}]},
        "풍수재": {"volume": 210, "keywords": [{"kw": "풍수재해보험", "vol": 150, "kind": "보험"}]},
    }},
}}


def ad(product, brand, domain, title, desc, date="2026-12-21", device="pc", keyword="운전자보험", ext=()):
    return {"kind": "powerlink", "product": product, "brand": brand, "domain": domain, "title": title,
            "desc": desc, "extensions": list(ext), "date": date, "device": device, "keyword": keyword, "rank": 1}


class TestPlan(unittest.TestCase):
    def test_main_keyword_plus_top_coverages_without_duplicates(self):
        p = cc.plan(CMAP, PRODUCTS)
        driver = [x for x in p if x["product"] == "driver"]
        self.assertEqual(driver[0], {"product": "driver", "keyword": "운전자보험", "coverage": cd.PRODUCT_ALL})
        self.assertEqual([x["coverage"] for x in driver[1:]], ["변호사선임비용", "형사합의금"],
                         "검색량 순 · 상품 일반·소량(보복운전 10회) 제외")
        self.assertEqual(driver[2]["keyword"], "교통사고형사합의금", "대표어와 같은 키워드는 건너뛴다")


class TestTagging(unittest.TestCase):
    def test_longest_coverage_wins_and_variants_merge(self):
        pats = cc.tag_patterns("hrmf", RULES, CMAP)
        self.assertEqual(cc.tag_coverages("가족 일상배상책임까지 든든하게", pats), ["일상배상책임"],
                         "일상배상책임 안의 배상책임은 다시 세지 않는다")
        self.assertEqual(cc.tag_coverages("화재 및 배상책임 보장", pats), ["일상배상책임"],
                         "배상책임 단독 표현은 키워드 맵의 일상배상책임으로 모은다")
        self.assertEqual(cc.tag_coverages("태풍·침수 피해 대비", pats), ["풍수재"])

    def test_ad_synonyms(self):
        d = cc.tag_patterns("driver", RULES, CMAP)
        self.assertEqual(set(cc.tag_coverages("교통사고 합의금부터 변호사선임비까지", d)), {"형사합의금", "변호사선임비용"})
        t = cc.tag_patterns("dntl", RULES)
        self.assertIn("보존치료", cc.tag_coverages("충치 치료도 개수 제한 없이", t))
        self.assertEqual(cc.tag_coverages("다이렉트로 간편하게 가입", t), [])


class TestOffers(unittest.TestCase):
    def test_offer_tokens_are_short_and_normalized(self):
        text = "신세계 상품권 최대3만원증정 월 9,000원이상 가입시 · 자동차보험 고객은 7%할인 · 판매수수료0원"
        self.assertEqual(cc.offers_of(text, ["가입 이벤트", "보험료 확인"]),
                         ["신세계상품권 최대 3만원", "자동차보험 고객 7% 할인", "월 9,000원 이상", "판매수수료 0원", "가입이벤트"])
        self.assertEqual(cc.offers_of("N페이 포인트 최대 3만원 증정"), ["네이버페이 최대 3만원"])


class TestNormalize(unittest.TestCase):
    def test_filters_own_brand_and_non_insurers_and_merges_keywords(self):
        rows = [
            ad("driver", "가상손해보험다이렉트", "direct.kbinsure.co.kr", "KB다이렉트 공식 운전자보험", "변호사선임비용 보장(특약)"),
            ad("driver", "KB손해보험다이렉트", "direct.kbinsure.co.kr", "KB다이렉트 공식 운전자보험", "변호사선임비용 보장(특약)",
               keyword="변호사선임비용"),
            ad("driver", "한화손보다이렉트", "direct.hwgeneralins.com", "한화 운전자보험", "형사합의금 보장(특약)"),
            ad("driver", "법무법인가상", "law-example.com", "교통사고 형사 변호사", "운전자보험 변호사비 특약 확인"),
            ad("driver", "가상의원", "clinic.example.com", "교통사고 손해배상 상담", "손해배상 계산기"),
            ad("driver", "DB손해보험다이렉트", "m.directidb.co.kr", "DB다이렉트 운전자보험", "형사합의금 보장(특약)",
               device="mobile"),
        ]
        out = cc.normalize(rows, PRODUCTS, RULES, CMAP)
        self.assertEqual([(o["brand"], o["device"]) for o in out], [("KB손해보험", "pc"), ("DB손해보험", "mobile")],
                         "자사·법무법인·비보험 광고 제외, 광고주 표준화")
        self.assertEqual(out[0]["keywords"], ["운전자보험", "변호사선임비용"], "같은 광고는 1건으로, 키워드만 누적")
        self.assertEqual(out[0]["coverages"], ["변호사선임비용"])

    def test_merge_replaces_same_run_and_prunes_old(self):
        today = dt.date(2026, 12, 21)
        old = [{"date": "2026-10-01", "product": "driver", "device": "pc", "rank": 1},
               {"date": "2026-12-17", "product": "driver", "device": "pc", "rank": 1},
               {"date": "2026-12-21", "product": "driver", "device": "pc", "rank": 1, "stale": True}]
        new = [{"date": "2026-12-21", "product": "driver", "device": "pc", "rank": 1}]
        rows = cc.merge(old, new, today)
        self.assertEqual([r["date"] for r in rows], ["2026-12-17", "2026-12-21"])
        self.assertNotIn("stale", rows[-1])


def obs(date, brand, covs, offers=(), product="driver", device="pc"):
    return {"date": date, "product": product, "device": device, "brand": brand, "keywords": ["운전자보험"],
            "rank": 1, "title": "", "desc": "", "coverages": list(covs), "offers": list(offers)}


class TestAnalyze(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(cc.classify(4500, 3, 8), "포화")
        self.assertEqual(cc.classify(4500, 3, 16), "경쟁 보통", "3곳이어도 광고주 16곳 중이면 포화 아님")
        self.assertEqual(cc.classify(1600, 1, 8), "공백")
        self.assertEqual(cc.classify(50, 1, 8), "수요 적음")
        self.assertEqual(cc.classify(50, 4, 8), "포화", "수요가 적어도 경쟁이 몰리면 포화")

    def test_states_and_weekly_changes(self):
        rows = [
            obs("2026-12-14", "KB손해보험", ["변호사선임비용"], ["신세계상품권 최대 3만원"]),
            obs("2026-12-14", "DB손해보험", ["변호사선임비용", "형사합의금"]),
            obs("2026-12-14", "현대해상", ["변호사선임비용"]),
            obs("2026-12-14", "롯데손해보험", []),
            obs("2026-12-18", "KB손해보험", []),            # 4일 전 수집 — 주간 비교 기준이 아니다
            obs("2026-12-21", "KB손해보험", ["변호사선임비용", "형사합의금"], ["네이버페이 최대 3만원"]),
            obs("2026-12-21", "DB손해보험", ["변호사선임비용"], device="mobile"),
            obs("2026-12-21", "현대해상", ["변호사선임비용"]),
            obs("2026-12-21", "삼성화재", []),
        ]
        demand = {"items": [{"product": "driver", "coverage": "형사합의금", "tier": "담보", "status": "시즌 상승",
                             "change_pct": 30.0}]}
        res = cc.analyze(rows, CMAP, demand, PRODUCTS)
        p = res["products"]["driver"]
        self.assertEqual((p["latest"], p["baseline"]), ("2026-12-21", "2026-12-14"))
        states = {c["coverage"]: c for c in p["coverages"]}
        self.assertEqual(states["변호사선임비용"]["state"], "포화")
        self.assertEqual(states["형사합의금"]["state"], "공백")
        self.assertEqual(states["형사합의금"]["demand_status"], "시즌 상승")
        self.assertEqual(states["보복운전피해보장"]["state"], "수요 적음")
        self.assertEqual(p["gaps"], ["형사합의금"])
        self.assertEqual(p["coverages"][0]["coverage"], "형사합의금", "공백이 맨 앞")
        ch = p["changes"]
        self.assertEqual(ch["new_appeals"], [{"brand": "KB손해보험", "coverage": "형사합의금"}])
        self.assertEqual(ch["dropped_appeals"], [{"brand": "DB손해보험", "coverage": "형사합의금"}])
        self.assertEqual(ch["new_offers"], [{"brand": "KB손해보험", "text": "네이버페이 최대 3만원"}])
        self.assertEqual(ch["dropped_offers"], [{"brand": "KB손해보험", "text": "신세계상품권 최대 3만원"}])
        self.assertEqual((ch["new_brands"], ch["dropped_brands"]), (["삼성화재"], ["롯데손해보험"]))
        self.assertEqual(p["devices"], {"pc": 3, "mobile": 1})

    def test_first_run_has_no_changes(self):
        res = cc.analyze([obs("2026-12-21", "KB손해보험", ["변호사선임비용"])], CMAP, {}, PRODUCTS)
        self.assertIsNone(res["products"]["driver"]["changes"])


class TestRun(unittest.TestCase):
    def test_ingest_end_to_end(self):
        with tempfile.TemporaryDirectory() as root:
            for rel, obj in ((cc.PRODUCTS_REL, {"products": PRODUCTS}), (cd.MAP_REL, CMAP), (cd.DEMAND_REL, {}),
                             (cd.RULES_REL, RULES)):
                os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
                with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
            os.makedirs(os.path.join(root, "serp"))
            src = os.path.join(root, "dom.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump({"observations": [ad("driver", "KB손해보험다이렉트", "direct.kbinsure.co.kr",
                                               "KB다이렉트 운전자보험", "변호사선임비용 보장(특약)")]}, f, ensure_ascii=False)
            res, added = cc.run(root=root, ingest=src, today=dt.date(2026, 12, 21))
            self.assertEqual(added, 1)
            self.assertEqual(res["products"]["driver"]["brands"], ["KB손해보험"])
            with open(os.path.join(root, cc.OBS_REL), encoding="utf-8") as f:
                stored = json.load(f)
            self.assertEqual(len(stored["observations"]), 1, "누적 파일은 한 줄 한 행이어도 유효한 JSON")
            with open(os.path.join(root, cc.OUT_REL), encoding="utf-8") as f:
                self.assertIn("driver", json.load(f)["products"])


if __name__ == "__main__":
    unittest.main()


class TestAlerts(unittest.TestCase):
    OWN = {"driver": ["형사합의금", "변호사선임비용"]}
    MAIN = ["driver"]

    def rows(self):
        return [
            obs("2026-12-14", "KB손해보험", ["형사합의금"]),
            obs("2026-12-17", "KB손해보험", ["변호사선임비용"]),
            obs("2026-12-21", "KB손해보험", ["형사합의금", "변호사선임비용"]),      # 로테이션 — 14일 안에 본 소구
            obs("2026-12-21", "삼성화재", ["형사합의금", "보복운전피해보장"], offers=["상품권 최대 3만원"]),
            obs("2026-12-21", "가상비교몰", ["형사합의금"], offers=["10% 할인"]),     # 주요 보험사 아님
        ]

    def test_only_new_major_insurer_items_on_own_coverages(self):
        alerts, log = cc.alerts_of(self.rows(), PRODUCTS, main=self.MAIN, own_terms=self.OWN,
                                   today=dt.date(2026, 12, 21))
        self.assertEqual(len(alerts), 1)
        items = alerts[0]["items"]
        self.assertEqual([(i["kind"], i["brand"], i.get("coverage") or i.get("text")) for i in items],
                         [("소구", "삼성화재", "형사합의금"), ("프로모션", "삼성화재", "상품권 최대 3만원")])
        self.assertTrue(alerts[0]["main"])
        self.assertEqual(len(log), 2)

    def test_cooldown_and_min_prior_runs(self):
        _, log = cc.alerts_of(self.rows(), PRODUCTS, own_terms=self.OWN, today=dt.date(2026, 12, 21))
        again, _ = cc.alerts_of(self.rows(), PRODUCTS, own_terms=self.OWN, log=log, today=dt.date(2026, 12, 24))
        self.assertEqual(again, [], "같은 항목은 14일 안에 다시 알리지 않는다")
        later, _ = cc.alerts_of(self.rows(), PRODUCTS, own_terms=self.OWN, log=log, today=dt.date(2027, 1, 6))
        self.assertEqual(len(later), 1, "쿨다운이 지나면 다시 후보")
        first = [r for r in self.rows() if r["date"] != "2026-12-14"]
        none, _ = cc.alerts_of(first, PRODUCTS, own_terms=self.OWN, today=dt.date(2026, 12, 21))
        self.assertEqual(none, [], "앞선 수집이 2회 미만이면 비교하지 않는다")

    def test_format_telegram(self):
        alerts, _ = cc.alerts_of(self.rows(), PRODUCTS, main=self.MAIN, own_terms=self.OWN,
                                 today=dt.date(2026, 12, 21))
        res = {"asof": "2026-12-21", "alerts": alerts, "products": {"driver": {"coverages": [
            {"coverage": "형사합의금", "brands": ["삼성화재", "KB손해보험", "가상비교몰"], "state": "포화"}]}}}
        msg = cc.format_telegram(res)
        self.assertIn("⭐ 운전자보험", msg)
        self.assertIn("삼성화재 — 형사합의금 소구 시작 (지금 3개 사 · 포화)", msg)
        self.assertIn("복제하지 않습니다", msg)
        self.assertEqual(cc.format_telegram({"alerts": []}), "")
