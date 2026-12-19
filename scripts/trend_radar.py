#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""업계 트렌드 레이더 — 신규 담보·상품 이슈를 '뉴스 발견 → 검색 확인 → 검색량 계량 → 상품·담보 매핑'으로 조기 감지.

배경: '산후조리원 특약'은 10월 말 검색이 0→첫 상승(10-26 주), 11월 말 정점이었지만 정적 시즌표에 없어 늦게 알았다.
      출시·배타적사용권·신담보 기사는 그보다 앞서 나온다 → 기사에서 담보 후보어를 뽑고, 데이터랩 주간 지수로 확인한다.

단계
  1) 발견  : 네이버 뉴스 검색(출시·배타적사용권·신담보·특약 신설 패턴 + 상품별 '특약' 질의)에서
             'OO 특약/담보/보장' 꼴 후보어 추출 → 일자별 기사 수를 data/trends/radar-history.json 에 누적
  2) 확인  : 상위 후보마다 데이터랩 주간 검색지수(후보어+보험/특약/보장) — 직전 8주 기준선 대비 '신규 부상'·'급등'·'상승'
  3) 계량  : 검색광고 keywordstool 월간 검색량·연관 키워드(NAVER_AD_* 있을 때만)
  4) 매핑  : 기사 동시출현으로 상품(13종) 추정, 후보어가 기존 담보명이면 담보까지 연결
  5) 출력  : data/trends/radar.json (대시보드·event_engine '트렌드' 이벤트) · 신규 고신뢰 이슈 텔레그램(옵트인)

환경변수
  NAVER_CLIENT_ID/SECRET     (필수: 뉴스·데이터랩)
  NAVER_AD_API_KEY/SECRET/CUSTOMER (선택: 검색량)
  TELEGRAM_BOT_TOKEN · TREND_TELEGRAM_CHAT_IDS 또는 TELEGRAM_CHAT_IDS/TELEGRAM_CHAT_ID
  TREND_ALERT_SEND=1         (발송 옵트인 — 기본 dry-run)
공개 기사 제목·요약·링크만 다룬다(개인정보·내부자료 없음).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coverage_terms  # noqa: E402
from telegram_utils import split_html_message  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KST = dt.timezone(dt.timedelta(hours=9))
OUT_REL = "data/trends/radar.json"
HIST_REL = "data/trends/radar-history.json"
HUB = "imsplendid8.github.io/CM-CMO"

# 1) 발견 질의 — 신상품·신담보가 처음 보도되는 표현
DISCOVERY_QUERIES = [
    "보험 신담보", "배타적사용권 보험", "배타적사용권 획득 특약", "손해보험 특약 출시",
    "보험 특약 신설", "보험 신상품 출시 보장", "업계 최초 보장 보험", "손보 신규 담보",
    "보험 보장 확대 출시", "다이렉트 보험 출시",
]
# 상품별 동시출현 힌트(매핑용) + 상품 질의어(첫 항목 + ' 특약')
PRODUCT_HINTS = {
    "driver": ["운전자보험", "운전자", "교통사고", "형사합의", "변호사선임"],
    "autoins": ["자동차보험", "자차", "車보험"],
    "hrmf": ["주택화재", "화재보험", "주택", "누수", "풍수재"],
    "golf": ["골프보험", "골프", "라운딩"],
    "holeinone": ["홀인원"],
    "cncr": ["암보험", "암진단", "항암", "암 치료"],
    "dntl": ["치아보험", "치아", "치과", "임플란트"],
    "woman": ["여성보험", "여성", "임신", "출산", "산후", "난임"],
    "birth": ["태아보험", "태아", "어린이보험", "신생아", "임신"],
    "overseas": ["여행자보험", "해외여행", "여행", "항공"],
    "overseaslong": ["유학생보험", "유학", "장기체류", "주재원"],
    "event": ["행사보험", "행사", "축제", "공연"],
    "chronic": ["유병자보험", "유병자", "간편심사", "간편보험"],
}
TRIGGER_RE = re.compile(r"출시|신설|배타적\s?사용권|독점|신담보|업계 최초|처음|첫 선|선보")
TERM_RE = re.compile(r"([가-힣A-Za-z]{2,10})\s?(?:특약|담보|보장)")
PARTICLE_RE = re.compile(r"(?<=.)(?:으로|까지|부터|에서|에게|의|을|를|은|는|에|도|만|와|과|로|및)$")
# 용언 활용형(필요한·가입한·않도록·하는 …)은 명사 후보가 아니다
VERBISH_RE = re.compile(r"(?:한|된|할|될|는|던|운|고|며|게|지|도록|하|해|되|않|있|없|겠|였|았|었|려|면|서|든|자|기|나|별|형|식|적|용)$")
BRANDS = ("한화", "삼성", "현대", "메리츠", "흥국", "롯데", "농협", "NH", "KB", "DB", "교보", "신한", "하나", "캐롯",
          "악사", "AXA", "처브", "라이나", "미래에셋", "동양", "푸본", "카카오", "MG", "ABL", "AIA", "메트라이프", "에이스")
