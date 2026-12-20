#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""담보별 키워드 맵 + 담보별 수요 급상승 감지.

1단계 (키워드 맵, 주 1회 · 맵이 6일 넘으면 자동 갱신)
  상품 시드 + 담보명 → 검색광고 keywordstool 연관검색어 → 정제(경쟁사 브랜드·담당 외 상품·사업자 제외,
  data/keywords/coverage-keyword-rules.json) → 키워드마다 상품 × 담보 × 의도(정보·비교·가입·청구) × 시즌 태깅
  → 주차별 검색량 스냅샷 누적(전주 대비 증감) → data/keywords/coverage-map.json

2단계 (담보별 수요 지수, 매일)
  상품별 상위 담보의 키워드 묶음 → 네이버 데이터랩 일간 지수(1년+6주) →
  최근 7일 vs 직전 4주, 그리고 작년 같은 시기 흐름으로 '예상된 시즌 상승'을 걷어낸 뒤
  '예상 밖 급상승'만 따로 표시 → data/trends/coverage-demand.json (+ 텔레그램 옵트인)

환경변수: NAVER_CLIENT_ID/SECRET(데이터랩) · NAVER_AD_API_KEY/SECRET/CUSTOMER(검색광고)
          TELEGRAM_BOT_TOKEN · TREND_TELEGRAM_CHAT_IDS 또는 TELEGRAM_CHAT_IDS · TREND_ALERT_SEND=1(발송 옵트인)
공개 검색 집계만 다룬다(개인정보·내부자료 없음).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coverage_terms  # noqa: E402
import trend_radar as tr  # noqa: E402  (HTTP·텔레그램·JSON 저장 공용)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KST = dt.timezone(dt.timedelta(hours=9))
RULES_REL = "data/keywords/coverage-keyword-rules.json"
MAP_REL = "data/keywords/coverage-map.json"
WEEKLY_REL = "data/keywords/coverage-weekly.json"
DEMAND_REL = "data/trends/coverage-demand.json"
GENERAL = "상품 일반"
PRODUCT_ALL = "상품 전체"
KEEP_WEEKS = 12
KEEP_MIN_VOL = 20
MAP_MAX_AGE_DAYS = 6
GROUP_MIN_VOL = 100          # 담보 묶음 월 검색량이 이보다 작으면 지수 해석을 '참고'로만
MAX_COVERAGES = 6
KEYWORD_TIER = 5             # 상품별 개별 추적 키워드 수(시드 상품명 계열 제외) — 묶음에 희석되는 신규 이슈용
RISING_TIER = 3
GROUP_KEYWORDS = 10
REALERT_DAYS = 14

# 보험 의도 단어 — 없으면 '상황 키워드'(침수·누수·홀인원기념패처럼 수요를 먼저 보여 주는 생활 검색어)
INSURANCE_RE = re.compile(r"보험|특약|보장|담보|보상|청구|진단비|진단금|보험금|가입|다이렉트|수술비|입원비|치료비|지원금|합의금|선임비")

INTENT_RULES = (
    ("청구", re.compile(r"청구|보상|서류|지급|보험금|접수|청구방법")),
    ("비교", re.compile(r"비교|추천|순위|차이|vs|어디|좋은|후기|단점|장점")),
    ("가입", re.compile(r"가입|가격|보험료|견적|계산|다이렉트|저렴|싼|비용")),
)


# ── 1단계: 키워드 맵 ─────────────────────────────────────
def load_rules(root=ROOT):
    with open(os.path.join(root, RULES_REL), encoding="utf-8") as f:
        return json.load(f)


def _nospace(s):
    return re.sub(r"\s+", "", str(s or ""))


def _core(term):
    return re.sub(r"(손해|비용|보장|특약)$", "", term)


def seeds_for(pk, rules):
    cfg = coverage_terms.load()
    seeds = list(rules["products"][pk].get("seeds", []))
    seeds += [_nospace(t) for t in cfg.get("terms", {}).get(pk, [])]
    return list(dict.fromkeys(s for s in seeds if s))


