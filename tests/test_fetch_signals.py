import json
import unittest
from unittest.mock import patch

from scripts import fetch_signals


class _Response:
    def __init__(self, body):
        self.body = body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.body


class TestFetchSignals(unittest.TestCase):
    def setUp(self):
        self.original = {
            key: getattr(fetch_signals, key)
            for key in (
                "CAR_NEWREG_API_URL", "CAR_NEWREG_KEY", "CAR_NEWREG_FORM_ID",
                "CAR_NEWREG_STYLE_NUM", "CAR_NEWREG_EXTRA_PARAMS", "CAR_NEWREG_START_DT",
                "CAR_NEWREG_END_DT", "CAR_NEWREG_PAGE_NO", "CAR_NEWREG_NUM_OF_ROWS",
            )
        }

    def tearDown(self):
        for key, value in self.original.items():
            setattr(fetch_signals, key, value)

    def test_data_go_url_works_without_stat_molit_form_style(self):
        fetch_signals.CAR_NEWREG_API_URL = "https://apis.data.go.kr/tsm/vehicle/new"
        fetch_signals.CAR_NEWREG_KEY = "encoded-key"
        fetch_signals.CAR_NEWREG_FORM_ID = ""
        fetch_signals.CAR_NEWREG_STYLE_NUM = ""
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = json.dumps({"sido": "서울", "vehicleType": "승용"}, ensure_ascii=False)
        fetch_signals.CAR_NEWREG_START_DT = "202607"
        fetch_signals.CAR_NEWREG_END_DT = "202607"
        captured = {}
        body = json.dumps({"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 12345}}})

        def fake_open(url, timeout=20):
            captured["url"] = url
            return _Response(body)

        with patch.object(fetch_signals.urllib.request, "urlopen", side_effect=fake_open):
            result = fetch_signals.fetch_car_newreg()

        self.assertEqual(result["count"], 12345)
        self.assertEqual(result["source"], "data.go.kr")
        self.assertIn("serviceKey=encoded-key", captured["url"])
        self.assertIn("dataType=JSON", captured["url"])
        self.assertIn("sido=%EC%84%9C%EC%9A%B8", captured["url"])
        self.assertNotIn("form_id", captured["url"])
        self.assertNotIn("style_num", captured["url"])

    def test_monthly_series_uses_latest_count_and_computes_mom(self):
        fetch_signals.CAR_NEWREG_API_URL = "https://apis.data.go.kr/tsm/vehicle/new"
        fetch_signals.CAR_NEWREG_KEY = "encoded-key"
        fetch_signals.CAR_NEWREG_FORM_ID = ""
        fetch_signals.CAR_NEWREG_STYLE_NUM = ""
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        body = json.dumps({"response": {"body": {"items": {"item": [
            {"registYm": "202606", "newRegCnt": "1000"},
            {"registYm": "202607", "newRegCnt": "1250"},
        ]}}}})
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(result["count"], 1250)
        self.assertEqual(result["period"], "202607")
        self.assertEqual(result["mom"], 25.0)

    def test_stat_molit_registration_form_is_stock_not_new(self):
        # 2026-10 실측: form 5498은 '자동차등록대수현황 시도별'(누적) — formList 행=시도×월, 열='차종>용도'
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = "5498"
        fetch_signals.CAR_NEWREG_STYLE_NUM = "2"
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        fetch_signals.CAR_NEWREG_START_DT = "202606"
        fetch_signals.CAR_NEWREG_END_DT = "202607"
        body = json.dumps({"result_status": {"status_code": "INFO-000"}, "result_data": {"formName": "자동차등록대수현황 시도별", "formList": [
            {"date": "202606", "시도명": "서울", "승용>계": 10_000_000, "승용>자가용": 9_000_000, "화물>계": 1_000_000},
            {"date": "202606", "시도명": "부산", "승용>계": 5_000_000, "화물>계": 500_000},
            {"date": "202607", "시도명": "서울", "승용>계": 10_010_000, "승용>자가용": 9_050_000, "화물>계": 1_001_000},
            {"date": "202607", "시도명": "부산", "승용>계": 5_003_000, "화물>계": 500_000},
        ]}}, ensure_ascii=False)
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(result["kind"], "stock")
        self.assertEqual(result["count"], 16_514_000)   # '>계' 열만, 시도 합산(용도별 중복 제외)
        self.assertEqual(result["net_change"], 14_000)
        self.assertEqual(result["period"], "202607")
        note = fetch_signals.build_triggers({}, {}, None, result)["driver"]["note"]
        self.assertIn("등록대수(누적", note)
        self.assertNotIn("신규등록", note)

    def test_stat_molit_stock_uses_total_row_and_column_only(self):
        # 합계 행(시도='계')과 합계 열('총계>계')을 함께 더하면 실제의 4배가 된다(2026-10 실측 1억 674만 대)
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = "5498"
        fetch_signals.CAR_NEWREG_STYLE_NUM = "2"
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        fetch_signals.CAR_NEWREG_START_DT = "202607"
        fetch_signals.CAR_NEWREG_END_DT = "202608"
        def rows(month, seoul, busan):
            mk = lambda sido, n: {"date": month, "시도명": sido, "승용>계": n - 100, "화물>계": 100, "총계>계": n}
            return [mk("계", seoul + busan), mk("서울", seoul), mk("부산", busan)]
        body = json.dumps({"result_data": {"formName": "자동차등록대수현황 시도별",
                                           "formList": rows("202607", 15000000, 11000000) + rows("202608", 15010000, 11005000)}},
                          ensure_ascii=False)
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(result["count"], 26015000)
        self.assertEqual(result["net_change"], 15000)

    def test_stat_molit_stock_ignores_region_subtotal_rows(self):
        # 2026-12 실측 101만 대: 시도마다 '구분=계' 소계 행이 있어 마지막 시도 값만 남던 문제
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = "5498"
        fetch_signals.CAR_NEWREG_STYLE_NUM = "2"
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        fetch_signals.CAR_NEWREG_START_DT = "202610"
        fetch_signals.CAR_NEWREG_END_DT = "202610"
        rows = []
        for sido, n in (("서울", 3_200_000), ("경기", 6_400_000), ("부산", 1_500_000), ("인천", 1_700_000), ("대구", 1_200_000), ("제주", 1_011_214)):
            rows += [{"date": "202610", "시도명": sido, "구분": "계", "총계>계": n},
                     {"date": "202610", "시도명": sido, "구분": "자가용", "총계>계": n - 100_000}]
        body = json.dumps({"result_data": {"formName": "자동차등록대수현황 시도별", "formList": rows}}, ensure_ascii=False)
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(result["count"], 15_011_214)

    def _molit_env(self, rows_per_page=None):
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = "5498"
        fetch_signals.CAR_NEWREG_STYLE_NUM = "2"
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        fetch_signals.CAR_NEWREG_START_DT = "202610"
        fetch_signals.CAR_NEWREG_END_DT = "202610"
        if rows_per_page:
            orig = fetch_signals.CAR_NEWREG_NUM_OF_ROWS
            fetch_signals.CAR_NEWREG_NUM_OF_ROWS = str(rows_per_page)
            self.addCleanup(setattr, fetch_signals, "CAR_NEWREG_NUM_OF_ROWS", orig)

    @staticmethod
    def _district_rows():
        # 2026-12 실측 구조: 시도명 × 시군구 행(소계 없음). '중구'는 서울·부산·인천에 모두 있다
        rows = []
        for sido, gus in (("서울", (("강남구", 2_500_000), ("중구", 700_000))),
                          ("부산", (("중구", 1_000_000), ("해운대구", 500_000))),
                          ("인천", (("중구", 1_700_000),)), ("경기", (("수원시", 6_400_000),)),
                          ("대구", (("중구", 1_200_000),)), ("제주", (("제주시", 1_011_214),))):
            rows += [{"date": "202610", "시도명": sido, "시군구": gu, "총계>계": n} for gu, n in gus]
        return rows

    def test_stat_molit_stock_district_rows_with_duplicate_names(self):
        self._molit_env()
        body = json.dumps({"result_data": {"formName": "자동차등록대수현황 시도별", "formList": self._district_rows()}},
                          ensure_ascii=False)
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(result["count"], 15_011_214)

    def test_stat_molit_stock_fetches_following_pages(self):
        self._molit_env(rows_per_page=3)
        rows = self._district_rows()
        pages = [rows[i:i + 3] for i in range(0, len(rows), 3)]  # 3·3·2행 → 마지막 페이지가 덜 차면 멈춘다
        bodies = [_Response(json.dumps({"result_data": {"formName": "자동차등록대수현황 시도별", "formList": pg}},
                                       ensure_ascii=False)) for pg in pages]
        with patch.object(fetch_signals.urllib.request, "urlopen", side_effect=bodies) as op:
            result = fetch_signals.fetch_car_newreg()
        self.assertEqual(op.call_count, len(pages))
        self.assertEqual(result["count"], 15_011_214)

    def test_stat_molit_stock_out_of_range_is_error_not_number(self):
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = "5498"
        fetch_signals.CAR_NEWREG_STYLE_NUM = "2"
        fetch_signals.CAR_NEWREG_EXTRA_PARAMS = ""
        fetch_signals.CAR_NEWREG_START_DT = "202610"
        fetch_signals.CAR_NEWREG_END_DT = "202610"
        body = json.dumps({"result_data": {"formName": "자동차등록대수현황 시도별",
                                           "formList": [{"date": "202610", "시도명": "제주", "총계>계": 1_011_214}]}}, ensure_ascii=False)
        with patch.object(fetch_signals.urllib.request, "urlopen", return_value=_Response(body)):
            result = fetch_signals.fetch_car_newreg()
        self.assertIsNone(result["count"])
        self.assertIn("집계 이상", result["error"])
        self.assertNotIn("driver", fetch_signals.build_triggers({}, {}, None, result))

    def test_moj_uuid_index_from_public_spec(self):
        spec = {"paths": {
            "/15099985/v1/uddi:28f5faae-4c32-4a9a-a986-c415e43a5657": {"get": {"summary": "법무부_2(출입국심사)월별 출입국자 현황_20260831"}},
            "/15099985/v1/uddi:11111111-2222-3333-4444-555555555555": {"get": {"summary": "다른 데이터_20261130"}}}}
        idx = fetch_signals._moj_uuid_index(opener=lambda url, timeout=20: _Response(json.dumps(spec, ensure_ascii=False)))
        self.assertEqual(idx, {"202608": "28f5faae-4c32-4a9a-a986-c415e43a5657"})

    def test_stat_molit_url_still_requires_form_style(self):
        fetch_signals.CAR_NEWREG_API_URL = "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do"
        fetch_signals.CAR_NEWREG_KEY = "key"
        fetch_signals.CAR_NEWREG_FORM_ID = ""
        fetch_signals.CAR_NEWREG_STYLE_NUM = ""
        result = fetch_signals.fetch_car_newreg()
        self.assertIsNone(result["count"])
        self.assertIn("FORM_ID", result["error"])


if __name__ == "__main__":
    unittest.main()
