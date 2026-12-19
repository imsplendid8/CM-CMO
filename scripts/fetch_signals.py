#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수요 트리거 실데이터화 — 공공데이터(data.go.kr)로 상품별 실시간 수요 신호 산출.

출력: data/signals.json
  {
    "asof": "2026-07-23", "source": "data.go.kr" | "sample",
    "weather": {"active": ["호우", ...]},
    "travel":  {"overseas_ratio": 88.0, "avg": 61.0, "period": "2026-07-01"},  # 여행자보험 검색수요(데이터랩)
    "newreg":  {"count": 12345, "period": "2026-07", "mom": 4.2},  # 자동차 신규등록정보(통계누리)
    "triggers": { "hrmf": {"level":"high","note":"호우특보 발효 → 누수·침수 담보 수요"}, ... }
  }

- 상품 트리거 레벨(high/normal)을 미리 계산해두면, 뉴스툴은 그대로 읽어서 칩만 표시.
- 이 샌드박스는 외부망 차단 → 실제 호출은 GitHub Actions(signals.yml)에서. 로컬 미리보기는 --sample.
- 키: 환경변수 DATA_GO_KR_KEY (data.go.kr 마이페이지 > 인증키. 하나로 여러 서비스 사용).
- 관광 출입국 통계는 환경변수 TOUR_API_URL / TOUR_API_KEY 로 연결한다.
- 자동차 신규등록정보는 통계누리 URL이면 CAR_NEWREG_FORM_ID / CAR_NEWREG_STYLE_NUM까지,
  data.go.kr REST URL이면 CAR_NEWREG_API_URL / CAR_NEWREG_KEY만으로 연결한다.
  서비스별 고유 파라미터가 필요하면 CAR_NEWREG_EXTRA_PARAMS(JSON 객체)를 추가한다.