def strong_words(rules):
    """상품별 대표 단어(include 앞 3개) — 다른 상품 키워드가 섞이는 것을 막는다."""
    return {pk: [_nospace(w) for w in r.get("include", [])[:3]] for pk, r in rules["products"].items()}


def _shared_terms():
    """두 상품 이상에 있는 담보명(배상책임·수술비 …) — 이것만으로는 상품을 정하지 않는다."""
    seen = {}
    for pk, terms in coverage_terms.load().get("terms", {}).items():
        for t in terms:
            seen.setdefault(_core(t), set()).add(pk)
    return {c for c, pks in seen.items() if len(pks) > 1}


def relevant(pk, kw, rules, strong=None):
    k = _nospace(kw)
    r = rules["products"][pk]
    if not k or any(_nospace(w) in k for w in rules.get("common_exclude", []) + r.get("exclude", [])):
        return False
    if not INSURANCE_RE.search(k) and (any(_nospace(w) in k for w in rules.get("situation_exclude", []))
                                       or re.search(r"\d+주", k)):
        return False
    terms = coverage_terms.load().get("terms", {}).get(pk, [])
    by_include = any(_nospace(w) in k for w in r.get("include", []))
    shared = _shared_terms()
    by_term = r.get("coverage_only_ok", True) and any(
        len(_core(t)) >= 2 and _core(t) in k and _core(t) not in shared for t in terms)
    if not (by_include or by_term):
        return False
    strong = strong or strong_words(rules)
    mine = any(w in k for w in strong.get(pk, []))
    other = any(w in k for opk, ws in strong.items() if opk != pk for w in ws)
    return mine or not other


def intent_of(kw):
    for name, rx in INTENT_RULES:
        if rx.search(kw):
            return name
    return "정보"


def coverage_of(pk, kw, rules=None):
    k = _nospace(kw)
    for word, term in ((rules or {}).get("products", {}).get(pk, {}).get("aliases") or {}).items():
        if _nospace(word) in k:
            return term
    terms = coverage_terms.load().get("terms", {}).get(pk, [])
    for t in sorted(terms, key=len, reverse=True):          # 담보명이 직접 들어 있으면 우선
        if _nospace(t) in k or (len(_core(t)) >= 2 and _core(t) in k):
            return t
    hit = coverage_terms.coverage_for(pk, kw)                # 시즌·상황 힌트(누수→급배수시설누수손해)
    return hit or GENERAL


def seasons_of(pk, kw, seasonal):
    k = _nospace(kw)
    tags = []
    for w in seasonal.get(pk, []):
        if any(_nospace(x) and (_nospace(x) in k or k in _nospace(x)) for x in w.get("kws", [])):
            tags.append({"tag": w.get("tag", ""), "m": w.get("m", [])})
    return tags[:2]


def week_of(day):
    return (day - dt.timedelta(days=day.weekday())).isoformat()


def collect_rows(products, rules, fetch=tr.http_keywordstool, pause=0.3):
    """상품별 연관검색어 {pk: {kw: vol}}. 키 미설정이면 None."""
    out, errors = {}, []
    for pk in products:
        seeds = seeds_for(pk, rules)
        vols = {}
        for i in range(0, len(seeds), 5):
            hint = ",".join(seeds[i:i + 5])
            try:
                data = fetch(hint)
            except Exception as e:  # noqa: BLE001
                errors.append(f"searchad {pk} '{hint}': {type(e).__name__}")
                continue
            if data is None:
                return None, ["검색광고 키 미설정"]
            for r in data.get("keywordList", []):
                kw = (r.get("relKeyword") or "").strip()
                if kw:
                    vols[kw] = max(vols.get(kw, 0), tr._qc(r.get("monthlyPcQcCnt")) + tr._qc(r.get("monthlyMobileQcCnt")))
            if pause:
                time.sleep(pause)
        out[pk] = vols
    return out, errors


