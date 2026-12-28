#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""이번 주 소재 플랜 — 담보별 우선순위 + 키워드·소구 방향·SA 후보·파워콘텐츠 주제.

매주 월요일(weekly-plan.yml) 앞 단계 산출물을 묶어 '이번 주에 무엇을 밀지'를 정한다.

  우선순위 = 수요(담보별 수요 상태·검색량·트렌드 레이더) × 경쟁 공백(경쟁 소구 분석) × 시즌 적합(시즌 캘린더) × 자사 담보 보유
  (각 요소 0~1, 가중합 0.4·0.3·0.3에 자사 담보가 아니면 제외, 메인 상품 가산)

담보마다 내놓는 것
  - 키워드: 담보 보험 키워드 상위 + 급상승 키워드 + 상황 키워드
  - 소구 방향: 공백이면 담보 전면, 포화면 다른 각도(검색 의도·상황), 경쟁 경품 경쟁은 피함
  - SA 후보: 제목(15자 이내)·설명 2안(42~45자, 담보명 뒤 (특약)) — 안내형이 아닌 혜택형
  - 파워콘텐츠 주제: 검색 의도(정보·비교·청구·가입)에 맞춘 질문형 제목

SA 후보는 review_weekly_plan.mjs가 shared/insurance-ad-review.js로 1차 검수 결과를 붙인다.
자동 검수는 심의 승인이 아니다 — 최신 상품자료·약관·준법감시인·손해보험협회 심의를 거친다.
경쟁사 문구는 판단 근거로만 쓰고 복제하지 않는다. 표준 라이브러리만 사용.

  python3 scripts/weekly_plan.py               # data/plans/weekly-plan.json 생성
  python3 scripts/weekly_plan.py --telegram    # 검수 결과가 붙은 플랜을 텔레그램으로 요약 발송(WEEKLY_PLAN_SEND=1일 때만 실제 발송)