STOP = set("""
보험 손해 손보 생명 생보 장기 보장성 신규 해당 이번 관련 새로운 다양한 각종 주요 기본 추가 특별 전용 최대 최초 업계
독점 배타적 사용권 상품 담보 특약 보장 확대 강화 신설 출시 가입 고객 소비자 보험사 회사 다이렉트 무해지 갱신형 비갱신형
종합 통합 플러스 맞춤 필수 핵심 기존 동일 모든 실질 실질적 등의 신담보 일부 별도 전체 기간 개인 가족 자녀 부모 연령 나이
한화 한화손보 한화손해보험 삼성 삼성화재 현대 현대해상 메리츠 메리츠화재 흥국 흥국화재 롯데 롯데손보 농협 교보 신한 하나
캐롯 악사 처브 라이나 미래에셋 동양 푸본 카카오페이 디비 DB KB 손해보험 생명보험 화재 해상 손보사 생보사 금융 금감원
치료비 지원금 억원 맞춘 다른 단위 출범 신계약 상품차별화 노후 자문 약물 심장 주택 어린 아이 만원 질환 단계 조항 방식 선임 비급여 검사비 할인 주계약 위험 안내 확장 조회 검사 원리금 적립 환급 납입 만기 해지 갱신 약관 혜택 서비스 가입자 범위 한도
금액 조건 기능 플랫폼 노후소득 소득 보험상품 상품군 라인업 진단 치료 수술 입원 통원 질병 상해 사망 후유장해 비용 지원
보험금 보험료 보험업 보험업계 지급 청구 심사 인수 판매 설계사 영업 시장 경쟁 출혈 과열 고액 소액 정액 실손 비례
최고 최저 평생 매년 매월 회당 연간 일당 정도 이상 이하 대비 위한 위해 통해 대한 따른 함께 보다 가장 크게 새롭게 다시
""".split())
CONFIRM_N = int(os.environ.get("RADAR_CONFIRM_N", "8"))
WEEKS = 20
MIN_ARTICLES = 1
REALERT_DAYS = 30
STATUS_ORDER = {"신규 부상": 0, "급등": 1, "상승": 2, "관찰": 3, "평탄": 4, "검색 없음": 5}


# ── HTTP (주입 가능: 테스트·로컬 백테스트) ─────────────────
def _naver_headers():
    return {"X-Naver-Client-Id": os.environ.get("NAVER_CLIENT_ID", ""),
            "X-Naver-Client-Secret": os.environ.get("NAVER_CLIENT_SECRET", "")}


def http_news(query, display=100):
    url = "https://openapi.naver.com/v1/search/news.json?" + urllib.parse.urlencode(
        {"query": query, "display": display, "sort": "date"})
    with urllib.request.urlopen(urllib.request.Request(url, headers=_naver_headers()), timeout=20) as r:
        return json.load(r)