def update_weekly(weekly, rows, today):
    wk = week_of(today)
    hist = weekly.setdefault("kw", {})
    for pk, vols in rows.items():
        for kw, v in vols.items():
            key = f"{pk}|{kw}"
            if key not in hist and v < KEEP_MIN_VOL:
                continue
            rec = hist.setdefault(key, {})
            rec[wk] = v
            hist[key] = dict(sorted(rec.items())[-KEEP_WEEKS:])
    cutoff = (today - dt.timedelta(weeks=KEEP_WEEKS)).isoformat()
    for key in [k for k, rec in hist.items() if max(rec) < cutoff]:
        del hist[key]
    weekly["updated"] = today.isoformat()
    return weekly


def wow(weekly, pk, kw, today):
    rec = weekly.get("kw", {}).get(f"{pk}|{kw}", {})
    wk = week_of(today)
    prev = [v for w, v in sorted(rec.items()) if w < wk]
    if wk not in rec or not prev or not prev[-1]:
        return None
    return round((rec[wk] - prev[-1]) / prev[-1] * 100, 1)


def build_map(rows, products, rules, seasonal, weekly, today):
    strong = strong_words(rules)
    names = {p["key"]: p["name"] for p in products}
    out = {}
    for pk, vols in rows.items():
        kept, dropped = [], 0
        for kw, v in vols.items():
            if not relevant(pk, kw, rules, strong):
                dropped += 1
                continue
            cov = coverage_of(pk, kw, rules)
            kind = "보험" if INSURANCE_RE.search(kw) else "상황"
            if kind == "상황" and cov == GENERAL:      # 담보와 안 이어지는 생활 검색어(치과·여행 준비물 …)는 버린다
                dropped += 1
                continue
            kept.append({"kw": kw, "vol": v, "coverage": cov, "kind": kind, "intent": intent_of(kw),
                         "season": seasons_of(pk, kw, seasonal), "wow": wow(weekly, pk, kw, today)})
        kept.sort(key=lambda x: -x["vol"])
        covs = {}
        for k in kept:
            c = covs.setdefault(k["coverage"], {"volume": 0, "situation_volume": 0, "keywords": [],
                                                "situations": [], "intents": {}})
            if k["kind"] == "보험":
                c["volume"] += k["vol"]
                c["intents"][k["intent"]] = c["intents"].get(k["intent"], 0) + k["vol"]
                if len(c["keywords"]) < 20:
                    c["keywords"].append(k)
            else:
                c["situation_volume"] += k["vol"]
                if len(c["situations"]) < 10:
                    c["situations"].append(k)
        for c in covs.values():                   # 담보 묶음 전주 대비(검색량 가중)
            pairs = [(k["vol"], k["wow"]) for k in c["keywords"] if k["wow"] is not None]
            base = sum(v / (1 + w / 100) for v, w in pairs if w > -100)
            c["wow"] = round((sum(v for v, _ in pairs) - base) / base * 100, 1) if base else None
        rising = [k for k in kept if k["wow"] is not None and k["wow"] >= 30 and k["vol"] >= 100]
        out[pk] = {"name": names.get(pk, pk), "total": sum(k["vol"] for k in kept if k["kind"] == "보험"),
                   "kept": len(kept),
                   "excluded": dropped,
                   "coverages": dict(sorted(covs.items(), key=lambda kv: (kv[0] == GENERAL, -kv[1]["volume"] - kv[1]["situation_volume"] / 10))),
                   "rising": sorted(rising, key=lambda k: -k["wow"])[:10]}
    return out


# ── 2단계: 담보별 수요 지수 ──────────────────────────────
def keyword_tier(pk, prod, rules):
    """묶음 지수에 희석되는 개별 이슈 키워드(예: 여성보험 안의 '산후조리원보험').

    상품 시드 계열(여성보험·여성보험비교 …)은 빼고 보험 키워드 상위 + 전주 대비 급증 키워드.
    """
    seeds = [_nospace(x) for x in (rules or {}).get("products", {}).get(pk, {}).get("seeds", [])]
    kws = [k for c in prod["coverages"].values() for k in c["keywords"]]
    fresh = [k for k in kws if not any(sd and sd in _nospace(k["kw"]) for sd in seeds)]
    top = sorted(fresh, key=lambda k: -k["vol"])[:KEYWORD_TIER]
    rising = sorted((k for k in kws if (k.get("wow") or 0) >= 30 and k["vol"] >= GROUP_MIN_VOL),
                    key=lambda k: -k["wow"])[:RISING_TIER]
    out, seen = [], set()
    for k in top + rising:
        if k["kw"] not in seen:
            seen.add(k["kw"])
            out.append(k)
    return out