엔드포인트는 상수로 분리 — 첫 실행에서 응답 스키마에 맞춰 PARSE 부분만 조정하면 됩니다.
"""
import os, sys, json, re, datetime, urllib.parse, urllib.request, urllib.error, xml.etree.ElementTree as ET

try:
    from scripts.io_utils import atomic_json_write
except ModuleNotFoundError:  # python scripts/fetch_signals.py
    from io_utils import atomic_json_write

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "signals.json")
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
TOUR_API_URL = os.environ.get("TOUR_API_URL", "").strip()
TOUR_API_KEY = os.environ.get("TOUR_API_KEY", "").strip()
TOUR_API_FORMAT = os.environ.get("TOUR_API_FORMAT", "json").strip().lower()
TOUR_API_START_DT = os.environ.get("TOUR_API_START_DT", "").strip()
TOUR_API_END_DT = os.environ.get("TOUR_API_END_DT", "").strip()
TOUR_API_PAGE_NO = os.environ.get("TOUR_API_PAGE_NO", "1").strip()
TOUR_API_NUM_OF_ROWS = os.environ.get("TOUR_API_NUM_OF_ROWS", "10").strip()
CAR_NEWREG_API_URL = os.environ.get("CAR_NEWREG_API_URL", "http://stat.molit.go.kr/portal/openapi/service/rest/getList.do").strip()
CAR_NEWREG_KEY = os.environ.get("CAR_NEWREG_KEY", "").strip()
CAR_NEWREG_FORM_ID = os.environ.get("CAR_NEWREG_FORM_ID", "").strip()
CAR_NEWREG_STYLE_NUM = os.environ.get("CAR_NEWREG_STYLE_NUM", "").strip()
CAR_NEWREG_START_DT = os.environ.get("CAR_NEWREG_START_DT", "").strip()
CAR_NEWREG_END_DT = os.environ.get("CAR_NEWREG_END_DT", "").strip()
CAR_NEWREG_PAGE_NO = os.environ.get("CAR_NEWREG_PAGE_NO", "1").strip()
CAR_NEWREG_NUM_OF_ROWS = os.environ.get("CAR_NEWREG_NUM_OF_ROWS", "1000").strip()   # 17개 시도 × 6개월(+소계 행)이 100행을 넘는다
CAR_NEWREG_EXTRA_PARAMS = os.environ.get("CAR_NEWREG_EXTRA_PARAMS", "").strip()
MOJ_EXIT_API_KEY = os.environ.get("MOJ_EXIT_API_KEY", "").strip()
TODAY = datetime.date.today().isoformat()

# DEBUG
if not MOJ_EXIT_API_KEY:
    print("[WARN] MOJ_EXIT_API_KEY not set")
    print(f"[DEBUG] All env keys: {', '.join(sorted([k for k in os.environ.keys() if 'MOJ' in k or 'TOUR' in k or 'API' in k]))}")

# ── 엔드포인트 ─────────────────────────────
KMA_WARN = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList"   # 기상청 기상특보 (JSON · data.go.kr · HTTPS 우선)
# 해외여행 수요 = 네이버 데이터랩 '여행자보험' 검색수요(openapi.naver.com · NAVER_CLIENT 키)
# (출입국관광통계 openapi.tour.go.kr는 GitHub Actions에서 네트워크 불통 → 대체)

def _get(url, params, timeout=20):   # JSON 응답용(기상청)
    params = dict(params); params["serviceKey"] = KEY; params.setdefault("dataType", "JSON")
    q = urllib.parse.urlencode(params, safe="%")
    with urllib.request.urlopen(url + "?" + q, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))

def _error_detail(e):
    """HTTP 오류 응답 본문에서 공공데이터포털 오류 코드(returnAuthMsg 등)를 뽑아 원인을 남긴다."""
    try:
        body = e.read().decode("utf-8", "ignore")
    except Exception:
        body = ""
    code = re.search(r"<(?:returnAuthMsg|errMsg|resultMsg)>([^<]+)<", body)
    detail = code.group(1) if code else re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()[:80]
    return f"HTTP {getattr(e, 'code', '?')}" + (f" · {detail}" if detail else "")


def fetch_weather():
    """발효 중인 기상특보 종류 목록. 스키마: response.body.items.item[].title/other.

    2026-09-08부터 http 호출이 403 — HTTPS를 먼저 쓰고, 실패하면 http로 한 번 더 시도한다.
    실패 사유는 응답 본문의 포털 오류 코드까지 남긴다(키 미승인·만료와 접속 차단을 구분).
    """
    d, last_error = None, ""
    for url in (KMA_WARN, KMA_WARN.replace("https://", "http://", 1)):
        try:
            d = _get(url, {"numOfRows": 50, "pageNo": 1})
            break
        except urllib.error.HTTPError as e:
            last_error = _error_detail(e)
        except ValueError:
            last_error = "JSON 아님(포털 오류 응답) — 인증키 활용신청·만료 확인"
        except Exception as e:
            last_error = str(e)[:120]
    if d is None:
        return {"active": [], "error": last_error}
    try:
        items = (((d or {}).get("response", {}).get("body", {}) or {}).get("items", {}) or {}).get("item", [])
        if isinstance(items, dict): items = [items]
        kinds = set()
        for it in items:
            t = str(it.get("title") or it.get("t6") or "")
            for k in ("호우", "태풍", "대설", "한파", "폭염", "강풍", "건조"):
                if k in t: kinds.add(k)
        return {"active": sorted(kinds)}
    except Exception as e:
        return {"active": [], "error": str(e)[:120]}

def fetch_travel():
    """해외여행보험 수요 = 네이버 데이터랩 '여행자보험' 일간 검색수요(상대지수). 최근 7일 평균 vs 90일 평균으로 성수기 상승 판정.
    (출입국관광통계 openapi.tour.go.kr는 GitHub Actions에서 불통 → 확실히 닿는 네이버 DataLab로 대체.)"""
    nid = os.environ.get("NAVER_CLIENT_ID", "").strip()
    nsec = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
    if not (nid and nsec):
        return {"overseas_ratio": None, "error": "NAVER_CLIENT_ID/SECRET 없음(데이터랩)"}
    end = datetime.date.today() - datetime.timedelta(days=1)                  # 어제(오늘은 미완)
    start = end - datetime.timedelta(days=95)                                 # 약 90일
    body = json.dumps({"startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "date",
                       "keywordGroups": [{"groupName": "여행자보험", "keywords": ["여행자보험", "해외여행보험", "여행보험"]}]}).encode("utf-8")
    try:
        req = urllib.request.Request("https://openapi.naver.com/v1/datalab/search", data=body,
              headers={"X-Naver-Client-Id": nid, "X-Naver-Client-Secret": nsec, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8"))
        data = (d.get("results") or [{}])[0].get("data") or []
        if not data:
            return {"overseas_ratio": None, "error": "데이터랩 결과 없음"}
        ratios = [x["ratio"] for x in data]
        recent = ratios[-7:] or ratios
        r7 = round(sum(recent) / len(recent), 1)
        avg = round(sum(ratios) / len(ratios), 1)
        return {"overseas_ratio": r7, "period": data[-1]["period"], "avg": avg, "peak": round(max(ratios), 1), "basis": "최근 7일 평균 vs 90일"}
    except Exception as e:
        return {"overseas_ratio": None, "error": str(e)[:140]}

def _coerce_float(value):
    try:
        if value is None:
            return None
        text = str(value).strip().replace(",", "")
        if not text:
            return None
        return float(text)
    except Exception:
        return None

def _find_first_number(payload):
    if isinstance(payload, dict):
        for key in ("value", "cnt", "count", "total", "totalCount", "result", "data", "item", "items"):
            if key in payload:
                found = _find_first_number(payload[key])
                if found is not None:
                    return found
        for val in payload.values():
            found = _find_first_number(val)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_first_number(item)
            if found is not None:
                return found
    else:
        return _coerce_float(payload)
    return None

def _extract_tour_series(payload):
    """출입국 통계 API 응답에서 월별·국가별 시계열 추출 시도.
    응답 구조가 다양하므로 가능한 범위 내에서 유연하게 수집."""
    series = []
    months = {}

    def walk(node, key_path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{key_path}/{k}")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{key_path}[{i}]")
        else:
            text = str(node or "").strip()
            # 기간 찾기 (202607, 2026-07, 2026-07-01, etc.)
            if re.match(r"\d{6,8}", text):
                period = re.match(r"(\d{6,8})", text).group(1)
                if len(period) == 8:
                    period = period[:6]
                # 같은 기간 내에서 가장 큰 숫자 찾기
                if period not in months:
                    months[period] = 0

    # 중복 제거 및 정렬
    for period in sorted(months.keys()):
        series.append({"period": period, "data": months[period]})

    return series

def _get_moj_uuid(yyyymm):
    """월별 UUID 맵핑. data.go.kr의 각 월별 엔드포인트는 고유한 UUID를 사용한다."""
    uuid_map = {
        "202304": "f4ad1bd4-bd38-46f4-a94e-9589a9771990", "202305": "43ce02ef-2cac-4d2f-b30b-a20fea3d8f64",
        "202306": "c4d30ef5-5964-4f9c-953c-f836b2d54238", "202307": "7415c099-7035-4433-b219-ccbadce7bccc",
        "202308": "a211f5ec-def3-4638-9256-a5ed75571efe", "202309": "617ddb47-0897-487f-bfeb-c288bab8554f",
        "202310": "fb0c08d2-be42-4592-8d34-ddfc2db6862a", "202311": "992acb75-f83f-472d-b5d5-a152bac7143d",
        "202312": "5d62fb78-fbbd-4b5c-a705-d416377ee767", "202401": "d76bf29d-ff4b-4da2-85b5-93f02b7269e1",
        "202402": "f5d6e39c-fc54-4e5e-a162-da753e004b49", "202403": "13d7f7a6-f242-4a32-8d39-dec2f77e26e0",
        "202404": "1d2f9916-3e02-4b06-a7e3-9126267b1cca", "202405": "92c8297f-a8e4-4dde-8c2a-e47f92df26b6",
        "202406": "816574ac-548c-4cec-b7cb-b3aaff6a1320", "202407": "ccda1f08-1217-4805-89a1-db1a60d051b1",
        "202408": "9c3f6914-300d-46a7-a936-eccc99b17124", "202409": "f9422a3a-80d4-4d2c-b64f-9fe0659a1718",
        "202410": "a2bd2d64-f623-4837-a583-c7ecf73efa40", "202411": "8c4a5791-0486-42d4-a121-f5e786a08dba",
        "202412": "d318aa12-ea7e-41cc-83cd-c5be454e5fce", "202501": "5086d071-cced-4381-9495-9c44afbd03a6",
        "202502": "9a38713e-6c23-4c71-bc96-e2ff8961a412", "202503": "0787caf6-c637-4f2d-baeb-bb4b52b92486",
        "202504": "eb8e85bc-77b8-46e7-8d47-8ba87077a1b4", "202505": "1942753b-6126-4287-ac7d-b5215d271921",
        "202506": "86805130-1184-4703-8c35-db1a1df2f548", "202507": "bb086a1e-b9b1-4be0-afec-d5bc38641eb8",
        "202508": "8307758d-0dac-49e5-902b-f5892dbc7b4d", "202509": "ab0dae4c-603e-4747-b655-feccbeef212f",
        "202510": "f7e669fd-c747-4447-a201-bba4fda65c5f", "202511": "c8d2d973-a96f-4f0e-92cc-df55a3ddd686",
        "202512": "0c983c09-0a50-4c72-adee-f55b31e029a6", "202601": "8bacfe1a-4270-4b3d-9347-e26e93771bda",
        "202602": "7d4fe470-583b-4267-aa34-fb0c59815173", "202603": "f455e751-c6e5-4f36-8f98-d382777fcb74",
        "202604": "c11e9dd2-70ff-4536-9985-c2303cbfe139", "202605": "b48544c9-6bde-4dbe-b5cb-f876b9944da8",
        "202606": "a801d1da-69b8-42db-b277-d18a4c1d3a17", "202607": "ba5ccde7-6417-41e7-9364-faddb188d213",
        "202608": "28f5faae-4c32-4a9a-a986-c415e43a5657", "202609": "7ad875e4-98e6-4b22-9e74-acd88a2ec798",
        "202610": "b3e15895-8a31-49d6-b93c-f2dd50da54c4",
    }
    # 2026-10 실측: 이 표가 7월에서 멈춰 출국 통계가 4개월째 갱신되지 않았다 → 공개 OpenAPI 명세에서 새 달 주소를 찾는다.
    return _moj_uuid_index().get(yyyymm) or uuid_map.get(yyyymm)


MOJ_OAS_URL = "https://infuser.odcloud.kr/oas/docs?namespace=15099985/v1"
_MOJ_INDEX = None


def _moj_uuid_index(opener=None):
    """공공데이터포털이 공개하는 데이터셋 명세(paths)에서 '…월별 출입국자 현황_YYYYMMDD' → uddi UUID 표를 만든다.

    키 없이 열리는 공개 문서다. 실패하면 빈 표를 돌려 위의 고정 표로 대체한다(한 번만 조회).
    """
    global _MOJ_INDEX
    if _MOJ_INDEX is not None and opener is None:
        return _MOJ_INDEX
    index = {}
    try:
        with (opener or urllib.request.urlopen)(MOJ_OAS_URL, timeout=20) as r:
            spec = json.loads(r.read().decode("utf-8"))
        for path, ops in (spec.get("paths") or {}).items():
            m_uuid = re.search(r"uddi:([0-9a-f-]{36})", path)
            summary = str(((ops or {}).get("get") or {}).get("summary") or "")
            m_date = re.search(r"_(20\d{2})(\d{2})\d{2}\s*$", summary)
            if m_uuid and m_date and "월별 출입국자" in summary:
                index[m_date.group(1) + m_date.group(2)] = m_uuid.group(1)
    except Exception:
        index = {}
    if opener is None:
        _MOJ_INDEX = index
    return index

def fetch_exit_entry_stats():
    """법무부 출입국심사월별 통계(data.go.kr).

    해외여행보험·해외장기체류보험의 수요를 파악하기 위해 월별 출국자 통계를 수집한다.
    - 출국 국민(국민외국인구분=국민, 출입국구분=출국) → 해외여행보험 수요
    - 입국 외국인(국민외국인구분=외국인, 출입국구분=입국) → 외래관광 증가 신호

    API: data.go.kr의 월별 엔드포인트 (각 월별 고유 UUID 사용)
    응답: {page, perPage, totalCount, data: [{년, 월, 국민외국인구분, 출입국구분, 출입국자수}, ...]}
    """
    if not MOJ_EXIT_API_KEY:
        return {
            "outbound_count": None,
            "error": "MOJ_EXIT_API_KEY 없음",
            "source": "moj-exit-api",
            "note": "GitHub Secrets에서 MOJ_EXIT_API_KEY 설정 필요 (data.go.kr 마이페이지 > 인증키)",
        }

    # 월별 파일(uddi)에는 과거 여러 달의 행이 누적으로 들어 있다. 예전 코드는 연·월 구분 없이 모두 더해
    # 월 출국자 수가 1억 명대(약 45개월 누적)로 찍혔다 → 행의 년·월로 묶어 월별 값을 만든다.
    # 가장 최근 파일 하나로 6개월 시계열을 만들고, 그 달 파일이 없으면(미공표·UUID 미등록) 한 달씩 거슬러 올라간다.
    current_month = datetime.date.today().strftime("%Y%m")
    candidates = [m for m in (_subtract_months(current_month, i) for i in range(1, 7)) if m]
    all_errors, series, file_month = [], {}, None
    for month in candidates:
        uuid = _get_moj_uuid(month)
        if not uuid:
            all_errors.append(f"{month}: UUID 미등록")
            continue
        endpoint = f"https://api.odcloud.kr/api/15099985/v1/uddi:{uuid}"
        rows, page, failed = [], 1, None
        while page <= 30:   # 누적 파일은 행이 많다 — totalCount까지 페이지를 넘겨 최근 달이 잘리지 않게
            url = endpoint + "?" + urllib.parse.urlencode({"serviceKey": MOJ_EXIT_API_KEY, "page": page, "perPage": 1000}, safe="%")
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    payload = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                failed = f"{month}: HTTP {e.code}"
                break
            except Exception as e:
                failed = f"{month}: {str(e)[:60]}"
                break
            chunk = payload.get("data") or []
            rows += [chunk] if isinstance(chunk, dict) else chunk
            total = int(payload.get("totalCount") or payload.get("matchCount") or 0)
            if not chunk or len(rows) >= total:
                break
            page += 1
        if failed and not rows:
            all_errors.append(failed)
            continue
        series = moj_series_from_rows(rows)
        if series:
            file_month = month
            break
        all_errors.append(f"{month}: 행 없음")

    if not series:
        return {
            "outbound_count": None,
            "error": "출입국 통계 응답 파싱 실패",
            "source": "moj-exit-api",
            "debug": " | ".join(all_errors[-3:]) if all_errors else "No data",
        }

    months = sorted(series)[-6:]
    latest_month = months[-1]
    trend_series = [{"period": m, "count": series[m]["outbound_korean"]} for m in months]
    return {
        "outbound_count": series[latest_month]["outbound_korean"],
        "inbound_foreign": series[latest_month]["inbound_foreign"],
        "period": latest_month,
        "source": "moj-exit-api",
        "basis": "법무부 출입국심사 월별 통계",
        "file_month": file_month,
        "trend": _calculate_trend(trend_series),
        "series": [{"period": m, "outbound_korean": series[m]["outbound_korean"]} for m in months],
    }


def moj_series_from_rows(rows):
    """출입국심사 행 → {YYYYMM: {outbound_korean, inbound_foreign}}. 행의 년·월로 묶는다(누적 파일 대응)."""
    series = {}
    for record in rows or []:
        if not isinstance(record, dict):
            continue
        year = str(record.get("년") or "").strip()
        month = str(record.get("월") or "").strip()
        nationality = record.get("국민외국인구분") or record.get("국민 외국인 구분", "")
        direction = record.get("출입국구분") or record.get("출입국 구분", "")
        count = _coerce_float(record.get("출입국자수") or record.get("출입국자 수"))
        if not (re.fullmatch(r"\d{4}", year) and re.fullmatch(r"\d{1,2}", month) and count):
            continue
        key = f"{year}{int(month):02d}"
        row = series.setdefault(key, {"outbound_korean": 0, "inbound_foreign": 0})
        if nationality == "국민" and direction == "출국":
            row["outbound_korean"] += int(count)
        elif nationality == "외국인" and direction == "입국":
            row["inbound_foreign"] += int(count)
    return {k: v for k, v in series.items() if v["outbound_korean"] or v["inbound_foreign"]}

def fetch_tour_exit():
    """출입국관광통계 통합 진입점. 법무부 API 우선 사용, 없으면 기존 TOUR_API_URL 폴백."""
    # 법무부 출입국심사 API 우선 시도
    if MOJ_EXIT_API_KEY:
        return fetch_exit_entry_stats()

    # 폴백: 기존 TOUR_API_URL 기반 API (유지보수용)
    if not (TOUR_API_URL and TOUR_API_KEY):
        return {
            "outbound_count": None,
            "error": "MOJ_EXIT_API_KEY / TOUR_API_URL 모두 없음",
            "source": "tourism-api",
            "note": "GitHub Secrets에서 MOJ_EXIT_API_KEY 추가 필요",
        }

    params = {
        "serviceKey": TOUR_API_KEY,
        "pageNo": TOUR_API_PAGE_NO or "1",
        "numOfRows": TOUR_API_NUM_OF_ROWS or "10",
    }
    if TOUR_API_START_DT:
        params["startDt"] = TOUR_API_START_DT
    if TOUR_API_END_DT:
        params["endDt"] = TOUR_API_END_DT
    if TOUR_API_FORMAT == "json":
        params.setdefault("type", "json")
        params.setdefault("dataType", "JSON")

    q = urllib.parse.urlencode(params, safe="%")
    url = TOUR_API_URL + ("&" if "?" in TOUR_API_URL else "?") + q
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            raw = r.read()
            text = raw.decode("utf-8", errors="ignore").strip()

        if text.startswith("{") or text.startswith("["):
            payload = json.loads(text)
        else:
            try:
                root = ET.fromstring(text)
                payload = {elem.tag: elem.text for elem in root.iter() if elem.text}
            except Exception:
                payload = {"raw": text[:2000]}

        count = _find_first_number(payload)
        series = _extract_tour_series(payload) if isinstance(payload, (dict, list)) else []

        if count is None:
            return {
                "outbound_count": None,
                "error": "관광 API 응답에서 수치 파싱 실패",
                "source": "tourism-api",
                "raw_hint": str(payload)[:260],
                "series": series,
            }

        trend = _calculate_trend(series) if series else {}
        return {
            "outbound_count": round(count, 1) if isinstance(count, float) else count,
            "source": "tourism-api",
            "period": TOUR_API_END_DT or TODAY,
            "basis": "출입국관광통계 API",
            "trend": trend,
            "series": series[-12:] if series else [],
        }
    except urllib.error.HTTPError as e:
        return {"outbound_count": None, "error": f"HTTP {e.code}", "source": "tourism-api", "note": "API 응답 오류. TOUR_API_URL 연결성 확인 필요"}
    except Exception as e:
        return {"outbound_count": None, "error": str(e)[:140], "source": "tourism-api"}

def _looks_like_number(s):
    if s is None:
        return False
    text = str(s).strip().replace(",", "")
    if not text:
        return False
    try:
        float(text)
        return True
    except Exception:
        return False

def _month_int(ym):
    text = str(ym or "").strip()
    if len(text) >= 6 and text[:6].isdigit():
        return text[:6]
    return ""

def _subtract_months(yyyymm_str, months):
    """YYYYMM 형식의 월에서 N개월 뺀다."""
    if not yyyymm_str or len(str(yyyymm_str)) < 6:
        return None
    try:
        year = int(str(yyyymm_str)[:4])
        month = int(str(yyyymm_str)[4:6])
        total_months = year * 12 + month - months
        if total_months < 1:
            return None
        new_year = (total_months - 1) // 12
        new_month = (total_months - 1) % 12 + 1
        return f"{new_year:04d}{new_month:02d}"
    except (ValueError, IndexError):
        return None

def _extract_molit_count(payload):
    """stat.molit 공통 응답에서 카운트성 숫자를 가능한 한 보수적으로 추출한다."""
    candidates = []

    def walk(node, key_hint=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k))
        elif isinstance(node, list):
            for item in node:
                walk(item, key_hint)
        else:
            if not _looks_like_number(node):
                return
            key = key_hint.lower()
            val = str(node).strip().replace(",", "")
            # 날짜/시계열 값은 제외, 카운트처럼 보이는 필드만 수집
            if any(tok in key for tok in ("date", "dt", "ym", "year", "month", "ymd", "time", "period")):
                return
            if key in ("status_code",):
                return
            candidates.append(float(val))

    walk(payload)
    if not candidates:
        return None
    # 보통 표 내부의 카운트는 숫자 필드 중 가장 의미 있는 값이므로 마지막/최대보다
    # 전체 범위를 놓치지 않도록 첫 번째 큰 숫자 후보를 채택한다.
    candidates.sort(reverse=True)
    return candidates[0]

def _extract_molit_regions(payload):
    """시도별 자동차 신규등록 데이터 추출. 응답에서 지역명·등록대수 쌍을 찾는다."""
    regions = {}
    region_tokens = ("지역", "지명", "시도", "광역시", "도", "province", "region", "area", "sido")
    count_tokens = ("count", "cnt", "total", "regist", "register", "newreg", "value", "num")

    def walk(node, path=""):
        if isinstance(node, dict):
            # 현재 노드에서 지역명·개수 쌍 찾기
            region_val = None
            count_val = None

            for key, value in node.items():
                normalized_key = re.sub(r"[^a-z0-9]", "", str(key).lower())
                if any(tok in normalized_key for tok in region_tokens):
                    region_val = str(value).strip() if value else None
                if any(tok in normalized_key for tok in count_tokens):
                    if not any(skip in normalized_key for skip in ("code", "date", "month", "year", "period", "ym")):
                        count_val = _coerce_float(value)

            if region_val and count_val is not None and region_val and len(region_val) <= 20:
                # 지역명 정규화 (동일 지역의 다양한 표기 통합)
                normalized_region = region_val.replace(" ", "").replace("시", "").replace("도", "").strip()
                if normalized_region:
                    regions[region_val] = count_val

            # 재귀 탐색
            for value in node.values():
                walk(value, f"{path}/{key}" if key else path)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{path}[{i}]")

    walk(payload)
    return regions if regions else {}

def _extract_molit_series(payload):
    """월별 응답 행에서 기간·등록대수를 함께 찾는다(필드명은 기관별 변형 허용)."""
    rows = []
    period_tokens = ("ym", "yyyymm", "registym", "month", "date", "period", "stdde")
    count_tokens = ("count", "cnt", "total", "regist", "register", "newreg", "value", "num")

    def period_value(node):
        if not isinstance(node, dict):
            return ""
        for key, value in node.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if any(token in normalized for token in period_tokens):
                text = str(value or "").strip()
                digits = re.sub(r"[^0-9]", "", text)
                if len(digits) >= 6:
                    return digits[:8] if len(digits) >= 8 else digits[:6]
        return ""

    def count_value(node):
        if not isinstance(node, dict):
            return None
        candidates = []
        for key, value in node.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if not any(token in normalized for token in count_tokens):
                continue
            if any(token in normalized for token in ("code", "date", "month", "year", "period", "page", "size", "ym", "yyyymm", "registym", "stdde")):
                continue
            number = _coerce_float(value)
            if number is not None:
                candidates.append(number)
        return max(candidates) if candidates else None

    def walk(node):
        if isinstance(node, dict):
            period = period_value(node)
            count = count_value(node)
            if period and count is not None:
                rows.append({"period": period, "count": count})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    unique = {}
    for row in rows:
        unique[(row["period"], row["count"])] = row
    return sorted(unique.values(), key=lambda row: row["period"])

_TOTAL_WORDS = ("계", "합계", "총계", "전국", "소계")
# 2026-10 실측 오류: 합계 행·합계 열까지 더해 1억 674만 대(실제의 약 4배)로 표시됨 → 합계가 있으면 합계만 쓴다.
STOCK_SANE_MIN = 15_000_000   # 전국 누적 등록대수 정상 범위(2026년 약 2,600만 대)
STOCK_SANE_MAX = 40_000_000


def _molit_fetch_rest(payload, params, max_pages=6):
    """formList가 한 페이지(numOfRows)를 꽉 채우면 다음 페이지를 이어 받는다.

    2026-12 실측: 시군구 행(월 약 270행) × 6개월 = 1,600행 > 1,000행 → 잘린 합계가 1,500만 미만으로 떨어졌다.
    """
    data = payload.get("result_data") if isinstance(payload, dict) else None
    rows = data.get("formList") if isinstance(data, dict) else None
    try:
        size = int(params.get("numOfRows") or 0)
        page = int(params.get("pageNo") or 1)
    except ValueError:
        return payload
    if not isinstance(rows, list) or size <= 0:
        return payload
    last = rows
    while len(last) >= size and page < max_pages:
        page += 1
        url = CAR_NEWREG_API_URL + "?" + urllib.parse.urlencode({**params, "pageNo": str(page)}, safe="%")
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                nxt = json.loads(r.read().decode("utf-8", errors="ignore"))
        except Exception:  # noqa: BLE001 — 다음 페이지 실패는 합계 범위 검사가 걸러낸다
            break
        last = ((nxt or {}).get("result_data") or {}).get("formList") or []
        if not isinstance(last, list) or not last:
            break
        rows.extend(r for r in last if isinstance(r, dict))
    return payload


def _molit_form_stock(payload):
    """통계누리 '자동차등록대수현황' formList(행=시도×월[×세부], 열='차종>용도') → 월별 전국 등록대수(누적).

    2026-10~12 실측 오류 두 번: ① 합계 행·열까지 더해 4배(1억 674만), ② 시도별 소계 행을 '전국 합계'로 오인해
    마지막 시도 값만 남음(101만). 그래서
    - 행 값: '총계>계'처럼 차종 자리가 합계인 열이 있으면 그 열만, 없으면 차종별 '>계' 열의 합
    - 행 구분: 텍스트 열 값 경로(시도명·시군구 …). 전부 합계어면 전국, 일부면 소계(시도별), 없으면 최하위 행
    - 전국 행 > 시도 소계 합 > 최하위 행 합 순으로 쓴다(③ 2026-12: 시군구 행 × 6개월이 1,000행을 넘어 잘림 → 페이지 이어 받기)
    - 결과가 1,500만~4,000만 대를 벗어나면 버린다(오집계를 숫자로 보여 주지 않음)
    """
    data = payload.get("result_data") if isinstance(payload, dict) else None
    rows = data.get("formList") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return [], ""
    rows = [r for r in rows if isinstance(r, dict)]

    def row_total(row):
        cols = {str(k): _coerce_float(v) for k, v in row.items() if str(k).endswith(">계")}
        cols = {k: v for k, v in cols.items() if v is not None}
        grand = [v for k, v in cols.items() if k.split(">")[0].strip() in _TOTAL_WORDS]
        return grand[0] if grand else (sum(cols.values()) if cols else None)

    text_keys = {}
    for row in rows:
        for k, v in row.items():
            if k != "date" and isinstance(v, str) and v.strip() and _coerce_float(v) is None:
                text_keys.setdefault(k, set()).add(v.strip())
    # 텍스트 열(시도명·시군구·구분 …)의 값 경로로 행을 구분한다. 시군구 이름은 시도마다 겹치므로(중구·동구) 경로 전체를 쓴다.
    #  - 모든 값이 '계·합계·전국' → 전국 합계 행
    #  - 일부만 합계어 → 소계 행(예: 시도=서울·시군구=계). 같은 모양의 소계끼리 더한다(키가 가장 많은 모양 = 시도별)
    #  - 합계어 없음 → 최하위 행. 소계가 없을 때만 더한다
    levels = sorted(text_keys)

    by_month = {}
    for row in rows:
        period = re.sub(r"[^0-9]", "", str(row.get("date") or ""))[:6]
        value = row_total(row)
        if len(period) != 6 or value is None:
            continue
        path = tuple(str(row.get(k) or "").strip() for k in levels)
        flags = tuple(x in _TOTAL_WORDS for x in path)
        slot = by_month.setdefault(period, {"total": None, "sub": {}, "leaf": {}})
        if path and all(flags):
            slot["total"] = max(slot["total"] or 0, value)
        elif any(flags):
            shape = slot["sub"].setdefault(flags, {})
            key = tuple(x for x, f in zip(path, flags) if not f)
            shape[key] = max(shape.get(key, 0), value)
        else:
            slot["leaf"][path] = max(slot["leaf"].get(path, 0), value)
    series = []
    for period, slot in sorted(by_month.items()):
        if slot["total"] is not None:
            count = slot["total"]
        elif slot["sub"]:
            count = sum(max(slot["sub"].values(), key=len).values())
        else:
            count = sum(slot["leaf"].values())
        if STOCK_SANE_MIN <= count <= STOCK_SANE_MAX:
            series.append({"period": period, "count": int(count)})
    return series, str(data.get("formName") or "")


def _calculate_trend(series):
    """시계열 데이터로부터 성장률과 방향성을 계산한다.
    입력: [{"period": "202607", "count": 12000}, {"period": "202608", "count": 13200}, ...]
    출력: {"growth_3m": 8.3, "growth_6m": 12.5, "direction": "up", "strength": "strong"}
    """
    if not series or len(series) < 2:
        return {}

    counts = [float(row.get("count") or 0) for row in series]
    valid_counts = [c for c in counts if c > 0]

    if len(valid_counts) < 2:
        return {}

    result = {}

    # 3개월 성장률 (있으면)
    if len(valid_counts) >= 3:
        avg_3m = sum(valid_counts[-3:-1]) / 2 if len(valid_counts) >= 3 else valid_counts[-1]
        latest = valid_counts[-1]
        if avg_3m > 0:
            growth_3m = round((latest - avg_3m) / avg_3m * 100, 1)
            result["growth_3m"] = growth_3m

    # 6개월 성장률 (있으면)
    if len(valid_counts) >= 6:
        avg_6m = sum(valid_counts[-6:-1]) / 5
        latest = valid_counts[-1]
        if avg_6m > 0:
            growth_6m = round((latest - avg_6m) / avg_6m * 100, 1)
            result["growth_6m"] = growth_6m

    # 방향성: 최근 3개월 vs 그 전 3개월 비교
    if len(valid_counts) >= 6:
        recent_3m = sum(valid_counts[-3:]) / 3
        prev_3m = sum(valid_counts[-6:-3]) / 3
        if prev_3m > 0:
            direction_pct = (recent_3m - prev_3m) / prev_3m * 100
            if direction_pct > 3:
                result["direction"] = "up"
                result["strength"] = "strong" if direction_pct > 10 else "moderate"
            elif direction_pct < -3:
                result["direction"] = "down"
                result["strength"] = "strong" if direction_pct < -10 else "moderate"
            else:
                result["direction"] = "flat"
                result["strength"] = "stable"
    elif len(valid_counts) >= 2:
        # 2개월 데이터로도 방향성만 파악
        if valid_counts[-1] > valid_counts[-2]:
            result["direction"] = "up"
        elif valid_counts[-1] < valid_counts[-2]:
            result["direction"] = "down"
        else:
            result["direction"] = "flat"

    return result

def _extract_status(payload):
    if not isinstance(payload, dict):
        return None, None
    status = payload.get("status_code") or payload.get("statusCode")
    message = payload.get("message") or payload.get("msg") or payload.get("errorMessage")
    if status or message:
        return str(status).strip() if status is not None else None, str(message).strip() if message is not None else None
    # XML 단일 레벨 dict가 아닐 때도 재귀적으로 한 번 더 찾는다.
    for v in payload.values():
        if isinstance(v, dict):
            s, m = _extract_status(v)
            if s or m:
                return s, m
    return None, None

def _is_data_go_url(url):
    host = urllib.parse.urlparse(str(url or "")).netloc.lower()
    return host.endswith("data.go.kr") or host.endswith("data.go.kr:443") or host.endswith("data.go.kr:80")

def _extra_params(raw):
    """서비스별 파라미터를 Secret(JSON)으로 받되 키·값을 평탄화한다."""
    if not raw:
        return {}, None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}, "CAR_NEWREG_EXTRA_PARAMS는 JSON 객체여야 합니다"
    if not isinstance(value, dict):
        return {}, "CAR_NEWREG_EXTRA_PARAMS는 JSON 객체여야 합니다"
    out = {}
    for key, item in value.items():
        key = str(key).strip()
        if not key or item is None:
            continue
        if isinstance(item, (dict, list)):
            return {}, "CAR_NEWREG_EXTRA_PARAMS의 값은 문자열·숫자만 허용합니다"
        out[key] = str(item)
    return out, None

def fetch_car_newreg():
    """한국교통안전공단_자동차종합정보 신규등록정보 서비스.

    승인된 통계누리 API를 바로 붙여서 운전자보험 수요 분석용 신호로 사용한다.
    전체 등록대수/누적 통계는 나중에 같은 패턴으로 추가 가능하도록 구조를 맞춘다.
    """
    if not (CAR_NEWREG_API_URL and CAR_NEWREG_KEY):
        return {
            "count": None,
            "period": None,
            "mom": None,
            "source": "stat.molit",
            "error": "CAR_NEWREG_API_URL/CAR_NEWREG_KEY 필요",
        }

    data_go = _is_data_go_url(CAR_NEWREG_API_URL)
    if not data_go and not (CAR_NEWREG_FORM_ID and CAR_NEWREG_STYLE_NUM):
        return {
            "count": None,
            "period": None,
            "mom": None,
            "source": "stat.molit",
            "error": "통계누리 URL은 CAR_NEWREG_FORM_ID/CAR_NEWREG_STYLE_NUM 필요 (data.go.kr REST URL은 두 값 불필요)",
        }

    params = {
        ("serviceKey" if data_go else "key"): CAR_NEWREG_KEY,
        "pageNo": CAR_NEWREG_PAGE_NO,
        "numOfRows": CAR_NEWREG_NUM_OF_ROWS,
    }
    if not data_go:
        params.update({"form_id": CAR_NEWREG_FORM_ID, "style_num": CAR_NEWREG_STYLE_NUM})
    else:
        params["dataType"] = "JSON"
    extras, extra_error = _extra_params(CAR_NEWREG_EXTRA_PARAMS)
    if extra_error:
        return {"count": None, "period": None, "mom": None, "source": "stat.molit" if not data_go else "data.go.kr", "error": extra_error}
    params.update(extras)
    # 통계누리는 start_dt/end_dt 필수, data.go.kr은 서비스별로 필드명이 다름
    current_month = datetime.date.today().strftime("%Y%m")
    if CAR_NEWREG_START_DT and CAR_NEWREG_END_DT:
        start_dt = CAR_NEWREG_START_DT
        end_dt = CAR_NEWREG_END_DT
    elif not data_go:
        # 통계누리: 데이터 지연(보통 1-2개월) 고려해서 자동 계산
        # 최신 가용 월 = 현월 - 2개월
        latest_month = _subtract_months(current_month, 2)
        if latest_month:
            start_dt = _subtract_months(latest_month, 5)  # 6개월 데이터
            end_dt = latest_month
        else:
            start_dt = ""
            end_dt = ""
    else:
        # data.go.kr: 필드명이 서비스별로 다르므로 미설정
        start_dt = ""
        end_dt = ""
    if start_dt:
        params["startDt" if data_go else "start_dt"] = start_dt
    if end_dt:
        params["endDt" if data_go else "end_dt"] = end_dt
    url = CAR_NEWREG_API_URL + "?" + urllib.parse.urlencode(params, safe="%")
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            raw = r.read()
            text = raw.decode("utf-8", errors="ignore").strip()
        if text.startswith("{") or text.startswith("["):
            payload = json.loads(text)
        else:
            try:
                root = ET.fromstring(text)
                payload = {elem.tag: elem.text for elem in root.iter() if elem.text}
            except Exception:
                payload = {"raw": text[:2000]}
        if not data_go:
            _molit_fetch_rest(payload, params)
        status, message = _extract_status(payload)
        stock_series, form_name = ([], "") if data_go else _molit_form_stock(payload)
        if form_name and not stock_series:
            # 등록대수 표는 받았지만 전국 합계가 정상 범위를 벗어남 → 엉뚱한 숫자를 신호로 쓰지 않는다
            return {"count": None, "period": end_dt or TODAY, "mom": None, "kind": "stock", "source": "stat.molit",
                    "error": f"자동차 등록대수 집계 이상(전국 합계가 {STOCK_SANE_MIN // 10000:,}만~{STOCK_SANE_MAX // 10000:,}만 대 밖) — 응답 구조 확인 필요",
                    "status_code": status, "message": message, "raw_hint": str(payload)[:600],
                    "request": {"protocol": "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt}}
        series = stock_series or _extract_molit_series(payload)
        latest = series[-1] if series else None
        # 월별 표(series)를 못 찾으면 응답의 '숫자처럼 보이는 첫 값'으로 메우지 않는다.
        # (2026-09 실측: 이 추측값 6,777,673이 매번 같은 값으로 '신규등록 대수'처럼 표시됐다)
        # 단, 한 달만 요청한 경우(시작월=종료월)의 합계 값은 그 달의 값으로 볼 수 있어 허용한다.
        single_period = bool(start_dt) and start_dt == end_dt
        count = latest["count"] if latest else (_extract_molit_count(payload) if single_period else None)
        period = latest["period"] if latest else (end_dt or TODAY)
        mom = None
        if len(series) >= 2 and series[-2]["count"]:
            mom = round((series[-1]["count"] - series[-2]["count"]) / series[-2]["count"] * 100, 2)
        trend = _calculate_trend(series) if series else {}
        if stock_series and count is not None:
            # 등록대수(누적) 표는 신규등록이 아니다 — 전월 대비 증감(순증)을 함께 남기고 그대로 표시한다.
            net = series[-1]["count"] - series[-2]["count"] if len(series) >= 2 else None
            return {
                "count": count,
                "period": period,
                "mom": mom,
                "net_change": net,
                "kind": "stock",
                "trend": {},
                "source": "stat.molit",
                "basis": f"{form_name or '자동차등록대수현황'}(누적·시도 합계)",
                "status_code": status,
                "message": message,
                "request": {"protocol": "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt},
                "series": series[-24:],
            }
        if count is None:
            return {
                "count": None,
                "period": period,
                "mom": mom,
                "trend": trend,
                "source": "data.go.kr" if data_go else "stat.molit",
                "error": "신규등록정보 응답에서 월별 신규등록 수를 찾지 못함(raw_hint로 응답 구조 확인)",
                "status_code": status,
                "message": message,
                "request": {"protocol": "data.go.kr" if data_go else "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt},
                "series": series[-24:],
                "raw_hint": str(payload)[:260],
            }
        return {
            "count": round(count, 1) if isinstance(count, float) else count,
            "period": period,
            "mom": mom,
            "trend": trend,
            "source": "data.go.kr" if data_go else "stat.molit",
            "basis": "신규등록정보 서비스",
            "status_code": status,
            "message": message,
            "request": {"protocol": "data.go.kr" if data_go else "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt},
            "series": series[-24:],
        }
    except urllib.error.HTTPError as e:
        return {"count": None, "period": end_dt or TODAY, "mom": None, "source": "data.go.kr" if data_go else "stat.molit", "error": f"HTTP {e.code}", "request": {"protocol": "data.go.kr" if data_go else "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt}}
    except Exception as e:
        return {"count": None, "period": end_dt or TODAY, "mom": None, "source": "data.go.kr" if data_go else "stat.molit", "error": str(e)[:140], "request": {"protocol": "data.go.kr" if data_go else "stat.molit", "form_id": CAR_NEWREG_FORM_ID or None, "style_num": CAR_NEWREG_STYLE_NUM or None, "start_dt": start_dt, "end_dt": end_dt}}

def build_triggers(weather, travel, exit_tour=None, newreg=None):
    """상품별 실시간 수요 신호 레벨 산출(정성 규칙). 여러 특보가 동시 발효면 사유를 누적."""
    w = set(weather.get("active", []))
    trg = {}
    # 주택화재: 특보별 위험을 누적(호우·태풍=누수/침수, 한파·대설=동파/난방화재, 건조=발화/산불, 폭염=전기과부하 화재)
    hrmf = []
    if {"호우", "태풍"} & w: hrmf.append("호우·태풍 → 누수·침수·풍수재")
    if {"한파", "대설"} & w: hrmf.append("한파·대설 → 동파·난방화재")
    if "건조" in w:          hrmf.append("건조 특보 → 전선·콘센트 발화·산불 위험")
    if "폭염" in w:          hrmf.append("폭염 → 전기과부하·에어컨 화재")
    if hrmf:
        trg["hrmf"] = {"level": "high", "note": "기상특보 발효 → " + " / ".join(hrmf) + " 담보 수요", "kinds": sorted(w & {"호우","태풍","한파","대설","건조","폭염"})}
    # 운전자: 대설·강풍·한파(빙판·사고)
    if {"대설", "강풍", "한파"} & w:
        trg["driver"] = {"level": "high", "note": "대설·강풍·한파 특보 → 빙판·사고 위험·운전자보험 관심↑", "kinds": sorted(w & {"대설","강풍","한파"})}
    # 해외여행: '여행자보험' 검색수요가 평균 대비 상승(성수기)하면 high
    lr, avg = travel.get("overseas_ratio"), travel.get("avg") or 0
    if lr is not None and avg and (lr >= avg * 1.15 or lr >= 75):
        trg["overseas"] = {"level": "high", "note": f"‘여행자보험’ 검색수요 상승({travel.get('period','')} 지수 {lr}/평균 {avg}) → 성수기 해외여행보험 대응"}
    # 출국 국민 수는 매달 수백만 명이라 '있다/없다'가 아니라 증가세(3개월 +3% 이상)일 때만 신호로 본다.
    if exit_tour and exit_tour.get("outbound_count") is not None:
        count = exit_tour.get("outbound_count")
        g3 = (exit_tour.get("trend") or {}).get("growth_3m")
        if isinstance(count, (int, float)) and isinstance(g3, (int, float)) and g3 >= 3:
            trg["overseas"] = {
                "level": "high",
                "note": f"출국 국민 {count / 10000:,.0f}만 명({exit_tour.get('period','')} · 3개월 +{g3}%) → 해외여행보험 출국수요 대응",
                "basis": exit_tour.get("basis", "출입국관광통계 API"),
            }
    if newreg and newreg.get("count") is not None and newreg.get("kind") == "stock":
        net = newreg.get("net_change")
        net_str = f" · 전월 대비 {net:+,}대" if isinstance(net, int) else ""
        note = f"자동차 등록대수(누적, {newreg.get('period','')}) {newreg['count']:,}대{net_str} → 운전자보험 잠재 수요 참고"
        if "driver" in trg and isinstance(trg["driver"], dict):
            prev = str(trg["driver"].get("note") or "").strip()
            trg["driver"]["note"] = prev + (" / " if prev else "") + note
            basis = trg["driver"].setdefault("basis", [])
            if not isinstance(basis, list):
                trg["driver"]["basis"] = basis = [str(basis)]
            basis.append(newreg.get("basis"))
        else:
            trg["driver"] = {"level": "medium", "note": note, "basis": [newreg.get("basis")]}
    elif newreg and newreg.get("count") is not None:
        count = newreg.get("count")
        if isinstance(count, (int, float)) and count >= 1000:
            trend = newreg.get("trend", {})
            trend_str = ""
            if trend.get("direction") == "up":
                trend_strength = "📈 강한" if trend.get("strength") == "strong" else "📈 완만한"
                trend_str = f" / {trend_strength} 상승세"
                if trend.get("growth_6m") is not None:
                    trend_str += f"(6개월 +{trend['growth_6m']}%)"
            elif trend.get("direction") == "down":
                trend_strength = "📉 급락" if trend.get("strength") == "strong" else "📉 하락"
                trend_str = f" / {trend_strength}"

            # 시도별 상위 지역 정보 추가
            region_str = ""
            by_region = newreg.get("by_region", {})
            if by_region:
                top_regions = sorted(by_region.items(), key=lambda x: x[1].get("count", 0), reverse=True)[:3]
                region_notes = [f"{region} +{data.get('ratio', 0)}%" for region, data in top_regions]
                region_str = f" · 지역: {' / '.join(region_notes)}"

            note = f"자동차 신규등록({newreg.get('period','')}) {count}대{trend_str}{region_str} → 운전자보험 수요 점검"
            if "driver" in trg and isinstance(trg["driver"], dict):
                prev = str(trg["driver"].get("note") or "").strip()
                trg["driver"]["note"] = prev + (" / " if prev else "") + note
                trg["driver"].setdefault("basis", [])
                if not isinstance(trg["driver"]["basis"], list):
                    trg["driver"]["basis"] = [str(trg["driver"]["basis"])]
                trg["driver"]["basis"].append(newreg.get("basis", "신규등록정보 서비스"))
            else:
                trg["driver"] = {
                    "level": "high",
                    "note": note,
                    "basis": [newreg.get("basis", "신규등록정보 서비스")],
                }
    elif newreg and newreg.get("error"):
        # timeout 에러는 트리거 생성 안함 (signals.json에는 유지, 대시보드에서 파악)
        error = newreg.get("error", "").lower()
        if not any(x in error for x in ["timeout", "timed out", "connection", "읽기 초과"]):
            trg["driver_newreg_issue"] = {
                "level": "medium",
                "note": f"자동차 신규등록 API 확인 필요: {newreg.get('error')}",
                "basis": newreg.get("request") or {},
            }
    return trg

def sample():
    weather = {"active": ["호우", "폭염"]}
    travel = {"overseas_ratio": 88.0, "period": "2026-07-23", "avg": 61.0, "peak": 100.0, "basis": "최근 7일 평균 vs 90일"}
    exit_tour = {
        "outbound_count": 128400,
        "inbound_foreign": 215700,
        "period": "202607",
        "basis": "법무부 출입국심사 월별 통계",
        "trend": {"direction": "up", "strength": "moderate", "growth_6m": 8.5},
        "series": [
            {"period": "202602", "outbound_korean": 95200},
            {"period": "202603", "outbound_korean": 98100},
            {"period": "202604", "outbound_korean": 102300},
            {"period": "202605", "outbound_korean": 110500},
            {"period": "202606", "outbound_korean": 115200},
            {"period": "202607", "outbound_korean": 128400},
        ],
        "source": "moj-exit-api",
    }
    newreg = {
        "count": 17422,
        "period": "2026-07",
        "mom": 5.3,
        "basis": "신규등록정보 서비스",
        "trend": {"direction": "up", "strength": "strong", "growth_6m": 12.8, "growth_3m": 9.2},
        "by_region": {
            "경기": {"count": 3200, "ratio": 18.4},
            "서울": {"count": 2100, "ratio": 12.1},
            "부산": {"count": 1500, "ratio": 8.6},
            "인천": {"count": 1200, "ratio": 6.9},
            "대구": {"count": 1050, "ratio": 6.0},
        },
        "series": [
            {"period": "202601", "count": 14200},
            {"period": "202602", "count": 14800},
            {"period": "202603", "count": 15100},
            {"period": "202604", "count": 15900},
            {"period": "202605", "count": 16500},
            {"period": "202606", "count": 16550},
            {"period": "202607", "count": 17422},
        ],
        "source": "stat.molit",
    }
    return {"asof": TODAY, "source": "sample", "weather": weather, "travel": travel, "exit_tour": exit_tour, "newreg": newreg,
            "triggers": build_triggers(weather, travel, exit_tour, newreg)}

def main():
    if "--sample" in sys.argv or not KEY:
        data = sample()
        if not KEY and "--sample" not in sys.argv:
            data["note"] = "DATA_GO_KR_KEY 미설정 → 샘플. Actions/로컬에서 키 설정 시 실데이터."
    else:
        weather, travel, exit_tour, newreg = fetch_weather(), fetch_travel(), fetch_tour_exit(), fetch_car_newreg()
        data = {"asof": TODAY, "source": "data.go.kr", "weather": weather, "travel": travel, "exit_tour": exit_tour, "newreg": newreg,
                "triggers": build_triggers(weather, travel, exit_tour, newreg)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    atomic_json_write(OUT, data)
    print(f"✔ data/signals.json ({data['source']}) · 트리거 {len(data['triggers'])}개 · 특보 {data['weather'].get('active')}")

if __name__ == "__main__":
    main()