def http_datalab(body):
    req = urllib.request.Request("https://openapi.naver.com/v1/datalab/search",
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={**_naver_headers(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def http_keywordstool(hint):
    key, sec, cus = (os.environ.get(k, "") for k in ("NAVER_AD_API_KEY", "NAVER_AD_SECRET", "NAVER_AD_CUSTOMER"))
    if not (key and sec and cus):
        return None
    path, ts = "/keywordstool", str(int(time.time() * 1000))
    sig = base64.b64encode(hmac.new(sec.encode(), f"{ts}.GET.{path}".encode(), hashlib.sha256).digest()).decode()
    q = urllib.parse.urlencode({"hintKeywords": hint, "showDetail": "1"})
    req = urllib.request.Request(f"https://api.searchad.naver.com{path}?{q}", headers={
        "X-Timestamp": ts, "X-API-KEY": key, "X-Customer": str(cus), "X-Signature": sig})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


# ── 1) 발견 ──────────────────────────────────────────────
def _strip(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _pubdate(s, fallback):
    try:
        return dt.datetime.strptime((s or "")[:25], "%a, %d %b %Y %H:%M:%S").date().isoformat()
    except ValueError:
        return fallback


def known_vocab(root=ROOT):
    """제품명·기존 담보명 — '신규' 판정에서 구분용(후보에서 빼지는 않는다: 기존 담보 급등도 신호)."""
    cfg = coverage_terms.load(root)
    known = set()
    for terms in list(cfg.get("terms", {}).values()) + list(cfg.get("phrases", {}).values()):
        known.update(t.replace(" ", "") for t in terms)
    return known


def normalize_term(raw):
    t = PARTICLE_RE.sub("", raw.strip())
    if (len(t) < 2 or t in STOP or t.endswith("보험") or re.fullmatch(r"[A-Za-z]+", t)
            or VERBISH_RE.search(t)):
        return ""
    return t


def extract_terms(text):
    """'산후조리원 특약', '임신지원금 보장' → ['산후조리원', '임신지원금'] (중복 제거, 등장 순)."""
    out = []
    for m in TERM_RE.finditer(text or ""):
        t = normalize_term(m.group(1))
        if t and t not in out:
            out.append(t)
    return out


def launch_articles(arts):
    """출시·신설·배타적사용권·신담보 류 기사만 — 일반 보험 기사의 상투어가 후보로 올라오지 않게."""
    return [a for a in arts if TRIGGER_RE.search(f"{a['t']} {a['d']}")]


def gather_articles(queries, today, fetch=http_news):
    seen, arts, errors = set(), [], []
    for q in queries:
        try:
            data = fetch(q)
        except Exception as e:  # noqa: BLE001 — 질의 하나 실패로 전체를 멈추지 않는다
            errors.append(f"news '{q}': {type(e).__name__}")
            continue
        for it in data.get("items", []):
            url = it.get("originallink") or it.get("link") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            arts.append({"t": _strip(it.get("title")), "d": _strip(it.get("description"))[:300],
                         "url": url, "src": urllib.parse.urlparse(url).netloc.replace("www.", ""),
                         "date": _pubdate(it.get("pubDate"), today.isoformat())})
    return arts, errors


def update_history(hist, arts, today, keep_days=120):
    """후보어별 일자별 기사 수(같은 날짜는 max로 병합 → 하루 여러 번 돌아도 멱등)."""
    terms = hist.setdefault("terms", {})
    per = defaultdict(Counter)
    for a in launch_articles(arts):
        for t in extract_terms(a["t"]):          # 후보는 헤드라인에서만(본문 상투어 배제)
            per[t][a["date"]] += 1
    for t, days in per.items():
        rec = terms.setdefault(t, {"first_seen": min(days), "days": {}})
        rec["first_seen"] = min(rec.get("first_seen") or min(days), min(days))
        for d, n in days.items():
            rec["days"][d] = max(rec["days"].get(d, 0), n)
    cutoff = (today - dt.timedelta(days=keep_days)).isoformat()
    for t in list(terms):
        terms[t]["days"] = {d: n for d, n in terms[t]["days"].items() if d >= cutoff}
        if not terms[t]["days"]:
            del terms[t]
    hist["updated"] = today.isoformat()
    return hist


def window_count(rec, today, start_days, end_days=0):
    lo = (today - dt.timedelta(days=start_days)).isoformat()
    hi = (today - dt.timedelta(days=end_days)).isoformat()
    return sum(n for d, n in rec.get("days", {}).items() if lo < d <= hi)


def score_candidates(hist, arts, today, known):
    """최근 14일 기사 수·출처 다양성·출시 트리거·신규성(첫 등장 30일 이내/직전 대비 증가)으로 점수."""
    by_term = defaultdict(list)
    for a in launch_articles(arts):
        for t in extract_terms(a["t"]):
            by_term[t].append(a)
    lo14 = (today - dt.timedelta(days=14)).isoformat()
    cands = []
    for t, rec in hist.get("terms", {}).items():
        n14 = window_count(rec, today, 14)
        if n14 < MIN_ARTICLES:
            continue
        prev = window_count(rec, today, 56, 14) / 3.0          # 직전 6주를 2주 단위 평균으로
        recent = [a for a in by_term.get(t, []) if a["date"] > lo14]
        srcs = len({a["src"] for a in recent})
        trig = sum(1 for a in recent if TRIGGER_RE.search(a["t"] + " " + a["d"]))
        fresh = rec.get("first_seen", "") >= (today - dt.timedelta(days=30)).isoformat()
        growth = n14 / (prev + 1.0)
        score = round(n14 + 1.5 * srcs + 2.0 * trig + (4 if fresh else 0) + 2.0 * min(growth, 5), 1)
        cands.append({"term": t, "channel": "뉴스", "query_kws": news_query_kws(t), "score": score, "articles_14d": n14, "sources": srcs, "triggers": trig,
                      "first_seen": rec.get("first_seen", ""), "known": t.replace(" ", "") in known,
                      "growth": round(growth, 2),
                      "evidence": [{"t": a["t"], "src": a["src"], "date": a["date"], "url": a["url"]}
                                   for a in sorted(recent, key=lambda a: a["date"], reverse=True)[:3]]})
    cands.sort(key=lambda c: (-c["score"], c["term"]))
    return cands, by_term


# ── 2) 확인(데이터랩) ─────────────────────────────────────
def week_starts(today, weeks=WEEKS):
    monday = today - dt.timedelta(days=today.weekday())
    return [(monday - dt.timedelta(weeks=i)).isoformat() for i in range(weeks - 1, -1, -1)]


def news_query_kws(term):
    return list(dict.fromkeys([f"{term} 보험", f"{term}보험", f"{term} 특약", f"{term} 보장"]))


def datalab_series(term, today, fetch=http_datalab, weeks=WEEKS, kws=None):
    """후보어 검색어 묶음(기본: +보험/특약/보장)의 주간 지수(빈 주는 0으로 채움)."""
    starts = week_starts(today, weeks)
    kws = (kws or news_query_kws(term))[:20]
    body = {"startDate": starts[0], "endDate": today.isoformat(), "timeUnit": "week",
            "keywordGroups": [{"groupName": term[:20], "keywords": kws}]}
    res = fetch(body)
    got = {p["period"]: float(p.get("ratio", 0)) for r in res.get("results", []) for p in r.get("data", [])}
    return [{"week": w, "ratio": round(got.get(w, 0.0), 1)} for w in starts]


def detect_spike(values, base_n=8):
    """주간 지수 → 상태. 마지막 주는 진행 중일 수 있어 최근 2주 최대값을 현재값으로 본다.

    신규 부상: 직전 기준 구간이 전부 0인데 현재값 > 0 (산후조리원: 10-26 주 첫 상승)
    급등     : 현재 ≥ 기준선×3 이고 ≥ 20
    상승     : 현재 ≥ 기준선×1.5
    """
    vals = [float(v or 0) for v in values]
    if len(vals) < 4 or not any(vals):
        return {"status": "검색 없음", "latest": 0, "baseline": 0}
    cur = max(vals[-2:])
    base_vals = vals[-(base_n + 2):-2]
    baseline = round(sum(base_vals) / len(base_vals), 1) if base_vals else 0.0
    if cur > 0 and base_vals and not any(base_vals):
        status = "신규 부상"
    elif baseline > 0 and cur >= baseline * 3 and cur >= 20:
        status = "급등"
    elif baseline > 0 and cur >= baseline * 1.5:
        status = "상승"
    else:
        status = "평탄"
    return {"status": status, "latest": round(cur, 1), "baseline": baseline}


# ── 3) 계량(검색광고) ─────────────────────────────────────
def _qc(v):
    return 5 if isinstance(v, str) else int(v or 0)       # '< 10' → 5


def searchad_volume(term, fetch=http_keywordstool):
    hint = f"{term}보험".replace(" ", "")
    data = fetch(hint)
    if not data:
        return None
    rows = data.get("keywordList", [])
    vol = {r.get("relKeyword", ""): _qc(r.get("monthlyPcQcCnt")) + _qc(r.get("monthlyMobileQcCnt")) for r in rows}
    related = sorted(((k, v) for k, v in vol.items() if term.replace(" ", "") in k.replace(" ", "")),
                     key=lambda kv: -kv[1])
    return {"keyword": hint, "volume": vol.get(hint, related[0][1] if related else 0),
            "related": [{"kw": k, "vol": v} for k, v in related[:6]]}


# ── 1b) 발견(검색 수요) ─────────────────────────────────
ON_TOPIC_RE = re.compile(r"보험|특약|보장|담보")
SA_MIN = int(os.environ.get("RADAR_SA_MIN", "100"))
SA_KEEP_MIN = 50
SA_WARMUP_DAYS = 7


def search_seeds(products):
    keys = {p["key"] for p in products}
    return [(pk, hints[0].replace(" ", "")) for pk, hints in PRODUCT_HINTS.items() if pk in keys] + \
        [("", "보험특약"), ("", "신상품보험")]


def update_search_history(hist, rows_by_seed, today, keep_weeks=8):
    """검색광고 연관검색어 월간 검색량을 주차별 스냅샷으로 누적(키워드당 최대 8개) → 신규·급증 판정."""
    sa = hist.setdefault("sa", {})
    hist.setdefault("sa_since", today.isoformat())
    wk = (today - dt.timedelta(days=today.weekday())).isoformat()
    for seed_pk, rows in rows_by_seed.items():
        for r in rows:
            kw = (r.get("relKeyword") or "").replace(" ", "")
            vol = _qc(r.get("monthlyPcQcCnt")) + _qc(r.get("monthlyMobileQcCnt"))
            if not kw or not ON_TOPIC_RE.search(kw) or any(b in kw for b in BRANDS):
                continue
            rec = sa.get(kw)
            if rec is None and vol < SA_KEEP_MIN:
                continue
            rec = sa.setdefault(kw, {"first": today.isoformat(), "pk": seed_pk, "w": {}})
            if seed_pk and not rec.get("pk"):
                rec["pk"] = seed_pk
            rec["w"][wk] = vol
            rec["w"] = dict(sorted(rec["w"].items())[-keep_weeks:])
            rec["seen"] = today.isoformat()
    cutoff = (today - dt.timedelta(weeks=keep_weeks)).isoformat()
    for kw in [k for k, r in sa.items() if r.get("seen", "") < cutoff]:
        del sa[kw]
    return hist


def search_candidates(hist, today, known):
    """신규(웜업 이후 처음 등장, 월 ≥ SA_MIN) 또는 급증(직전 주차 대비 2배·월 ≥ SA_MIN) 연관검색어."""
    warm = hist.get("sa_since", today.isoformat()) <= (today - dt.timedelta(days=SA_WARMUP_DAYS)).isoformat()
    wk = (today - dt.timedelta(days=today.weekday())).isoformat()
    out = []
    for kw, rec in hist.get("sa", {}).items():
        cur = rec.get("w", {}).get(wk)
        if cur is None or cur < SA_MIN:
            continue
        prev_weeks = [v for w, v in sorted(rec["w"].items()) if w < wk]
        prev = prev_weeks[-1] if prev_weeks else None
        if prev is None:
            if not warm or rec.get("first", "") < wk:      # 이번 주에 처음 잡힌 검색어만 '신규'
                continue
            kind, growth = "신규 검색어", None
        elif cur >= max(prev, 1) * 2:
            kind, growth = "검색 급증", round(cur / max(prev, 1), 2)
        else:
            continue
        score = round(min(cur, 5000) / 100 + (8 if kind == "신규 검색어" else 4 * min(growth or 0, 5)), 1)
        out.append({"term": kw, "channel": "검색", "query_kws": [kw], "score": score, "kind": kind,
                    "articles_14d": 0, "sources": 0, "triggers": 0, "first_seen": rec.get("first", ""),
                    "known": kw in known, "growth": growth, "seed_product": rec.get("pk", ""),
                    "searchad_now": cur, "searchad_prev": prev, "evidence": []})
    out.sort(key=lambda c: (-c["score"], c["term"]))
    return out


def gather_search(products, fetch=http_keywordstool):
    rows_by_seed, errors = {}, []
    for pk, seed in search_seeds(products):
        try:
            data = fetch(seed)
        except Exception as e:  # noqa: BLE001
            errors.append(f"searchad seed '{seed}': {type(e).__name__}")
            continue
        if data is None:                       # 키 미설정 → 채널 생략
            return {}, ["검색광고 키 미설정 — 검색 수요 채널 생략"]
        rows_by_seed.setdefault(pk, []).extend(data.get("keywordList", []))
    return rows_by_seed, errors


# ── 4) 매핑 ──────────────────────────────────────────────
def map_products(term, articles, products, seed_product=""):
    """기사 동시출현(+검색 채널은 시드 상품) → 상품 점수. 후보어 자체가 기존 담보명이면 그 담보로 연결."""
    cfg = coverage_terms.load()
    names = {p["key"]: p["name"] for p in products}
    score = Counter()
    if seed_product in names:
        score[seed_product] += 3
    for pk, hints in PRODUCT_HINTS.items():
        if pk in names and any(h.replace(" ", "") in term for h in hints[:2]):
            score[pk] += 2
    for a in articles:                      # 헤드라인 동시출현 2점, 요약문 1점
        for pk, hints in PRODUCT_HINTS.items():
            if pk not in names:
                continue
            if any(h in a["t"] for h in hints):
                score[pk] += 2
            elif any(h in a.get("d", "") for h in hints):
                score[pk] += 1
    for pk, terms in cfg.get("terms", {}).items():
        if term in terms or any(term in h for h in (cfg.get("season_hints", {}).get(pk) or {}).get(term, [])):
            score[pk] += 3
    top = [{"key": k, "name": names.get(k, k), "score": n} for k, n in score.most_common(3) if n >= 2]  # 요약문 한 번은 근거 부족
    coverage, adjacent = "", ""
    if top:
        pk = top[0]["key"]
        terms = cfg.get("terms", {}).get(pk, []) + cfg.get("phrases", {}).get(pk, [])
        bare = re.sub(r"(보험|특약|보장|담보)$", "", term.replace(" ", ""))
        coverage = next((t for t in terms if t.replace(" ", "") in (term.replace(" ", ""), bare)), "")
        adjacent = "" if coverage else coverage_terms.coverage_for(pk, term)
    return top, coverage, adjacent


# ── 실행 ────────────────────────────────────────────────
def _load(rel, default):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _compact_json(obj):
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    parts = []
    for k, v in obj.items():
        if isinstance(v, dict) and v and all(isinstance(x, dict) for x in v.values()):
            inner = ",\n".join(f"  {one(ik)}:{one(iv)}" for ik, iv in v.items())
            parts.append(f" {one(k)}:{{\n{inner}\n }}")
        else:
            parts.append(f" {one(k)}:{one(v)}")
    return "{\n" + ",\n".join(parts) + "\n}"


def _write(rel, obj, compact=False):
    path = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if compact:      # 누적 이력은 크기를 줄여 커밋(키워드당 한 줄 → diff도 읽힌다)
            f.write(_compact_json(obj))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def product_queries(products):
    keys = {p["key"] for p in products}
    return [f"{hints[0]} 특약" for pk, hints in PRODUCT_HINTS.items() if pk in keys]


def run(today=None, products=None, hist=None, news=http_news, datalab=http_datalab, ad=http_keywordstool):
    today = today or dt.datetime.now(KST).date()
    products = products if products is not None else _load("data/products.json", {}).get("products", [])
    hist = hist if hist is not None else _load(HIST_REL, {"terms": {}, "alerted": {}})
    arts, errors = gather_articles(DISCOVERY_QUERIES + product_queries(products), today, fetch=news)
    update_history(hist, arts, today)
    known = known_vocab()
    cands, by_term = score_candidates(hist, arts, today, known)
    rows_by_seed, sa_errors = gather_search(products, fetch=ad)
    errors += sa_errors
    if rows_by_seed:
        update_search_history(hist, rows_by_seed, today)
    scands = search_candidates(hist, today, known)
    pool = [(c, i < CONFIRM_N) for i, c in enumerate(cands[:15])] + \
           [(c, i < CONFIRM_N) for i, c in enumerate(scands[:10])]
    items = []
    for c, confirm in pool:
        item = {**c, "status": "관찰", "datalab": None, "searchad": None}
        if confirm:
            try:
                series = datalab_series(c["term"], today, fetch=datalab, kws=c.get("query_kws"))
                sp = detect_spike([p["ratio"] for p in series])
                item["datalab"] = {**sp, "series": series[-12:]}
                item["status"] = sp["status"]
            except Exception as e:  # noqa: BLE001
                errors.append(f"datalab '{c['term']}': {type(e).__name__}")
            if item["status"] in ("신규 부상", "급등", "상승") and c["channel"] == "뉴스":
                try:
                    item["searchad"] = searchad_volume(c["term"], fetch=ad)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"searchad '{c['term']}': {type(e).__name__}")
        if c["channel"] == "검색":
            item["searchad"] = {"keyword": c["term"], "volume": c["searchad_now"], "prev": c["searchad_prev"],
                                "related": []}
        item["products"], item["coverage"], item["adjacent_coverage"] = map_products(
            c["term"], by_term.get(c["term"], []), products, c.get("seed_product", ""))
        item["related"] = [r["kw"] for r in (item["searchad"] or {}).get("related", [])]
        items.append(item)
    items.sort(key=lambda x: (STATUS_ORDER.get(x["status"], 9), -x["score"]))
    out = {"_comment": "업계 트렌드 레이더(scripts/trend_radar.py) — 공개 뉴스·네이버 데이터랩·검색광고 집계. "
                       "status: 신규 부상/급등/상승/평탄/검색 없음(데이터랩 확인), 관찰(뉴스만). 담보·판매 여부는 상품자료로 확인.",
           "asof": today.isoformat(), "articles": len(arts),
           "queries": len(DISCOVERY_QUERIES) + len(product_queries(products)),
           "search_tracked": len(hist.get("sa", {})),
           "items": items, "errors": errors}
    return out, hist


def alert_items(out, hist, today):
    """신규 부상·급등 중 최근 30일 안에 알리지 않은 것."""
    alerted = hist.setdefault("alerted", {})
    cutoff = (today - dt.timedelta(days=REALERT_DAYS)).isoformat()
    new = [it for it in out["items"] if it["status"] in ("신규 부상", "급등")
           and alerted.get(it["term"], "") < cutoff]
    return new


def format_alert(items, today):
    esc = html.escape
    lines = [f"📡 <b>업계 트렌드 레이더</b> · {today.isoformat()}", ""]
    for it in items[:5]:
        prod = ", ".join(p["name"] for p in it.get("products", [])[:2]) or "상품 미매핑"
        dl = it.get("datalab") or {}
        sa = it.get("searchad") or {}
        cov = it.get("coverage") or (f"인접 담보 {it['adjacent_coverage']}" if it.get("adjacent_coverage") else "신규 담보 후보")
        lines.append(f"• <b>{esc(it['term'])}</b> — {esc(it['status'])} (검색지수 {dl.get('latest', '-')}, 기준 {dl.get('baseline', '-')})")
        lines.append(f"  {esc(prod)} · {esc(cov)} · 기사 {it['articles_14d']}건/14일"
                     + (f" · 월 {sa['volume']:,}회" if sa.get("volume") else ""))
        if it.get("evidence"):
            e = it["evidence"][0]
            lines.append(f'  <a href="{esc(e["url"])}">{esc(e["t"][:50])}</a> ({esc(e["src"])})')
    lines += ["", f"대시보드 → https://{HUB}/"]
    return "\n".join(lines)


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    raw = (os.environ.get("TREND_TELEGRAM_CHAT_IDS") or os.environ.get("TELEGRAM_CHAT_IDS")
           or os.environ.get("TELEGRAM_CHAT_ID") or "")
    chats = list(dict.fromkeys(c.strip() for c in re.split(r"[,;\n]", raw) if c.strip()))
    if not (token and chats):
        print("텔레그램 미설정 — 발송 생략", file=sys.stderr)
        return False
    ok_all = True
    for chat in chats:
        for chunk in split_html_message(text):
            data = urllib.parse.urlencode({"chat_id": chat, "text": chunk, "parse_mode": "HTML",
                                           "disable_web_page_preview": "true"}).encode()
            try:
                with urllib.request.urlopen(urllib.request.Request(
                        f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=15) as r:
                    ok = bool(json.load(r).get("ok"))
            except Exception as e:  # noqa: BLE001
                print(f"텔레그램 실패: {type(e).__name__}", file=sys.stderr)
                ok = False
            ok_all = ok_all and ok
            if not ok:
                break
    return ok_all


def main():
    if not (os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET")):
        print("NAVER_CLIENT_ID/SECRET 미설정 — 레이더 생략(기존 파일 유지)", file=sys.stderr)
        return 2
    today = dt.datetime.now(KST).date()
    out, hist = run(today)
    if out["articles"] == 0:
        print("기사 0건 — 수집 실패로 보고 기존 파일 유지", file=sys.stderr)
        for e in out["errors"]:
            print(" ·", e, file=sys.stderr)
        return 1
    new = alert_items(out, hist, today)
    if new:
        msg = format_alert(new, today)
        print(msg)
        if os.environ.get("TREND_ALERT_SEND") == "1" and send_telegram(msg):
            for it in new:
                hist["alerted"][it["term"]] = today.isoformat()
    _write(OUT_REL, out)
    _write(HIST_REL, hist, compact=True)
    top = ", ".join(f"{it['term']}({it['status']})" for it in out["items"][:8])
    print(f"✔ {OUT_REL} · 기사 {out['articles']} · 후보 {len(out['items'])} · 신규알림 {len(new)} · 오류 {len(out['errors'])}")
    print(f"  상위: {top}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