def demand_groups(cmap, rules=None):
    groups = []
    for pk, prod in cmap.get("products", {}).items():
        allkw = sorted((k for c in prod["coverages"].values() for k in c["keywords"]), key=lambda k: -k["vol"])  # 보험 키워드만
        if allkw:
            groups.append({"product": pk, "product_name": prod["name"], "coverage": PRODUCT_ALL, "basis": "보험",
                           "keywords": list(dict.fromkeys(k["kw"] for k in allkw))[:GROUP_KEYWORDS],
                           "volume": prod["total"]})
        named = [(c, v) for c, v in prod["coverages"].items() if c != GENERAL and (v["keywords"] or v["situations"])]
        for cov, c in sorted(named, key=lambda kv: -(kv[1]["volume"] or kv[1]["situation_volume"]))[:MAX_COVERAGES]:
            kws = [k["kw"] for k in c["keywords"][:GROUP_KEYWORDS]]
            basis = "보험"
            if len(kws) < 2:                       # 보험 검색어가 거의 없으면 상황 검색어로 수요를 본다
                kws = list(dict.fromkeys(kws + [k["kw"] for k in c["situations"][:GROUP_KEYWORDS - len(kws)]]))
                basis = "상황"
            groups.append({"product": pk, "product_name": prod["name"], "coverage": cov, "basis": basis,
                           "keywords": kws, "volume": c["volume"] if basis == "보험" else c["situation_volume"],
                           "situations": [k["kw"] for k in c["situations"][:5]]})
        for k in keyword_tier(pk, prod, rules):
            groups.append({"product": pk, "product_name": prod["name"], "coverage": k["coverage"],
                           "tier": "키워드", "term": k["kw"], "basis": "보험", "keywords": [k["kw"]],
                           "volume": k["vol"], "wow": k.get("wow")})
    for g in groups:
        g.setdefault("tier", "상품" if g["coverage"] == PRODUCT_ALL else "담보")
    return groups


def datalab_daily(keywords, today, fetch=tr.http_datalab, days=365 + 42):
    """어제까지 일간 지수(빈 날은 0)."""
    end = today - dt.timedelta(days=1)
    start = end - dt.timedelta(days=days - 1)
    body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "date",
            "keywordGroups": [{"groupName": keywords[0][:20], "keywords": keywords[:20]}]}
    res = fetch(body)
    got = {p["period"]: float(p.get("ratio", 0)) for r in res.get("results", []) for p in r.get("data", [])}
    return [got.get((start + dt.timedelta(days=i)).isoformat(), 0.0) for i in range(days)]


def _mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else 0.0