"""
import argparse
import datetime as dt
import html
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coverage_demand as cd  # noqa: E402
import coverage_terms  # noqa: E402

ROOT = cd.ROOT
KST = cd.KST
OUT_REL = "data/plans/weekly-plan.json"
COMP_REL = "data/trends/competitor-coverage.json"
RADAR_REL = "data/trends/radar.json"
SEASONAL_REL = "data/seasonal.json"
PRODUCTS_REL = "data/products.json"
HUB = "https://imsplendid8.github.io/CM-CMO/"

TOP_N = 8
PER_PRODUCT = 2
MIN_VOLUME = 100               # 담보 월 검색량이 이보다 작으면(급상승이 아니면) 후보에서 뺀다
MAIN_BONUS = 1.15
SEASON_LOOKAHEAD_DAYS = 28
WEIGHTS = {"demand": 0.4, "gap": 0.3, "season": 0.3}
SURGE_STATUSES = ("예상 밖 급상승", "급등", "신규 부상")
SURGE_BONUS = 0.1
# 순환 — 같은 담보가 매주 굳지 않게. 직전 주에 나왔으면 ×0.88, 2주 이상 연속이면 ×0.75(급상승은 예외).
FATIGUE = {1: 0.88, 2: 0.75}
HISTORY_WEEKS = 4
TOP_NONMAIN_MAX = 1            # 상위 3위 안의 메인 외 상품 수 상한(메인 3종 비중 우선)
DEMAND_SCORE = {"신규 부상": 1.0, "급등": 1.0, "예상 밖 급상승": 1.0, "시즌 상승": 0.8, "상승": 0.65,
                "평탄": 0.35, "하락": 0.15, "검색 없음": 0.1}
GAP_SCORE = {"공백": 1.0, "경쟁 보통": 0.6, "수요 적음": 0.5, "포화": 0.3}
INTENT_ANGLE = {"청구": "사고 후 보상 받는 순간", "비교": "보장 범위·조건 비교",
                "가입": "가입 전 확인할 조건", "정보": "이 담보가 필요한 생활 속 상황"}
# 문구에 쓸 상황어는 실제 위험 상황만(임신·여성유방암 같은 상품 영역어는 '걱정될 때' 문장에 맞지 않는다)
RISK_RE = re.compile(r"누수|화재|사고|침수|동파|도난|분실|지연|결항|파손|부상|골절|수술|입원|치료|낙상|폭설|태풍|빙판|합의|벌금")


def _load(rel, default, root=ROOT):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def josa(word, with_final, without_final):
    """받침 유무로 조사 선택(을/를, 이/가, 은/는, 으로/로 — ㄹ받침은 '로')."""
    w = str(word or "").rstrip(")」』 ")
    ch = w[-1] if w else ""
    if not ("가" <= ch <= "힣"):
        return without_final
    final = (ord(ch) - 0xAC00) % 28
    if with_final == "으로" and final == 8:
        return "로"
    return with_final if final else without_final


def week_start(day):
    return day - dt.timedelta(days=day.weekday())


# ── 점수 요소 ─────────────────────────────────────────────
def demand_signal(pk, cov, demand, radar):
    """(점수, 상태, 근거, 급상승 키워드) — 담보 묶음·개별 키워드 층·트렌드 레이더 중 가장 강한 신호."""
    best, status, note, hot = 0.0, "", "", []
    for it in (demand or {}).get("items") or []:
        if it.get("product") != pk or it.get("coverage") != cov or it.get("tier") not in ("담보", "키워드"):
            continue
        st = it.get("status") or ""
        sc = DEMAND_SCORE.get(st, 0.1) * (0.6 if it.get("low_volume") else 1.0)
        if it.get("tier") == "키워드" and st in ("예상 밖 급상승", "시즌 상승", "상승"):
            hot.append(it.get("term") or "")
        if sc > best:
            chg = it.get("change_pct")
            best, status = sc, st
            note = f"{chr(39) + it.get('term', '') + chr(39) + ' ' if it.get('tier') == '키워드' else ''}{st}" \
                   f"{f' {chg:+.0f}%' if isinstance(chg, (int, float)) else ''}"
    for it in (radar or {}).get("items") or []:
        if it.get("status") in ("신규 부상", "급등") and it.get("coverage") == cov \
                and any(p.get("key") == pk for p in it.get("products") or []):
            best, status, note = 1.0, it["status"], f"트렌드 레이더 {it.get('term', '')} {it['status']}"
            hot.append(it.get("term") or "")
    return best, status, note, [h for h in dict.fromkeys(hot) if h]


def season_signal(pk, cov, seasonal, cov_row, today):
    """(점수, 시즌 태그) — 시즌 캘린더가 지금(1.0)·4주 안(0.7) 이 담보를 가리키면, 아니면 키워드 시즌 월(0.6)."""
    months_now = {today.month}
    months_soon = {(today + dt.timedelta(days=SEASON_LOOKAHEAD_DAYS)).month} - months_now
    best, tag = 0.2, ""
    hints = coverage_terms.load().get("season_hints", {}).get(pk) or {}
    for s in (seasonal or {}).get("seasonal", {}).get(pk) or []:
        m = set(s.get("m") or [])
        if not (m & (months_now | months_soon)):
            continue
        hay = " ".join([s.get("tag", "")] + list(s.get("kws") or []))
        if coverage_terms.coverage_for(pk, hay) == cov:
            weight = 1.0                       # 이 시즌의 대표 담보
        elif any(h and h in hay for h in hints.get(cov, [])):
            weight = 0.85                      # 한 시즌이 여러 담보를 가리킬 때(난방화재·동파 → 화재손해·누수)
        else:
            continue
        sc = (1.0 if m & months_now else 0.7) * weight
        if sc > best:
            best, tag = sc, s.get("tag", "")
    if best < 0.6:
        for k in (cov_row or {}).get("keywords") or []:
            for s in k.get("season") or []:
                if today.month in (s.get("m") or []) and best < 0.6:
                    best, tag = 0.6, s.get("tag", "")
    return best, tag


def volume_score(vol):
    return min(1.0, math.log10(max(vol, 1)) / 5)


# ── 담보별 소재 ───────────────────────────────────────────
def keywords_for(cov_row, hot):
    ins = [k["kw"] for k in sorted((cov_row or {}).get("keywords") or [], key=lambda k: -(k.get("vol") or 0))]
    sit = [k["kw"] for k in sorted((cov_row or {}).get("situations") or [], key=lambda k: -(k.get("vol") or 0))]
    return {"main": ins[:5], "rising": hot[:3], "situations": sit[:4]}


def top_intent(cov_row):
    intents = (cov_row or {}).get("intents") or {}
    return max(intents, key=intents.get) if intents else "정보"


def angle_for(cov, comp_row, season_tag, intent, situations, offers):
    parts = []
    state = (comp_row or {}).get("state", "")
    brands = (comp_row or {}).get("brands") or []
    if state == "공백":
        parts.append(f"경쟁사가 거의 다루지 않는 {cov} — 제목에 담보명을 직접 노출")
    elif state == "포화":
        parts.append(f"{cov}{josa(cov, '은', '는')} {len(brands)}개 사가 미는 중 — 담보명만 반복하지 말고 "
                     f"'{INTENT_ANGLE.get(intent, '필요한 상황')}' 각도로 차별")
    else:
        parts.append(f"{cov}{josa(cov, '을', '를')} '{INTENT_ANGLE.get(intent, '필요한 상황')}' 각도로")
    if season_tag:
        parts.append(f"{season_tag} 시기와 연결")
    if situations:
        parts.append(f"상황 키워드({', '.join(situations[:2])})로 공감")
    if offers:
        parts.append(f"경쟁 경품·할인({offers[0]}) 경쟁 대신 보장 내용으로")
    return " · ".join(parts)


def _context(season_tag, situations):
    if season_tag:
        return season_tag.split("(")[0].split("·")[0].strip() + " 시기"
    if situations:
        return situations[0]
    return ""


def sa_for(pk, pname, cov, season_tag, situations):
    """제목 1안 + 설명 2안. 설명은 coverage_terms.fit_sa(42~45자·담보명 뒤 (특약))."""
    titles = [f"{pname} {cov}", f"{cov} 보장", cov]
    title = ""
    for t in titles:
        marked = coverage_terms.mark_riders(t, pk)
        if len(marked) <= 15:
            title = marked
            break
    ctx = _context(season_tag, situations)
    focus = f"{cov} 보장"
    d1 = coverage_terms.fit_sa([
        f"{ctx}에 필요한 {focus}을 {pname}으로 {{pad}}준비할 수 있어요" if ctx else "",
        f"{ctx}에 필요한 {focus}을 {{pad}}준비할 수 있어요" if ctx else "",
        f"{pname} {focus}으로 예상치 못한 상황에 {{pad}}대비할 수 있어요",
        f"{focus}으로 예상치 못한 상황에 {{pad}}대비할 수 있어요",
        f"{focus}으로 예상치 못한 상황에도 {{pad}}든든하게 대비할 수 있어요",
    ], pk)
    sit = situations[0] if situations else ""
    d2 = coverage_terms.fit_sa([
        f"{sit} 걱정될 때 {focus}을 {pname}에 {{pad}}더할 수 있어요" if sit else "",
        f"{sit} 걱정될 때 {focus}을 {pname}으로 {{pad}}더할 수 있어요" if sit else "",
        f"{sit} 걱정될 때 {focus}을 {{pad}}더할 수 있어요" if sit else "",
        f"{pname}에 {focus}을 더해 필요한 순간에 {{pad}}대비할 수 있어요",
        f"{focus}을 더해 필요한 순간에 {{pad}}대비할 수 있어요",
        f"{focus}을 더해 꼭 필요한 순간에 {{pad}}든든하게 대비할 수 있어요",
        f"{focus}을 더해 예상치 못한 순간에도 {{pad}}든든하게 대비해요",
    ], pk)
    descs = [d for d in dict.fromkeys([d1, d2]) if d]
    return {"title": title, "descriptions": descs}


def topic_for(cov, intent, kws, season_tag, situations=()):
    """검색 의도별 질문형 파워콘텐츠 제목. 상황어가 담보를 되풀이하면 담보 중심 제목으로."""
    main_kw = (kws.get("main") or [cov])[0]
    sit = situations[0] if situations else ""
    ga, ro = josa(cov, "이", "가"), josa(cov, "으로", "로")
    if intent == "청구":
        head = f"{sit or main_kw} 때 {cov}{ro} 받을 수 있는 것"
    elif intent == "비교":
        head = f"{main_kw} 비교 — {cov} 보장 범위 보는 법"
    elif intent == "가입":
        head = f"{main_kw} 가입 전 {cov} 조건 체크포인트"
    elif sit:
        head = f"{sit} 상황, {cov}{ga} 필요한 이유와 보장 범위"
    else:
        head = f"{cov}{ga} 필요한 순간과 보장 범위 정리"
    if season_tag:
        head = f"{season_tag.split('(')[0]} | {head}"
    return {"title": head, "intent": intent, "season": season_tag,
            "outline": [f"{cov}{josa(cov, '이', '가')} 필요한 상황", "보장 조건·제외 사항(약관 기준)", "자주 묻는 질문", "가입·청구 절차"]}


# ── 우선순위 ──────────────────────────────────────────────
def plan_key(c):
    return f"{c['product']}|{c['coverage']}"


def history_from(prev, week):
    """직전 플랜 파일에서 지난 주들의 담보 목록(최근 주가 앞). 같은 주 재실행이면 그 주는 넣지 않는다."""
    hist = [h for h in (prev.get("history") or []) if h.get("week") and h.get("week") < week]
    if prev.get("week") and prev["week"] < week and prev.get("plan"):
        hist = [{"week": prev["week"], "items": [plan_key(p) for p in prev["plan"]]}] + hist
    seen, out = set(), []
    for h in sorted(hist, key=lambda h: h["week"], reverse=True):
        if h["week"] not in seen:
            seen.add(h["week"])
            out.append({"week": h["week"], "items": list(h.get("items") or [])})
    return out[:HISTORY_WEEKS]


def streak_of(key, history):
    n = 0
    for h in history:
        if key not in h["items"]:
            break
        n += 1
    return n


def candidates(cmap, demand, comp, radar, seasonal, products, today, history=()):
    names = {p.get("key"): p.get("name") for p in products.get("products", [])}
    # 문구용 짧은 상품명(임신·출산(태아)보험 → 태아보험): 검색 대표어가 '…보험'이고 더 짧으면 그것을 쓴다
    short = {p.get("key"): (p.get("serpKw") if str(p.get("serpKw") or "").endswith("보험")
                            and len(p["serpKw"]) < len(p.get("name") or "") else p.get("name"))
             for p in products.get("products", [])}
    main = set(products.get("main") or [])
    own_terms = coverage_terms.load().get("terms", {})
    out = []
    for pk, prod in (cmap.get("products") or {}).items():
        pname = names.get(pk) or prod.get("name") or pk
        comp_p = (comp.get("products") or {}).get(pk) or {}
        comp_cov = {c["coverage"]: c for c in comp_p.get("coverages") or []}
        for cov, row in (prod.get("coverages") or {}).items():
            if cov == cd.GENERAL:
                continue
            own = cov in own_terms.get(pk, [])
            if not own:
                continue
            vol = int(row.get("volume") or 0)
            d_sc, d_st, d_note, hot = demand_signal(pk, cov, demand, radar)
            s_sc, s_tag = season_signal(pk, cov, seasonal, row, today)
            if vol < MIN_VOLUME and d_sc < 0.65:     # 검색량이 작으면 시즌만으로는 올리지 않는다(급상승만 예외)
                continue
            c_row = comp_cov.get(cov)
            g_sc = GAP_SCORE.get((c_row or {}).get("state"), 0.5)
            demand_sc = 0.7 * d_sc + 0.3 * volume_score(vol)
            score = WEIGHTS["demand"] * demand_sc + WEIGHTS["gap"] * g_sc + WEIGHTS["season"] * s_sc
            if d_st in SURGE_STATUSES:
                score += SURGE_BONUS              # 갑작스러운 급상승은 이번 주에 바로 대응
            if pk in main:
                score *= MAIN_BONUS
            streak = streak_of(f"{pk}|{cov}", history)
            fatigue = 1.0 if d_st in SURGE_STATUSES else FATIGUE.get(min(streak, 2), 1.0)
            score *= fatigue
            seen_before = any(f"{pk}|{cov}" in h["items"] for h in history)
            kws = keywords_for(row, hot)
            intent = top_intent(row)
            out.append({
                "product": pk, "product_name": pname, "copy_name": short.get(pk) or pname, "coverage": cov, "main": pk in main,
                "score": round(min(score, 1.0) * 100), "volume": vol,
                "factors": {"demand": round(demand_sc, 2), "gap": g_sc, "season": round(s_sc, 2), "own": True,
                            "fatigue": fatigue},
                "rotation": {"streak": streak,
                             "status": f"{streak + 1}주 연속" if streak else ("재등장" if seen_before else "신규")},
                "demand_status": d_st or "평탄", "demand_note": d_note,
                "competition": {"state": (c_row or {}).get("state", "미수집"), "brands": (c_row or {}).get("brands") or []},
                "season": s_tag, "intent": intent, "keywords": kws,
                "_offers": [o["text"] for o in ((comp_p.get("changes") or {}).get("new_offers") or [])],
            })
    out.sort(key=lambda c: (-c["score"], -c["volume"]))
    return out


def pick(cands, top_n=TOP_N, per_product=PER_PRODUCT, main=()):
    """상위 top_n. 메인 상품은 후보가 있으면 1자리씩 보장하고, 상위 3위 안의 메인 외 상품은 TOP_NONMAIN_MAX까지."""
    main = set(main)
    chosen, per = [], {}

    def take(c):
        chosen.append(c)
        per[c["product"]] = per.get(c["product"], 0) + 1

    for pk in [m for m in dict.fromkeys(c["product"] for c in cands) if m in main]:
        if len(chosen) < top_n:
            take(next(c for c in cands if c["product"] == pk))
    for c in cands:
        if len(chosen) >= top_n:
            break
        if c in chosen or per.get(c["product"], 0) >= per_product:
            continue
        take(c)
    pool = sorted(chosen, key=lambda c: cands.index(c))
    if not main:
        return pool
    out = []
    while pool:
        nonmain_top = sum(1 for c in out if c["product"] not in main)
        c = pool[0]
        if len(out) < 3 and c["product"] not in main and nonmain_top >= TOP_NONMAIN_MAX:
            c = next((x for x in pool if x["product"] in main), c)
        out.append(c)
        pool.remove(c)
    return out


def build(root=ROOT, today=None):
    today = today or dt.datetime.now(KST).date()
    cmap = _load(cd.MAP_REL, {}, root)
    demand = _load(cd.DEMAND_REL, {}, root)
    comp = _load(COMP_REL, {}, root)
    radar = _load(RADAR_REL, {}, root)
    seasonal = _load(SEASONAL_REL, {}, root)
    products = _load(PRODUCTS_REL, {}, root)
    week = week_start(today).isoformat()
    history = history_from(_load(OUT_REL, {}, root), week)
    cands = candidates(cmap, demand, comp, radar, seasonal, products, today, history)
    plan = []
    for rank, c in enumerate(pick(cands, main=products.get("main") or []), 1):
        offers = c.pop("_offers")
        # 문구 맥락용 상황어 — 담보명이 들어 있으면 (특약) 표기가 단어 중간에 끼고 담보를 되풀이하므로 뺀다
        sit = [w for w in c["keywords"]["situations"]
               if coverage_terms.mark_riders(w, c["product"]) == w and cd._core(c["coverage"]) not in w
               and RISK_RE.search(w)]
        comp_row = {"state": c["competition"]["state"], "brands": c["competition"]["brands"]}
        plan.append({
            "rank": rank, **c,
            "angle": angle_for(c["coverage"], comp_row, c["season"], c["intent"], sit, offers),
            "sa": sa_for(c["product"], c["copy_name"], c["coverage"], c["season"], sit),
            "powercontent": topic_for(c["coverage"], c["intent"], c["keywords"], c["season"], sit),
        })
    for c in cands:
        c.pop("_offers", None)
    heat = {}
    for c in cands:
        heat.setdefault(c["product"], []).append({"coverage": c["coverage"], "score": c["score"],
                                                  "competition": c["competition"]["state"], "demand": c["demand_status"]})
    return {
        "_comment": "이번 주 소재 플랜(weekly_plan.py). 우선순위 = 수요×경쟁 공백×시즌 적합×자사 담보. SA 후보는 1차 자동 검수 "
                    "결과(review)를 붙이며 심의 승인이 아니다 — 최신 상품자료·약관·준법감시인·손해보험협회 심의 필수. "
                    "검색량·입찰가는 광고 플랫폼에서 확정. 경쟁사 문구는 근거로만 쓰고 복제하지 않는다.",
        "generated": today.isoformat(),
        "week": week,
        "inputs": {"demand": demand.get("asof", ""), "competitor": comp.get("asof", ""),
                   "map": cmap.get("asof", ""), "radar": radar.get("asof", "")},
        "weights": WEIGHTS,
        "plan": plan,
        "changes": changes_vs(plan, history),
        "history": history,
        "heat": heat,
    }


def changes_vs(plan, history):
    """지난주 플랜 대비 새로 들어온·계속 유지·빠진 담보."""
    if not history:
        return {"since": "", "new": [], "kept": [], "dropped": []}
    last = history[0]["items"]
    now = [plan_key(p) for p in plan]
    label = lambda k: k.split("|", 1)[1]   # noqa: E731
    return {"since": history[0]["week"],
            "new": [label(k) for k in now if k not in last],
            "kept": [label(k) for k in now if k in last],
            "dropped": [label(k) for k in last if k not in now]}


# ── 텔레그램 요약 ─────────────────────────────────────────
REVIEW_MARK = {"auto_clear": "✅", "manual_review": "👀", "needs_disclosure": "⚠️", "needs_evidence": "⚠️", "blocked": "⛔"}


def format_telegram(result):
    e = html.escape
    lines = [f"<b>📋 이번 주 소재 플랜</b> ({e(result['week'])} 주)", ""]
    ch = result.get("changes") or {}
    if ch.get("since"):
        lines.append(e(f"지난주 대비 신규 {len(ch['new'])} · 유지 {len(ch['kept'])} · 빠짐 {len(ch['dropped'])}"))
        lines.append("")
    for p in result["plan"][:6]:
        comp = p["competition"]
        rot = (p.get("rotation") or {}).get("status", "")
        mark = " 🆕" if rot == "신규" else (f" ↻{rot}" if rot.endswith("연속") else "")
        lines.append(f"<b>{p['rank']}. {e(p['product_name'])} · {e(p['coverage'])}</b> ({p['score']}점){e(mark)}")
        bits = [p.get("demand_note") or p["demand_status"], f"경쟁 {comp['state'].replace('경쟁 ', '')}"]
        if p.get("season"):
            bits.append(p["season"])
        lines.append("  " + e(" · ".join(b for b in bits if b)))
        lines.append("  키워드 " + e(", ".join(p["keywords"]["main"][:3] + p["keywords"]["rising"][:1])))
        sa = p["sa"]
        if sa.get("descriptions"):
            rv = (sa.get("review") or [{}])[0].get("status", "")
            lines.append(f"  SA {REVIEW_MARK.get(rv, '')} {e(sa['title'])} / {e(sa['descriptions'][0])}")
        lines.append("  콘텐츠 " + e(p["powercontent"]["title"]))
        lines.append("")
    lines.append("자동 검수는 심의 승인이 아닙니다. 상품자료·준법·협회 심의 후 집행하세요.")
    lines.append(f'<a href="{HUB}">대시보드에서 전체 보기·엑셀 받기</a>')
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--telegram", action="store_true", help="플랜 요약 텔레그램(WEEKLY_PLAN_SEND=1일 때만 실제 발송)")
    args = ap.parse_args(argv)
    if args.telegram:
        result = _load(OUT_REL, {})
        if not result.get("plan"):
            print("플랜 없음 — 발송 생략")
            return 0
        msg = format_telegram(result)
        if os.environ.get("WEEKLY_PLAN_SEND") == "1":
            import trend_radar as tr
            print("텔레그램 발송", "완료" if tr.send_telegram(msg) else "실패")
        else:
            print(msg)
            print("(dry-run — WEEKLY_PLAN_SEND=1일 때 발송)")
        return 0
    result = build()
    os.makedirs(os.path.join(ROOT, os.path.dirname(OUT_REL)), exist_ok=True)
    with open(os.path.join(ROOT, OUT_REL), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"✔ {OUT_REL} · {result['week']} 주 · 우선순위 {len(result['plan'])}건")
    for p in result["plan"]:
        print(f"  {p['rank']}. {p['product_name']} · {p['coverage']} {p['score']}점 "
              f"(수요 {p['factors']['demand']} · 공백 {p['factors']['gap']} · 시즌 {p['factors']['season']}) "
              f"| {p['sa']['title']} | {' / '.join(p['sa']['descriptions'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