def assess(daily):
    """일간 지수(마지막=어제) → 최근 7일·직전 4주·작년 같은 흐름으로 상태 판정.

    기대치 = 직전 4주 × (작년 같은 7일 / 작년 그 직전 4주). 작년 데이터가 없으면 계절 보정 없이 직전 4주.
      예상 밖 급상승: 직전 4주보다 +50% 이상이고 기대치보다도 1.5배 이상(또는 0에서 처음 상승)
      시즌 상승     : +25% 이상인데 작년에도 같은 시기에 20% 이상 올랐던 상승
      상승 / 하락(-25% 이하) / 평탄
    """
    n = len(daily)
    cur = _mean(daily[n - 7:])
    prev = _mean(daily[n - 35:n - 7])
    ly_cur = _mean(daily[n - 7 - 365:n - 365]) if n >= 372 else 0.0
    ly_prev = _mean(daily[n - 35 - 365:n - 7 - 365]) if n >= 400 else 0.0
    season = min(max(ly_cur / ly_prev, 0.3), 5.0) if ly_cur > 0 and ly_prev > 0 else 1.0
    expected = prev * season
    change = (cur / prev - 1) if prev > 0 else None
    surprise = (cur / expected) if expected > 0 else None
    if cur > 0 and prev == 0:
        status = "예상 밖 급상승"
    elif change is None:
        status = "검색 없음"
    elif change >= 0.5 and (surprise or 0) >= 1.5:
        status = "예상 밖 급상승"
    elif change >= 0.25 and season >= 1.2:
        status = "시즌 상승"
    elif change >= 0.25:
        status = "상승"
    elif change <= -0.25:
        status = "하락"
    else:
        status = "평탄"
    weekly = [round(_mean(daily[max(0, n - 7 * (i + 1)):n - 7 * i]), 1) for i in range(11, -1, -1)]
    return {"status": status, "cur7": round(cur, 1), "prev28": round(prev, 1),
            "change_pct": round(change * 100, 1) if change is not None else None,
            "season_factor": round(season, 2), "expected": round(expected, 1),
            "surprise": round(surprise, 2) if surprise is not None else None, "weekly": weekly}


STATUS_ORDER = {"예상 밖 급상승": 0, "시즌 상승": 1, "상승": 2, "평탄": 3, "하락": 4, "검색 없음": 5}


def run_demand(cmap, today, fetch=tr.http_datalab, pause=0.15, prev_out=None, rules=None):
    items, errors = [], []
    for g in demand_groups(cmap, rules):
        try:
            a = assess(datalab_daily(g["keywords"], today, fetch=fetch))
        except Exception as e:  # noqa: BLE001
            errors.append(f"datalab {g['product']}/{g['coverage']}: {type(e).__name__}")
            continue
        item = {**g, **a, "low_volume": g["volume"] < GROUP_MIN_VOL}
        if item["low_volume"] and item["status"] == "예상 밖 급상승":
            item["status"] = "상승"            # 검색량이 작으면 지수 변동이 커서 경보로 쓰지 않는다
        items.append(item)
        if pause:
            time.sleep(pause)
    items.sort(key=lambda x: (STATUS_ORDER.get(x["status"], 9), -(x["surprise"] or 0)))
    alerted = dict((prev_out or {}).get("alerted", {}))
    return {"_comment": "담보별 수요 지수(scripts/coverage_demand.py) — 네이버 데이터랩 일간 지수, 최근 7일 vs 직전 4주, "
                        "작년 같은 시기 흐름으로 시즌 상승을 걷어낸 '예상 밖 급상승' 별도 표시. 지수는 묶음 내부 상대값.",
            "asof": today.isoformat(), "map_asof": cmap.get("asof", ""),
            "counts": {s: sum(1 for i in items if i["status"] == s) for s in STATUS_ORDER},
            "items": items, "alerted": alerted, "errors": errors}


def new_alerts(out, today):
    cutoff = (today - dt.timedelta(days=REALERT_DAYS)).isoformat()
    return [i for i in out["items"] if i["status"] == "예상 밖 급상승"
            and out["alerted"].get(alert_key(i), "") < cutoff]


def alert_key(i):
    return f"{i['product']}|{i.get('term') or i['coverage']}"


def format_alert(items, today):
    esc = html.escape
    lines = [f"📈 <b>담보별 수요 급상승</b> · {today.isoformat()}", "작년 같은 시기 흐름을 넘어선 상승만 모았습니다.", ""]
    for i in items[:6]:
        label = f"'{i['term']}' 검색" if i.get("tier") == "키워드" else i["coverage"]
        chg = f"{i['change_pct']:+.0f}%" if i.get("change_pct") is not None else "신규 등장"
        lines.append(f"• <b>{esc(i['product_name'])} · {esc(label)}</b> — 최근 7일 {chg} "
                     f"(기대 대비 {i['surprise']}배)")
        lines.append(f"  {esc(', '.join(i['keywords'][:4]))}")
    lines += ["", f"대시보드 → https://{tr.HUB}/"]
    return "\n".join(lines)


# ── 실행 ────────────────────────────────────────────────
def map_stale(cmap, today):
    try:
        return (today - dt.date.fromisoformat(cmap.get("asof", ""))).days > MAP_MAX_AGE_DAYS
    except ValueError:
        return True


def refresh_map(today, fetch=tr.http_keywordstool):
    rules = load_rules()
    products = [p for p in tr._load("data/products.json", {}).get("products", []) if p["key"] in rules["products"]]
    rows, errors = collect_rows([p["key"] for p in products], rules, fetch=fetch)
    if rows is None or not any(rows.values()):
        return None, errors or ["연관검색어 0건"]
    strong = strong_words(rules)
    kept_rows = {pk: {kw: v for kw, v in vols.items() if relevant(pk, kw, rules, strong)} for pk, vols in rows.items()}
    weekly = update_weekly(tr._load(WEEKLY_REL, {"kw": {}}), kept_rows, today)   # 채택 키워드만 이력에
    seasonal = tr._load("data/seasonal.json", {}).get("seasonal", {})
    cmap = {"_comment": "담보별 키워드 맵(scripts/coverage_demand.py) — 검색광고 연관검색어를 상품×담보×의도×시즌으로 정제·분류. "
                        "규칙: data/keywords/coverage-keyword-rules.json. wow=전주 대비(%).",
            "asof": today.isoformat(), "week": week_of(today),
            "products": build_map(rows, products, rules, seasonal, weekly, today), "errors": errors}
    tr._write(WEEKLY_REL, weekly, compact=True)
    tr._write(MAP_REL, cmap)
    return cmap, errors


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--force-map", action="store_true", help="키워드 맵을 지금 갱신")
    args = ap.parse_args(argv)
    today = dt.datetime.now(KST).date()
    cmap = tr._load(MAP_REL, {})
    if args.force_map or map_stale(cmap, today):
        new, errs = refresh_map(today)
        if new:
            cmap = new
            total = sum(p["kept"] for p in new["products"].values())
            dropped = sum(p["excluded"] for p in new["products"].values())
            print(f"✔ {MAP_REL} · 키워드 {total}개 채택 · {dropped}개 제외 · 오류 {len(errs)}")
        else:
            print(f"키워드 맵 갱신 실패 — 기존 맵 사용: {errs[:3]}", file=sys.stderr)
    if not cmap.get("products"):
        print("키워드 맵 없음 — 수요 지수 생략", file=sys.stderr)
        return 1
    if not (os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET")):
        print("NAVER_CLIENT_ID/SECRET 미설정 — 수요 지수 생략", file=sys.stderr)
        return 2
    out = run_demand(cmap, today, prev_out=tr._load(DEMAND_REL, {}), rules=load_rules())
    if not out["items"]:
        print(f"수요 지수 0건 — 기존 파일 유지: {out['errors'][:3]}", file=sys.stderr)
        return 1
    fresh = new_alerts(out, today)
    if fresh:
        msg = format_alert(fresh, today)
        print(msg)
        if os.environ.get("TREND_ALERT_SEND") == "1" and tr.send_telegram(msg):
            for i in fresh:
                out["alerted"][alert_key(i)] = today.isoformat()
    tr._write(DEMAND_REL, out)
    c = out["counts"]
    print(f"✔ {DEMAND_REL} · 묶음 {len(out['items'])} · 예상 밖 급상승 {c['예상 밖 급상승']} · 시즌 상승 {c['시즌 상승']} · "
          f"상승 {c['상승']} · 하락 {c['하락']} · 오류 {len(out['errors'])}")
    for i in out["items"][:8]:
        print(f"  {i['status']:<8} [{i['tier']}] {i['product_name']} · {i.get('term') or i['coverage']} {i['change_pct']}% "
              f"(계절 {i['season_factor']}, 기대 대비 {i['surprise']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
