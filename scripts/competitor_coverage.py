#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""경쟁사 검색광고 소재 — 담보 단위 분석(포화·공백·주간 변화).

주 2회(월·목) scripts/capture_coverage_serp.mjs 가 상품 대표어 + 담보 상위 키워드를
네이버 PC·모바일로 열어 파워링크 광고 문구(텍스트)만 수집한다. 이 스크립트는

  --plan            수집할 키워드 목록(JSON)을 출력 — capture_coverage_serp.mjs 가 읽는다
  --ingest FILE     수집 결과를 정규화·담보 태깅해 serp/coverage_observations.json 에 누적하고 분석
  (인자 없음)       누적 관측만으로 다시 분석

분석 결과 data/trends/competitor-coverage.json:
  - 상품 × 담보: 언급 경쟁사 수, 광고 수, 검색량(담보 키워드 맵), 수요 상태(담보별 수요) → 포화 / 경쟁 보통 / 공백 / 수요 적음
  - 주간 변화(최근 수집 vs 6일 이상 앞선 수집): 새로 민 담보, 빠진 담보, 새 프로모션·경품·가격 표현, 신규·이탈 광고주

경쟁사 공개 광고 문구만 다룬다(PII·영업비밀 없음). 문구는 무엇을 미는지 판단하는 근거로만 쓰고 복제하지 않는다.
대시보드 산출물에는 광고주·담보·짧은 프로모션 표현만 담는다. 표준 라이브러리만 사용.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coverage_demand as cd  # noqa: E402
import coverage_terms  # noqa: E402
import serp_observation_agent as soa  # noqa: E402

ROOT = cd.ROOT
KST = cd.KST
OBS_REL = "serp/coverage_observations.json"
OUT_REL = "data/trends/competitor-coverage.json"
PRODUCTS_REL = "data/products.json"
KEEP_DAYS = 35                # 관측 보관 기간(주 2회 × 5주)
PER_PRODUCT = 4               # 상품별 담보 키워드 수(대표어 제외)
PLAN_MIN_VOL = 50             # 담보 월 검색량이 이보다 작으면 수집하지 않는다
BASELINE_GAP_DAYS = 6         # 주간 비교 기준: 최신 수집보다 6일 이상 앞선 가장 최근 수집
SATURATED_BRANDS = 3
TEXT_MAX = 90
# 텔레그램 알림 — 광고 로테이션 노이즈를 거르려고 '최근 14일 어느 수집에도 없던' 주요 보험사 소구·프로모션만,
# 같은 항목은 14일에 한 번.
ALERT_LOOKBACK_DAYS = 14
ALERT_MIN_PRIOR_RUNS = 2
ALERT_COOLDOWN_DAYS = 14
ALERT_PER_PRODUCT = 3
HUB = "https://imsplendid8.github.io/CM-CMO/"

# 보험사·보험 비교 광고만 소구 분석에 쓴다(형사합의금 키워드의 법무법인 광고 등 제외).
INSURER_RE = re.compile(r"보험|손보|화재|생명|insur|라이프|life|fire|다이렉트|direct", re.I)
NON_INSURER_RE = re.compile(r"법무법인|변호사|법률사무소|law|모두닥|숨고|치과의원|병원", re.I)
BRAND_CANON = (
    (r"DB\s*생명|dblife", "DB생명"),
    (r"KB\s*손해|kbinsure|kbinsdirect|^KB", "KB손해보험"),
    (r"DB\s*손해|directdb|directidb|idbins|^DB", "DB손해보험"),
    (r"삼성화재|samsungfire", "삼성화재"),
    (r"현대해상|hi\.co\.kr|hicar|hyundai", "현대해상"),
    (r"메리츠|meritz", "메리츠화재"),
    (r"롯데손해|lotteins", "롯데손해보험"),
    (r"흥국화재|heungkuk", "흥국화재"),
    (r"농협손해|NH손해|nhfire", "NH농협손해보험"),
    (r"하나손해|hanainsure", "하나손해보험"),
    (r"AXA|악사", "AXA손해보험"),
    (r"카카오페이|kakaopay", "카카오페이손해보험"),
    (r"신한\s*EZ|shinhanez", "신한EZ손해보험"),
    (r"MG\s*손해|mggeneral", "MG손해보험"),
    (r"라이나|lina", "라이나생명"),
    (r"^AIA|aia\.co", "AIA생명"),
    (r"삼성생명|samsunglife", "삼성생명"),
    (r"교보|kyobo", "교보생명"),
    (r"우체국|epostbank|epost", "우체국보험"),
    (r"처브|chubb", "처브라이프"),
)
GIFT_RE = re.compile(r"(신세계\s*상품권|백화점\s*상품권|상품권|네이버\s*페이(?:\s*포인트)?|N\s*페이|포인트|기프티콘|캐시백)"
                     r"[^.!?\n]{0,15}?(최대\s*[\d,.]+\s*만?\s*원)")
GIFT_AFTER_RE = re.compile(r"(최대\s*[\d,.]+\s*만?\s*원)\s*(상품권|혜택|증정|포인트)")
DISCOUNT_RE = re.compile(r"((?:자동차보험\s*(?:고객|가입자)\S?\s*)?(?:보장보험료\s*)?[\d.]+\s*%\s*할인)")
MONTHLY_RE = re.compile(r"월\s*[\d,]+\s*원(?:\s*이상|대)?")
FEE_RE = re.compile(r"판매\s*수수료\s*0\s*원|수수료\s*없이")
SHORT_OFFER_RE = re.compile(r"할인|이벤트|증정|혜택")


def _load(rel, default, root=ROOT):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _today():
    return dt.datetime.now(KST).date()


def _d(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def canon_brand(brand, domain=""):
    text = f"{brand} {domain}"
    for pattern, name in BRAND_CANON:
        if re.search(pattern, text, re.I):
            return name
    return soa._clean(brand) or soa._clean(domain)


# ── 수집 계획 ─────────────────────────────────────────────
def plan(cmap, products, per_product=PER_PRODUCT, min_vol=PLAN_MIN_VOL):
    """상품 대표어 1개 + 검색량 상위 담보의 대표 키워드 → [{product, keyword, coverage}]."""
    names = {p.get("key"): p.get("serpKw") or p.get("name") for p in products}
    out = []
    for pk, prod in (cmap.get("products") or {}).items():
        main = names.get(pk) or prod.get("name")
        if not main:
            continue
        out.append({"product": pk, "keyword": main, "coverage": cd.PRODUCT_ALL})
        covs = [(c, v) for c, v in (prod.get("coverages") or {}).items()
                if c != cd.GENERAL and (v.get("volume") or 0) >= min_vol]
        covs.sort(key=lambda cv: -(cv[1].get("volume") or 0))
        seen = {cd._nospace(main)}
        for cov, row in covs[:per_product]:
            kws = [k for k in row.get("keywords") or [] if k.get("kind") == "보험"] or row.get("keywords") or []
            kw = next((k["kw"] for k in kws if cd._nospace(k.get("kw")) not in seen), "")
            if kw:
                seen.add(cd._nospace(kw))
                out.append({"product": pk, "keyword": kw, "coverage": cov})
    return out


# ── 담보 태깅 ─────────────────────────────────────────────
def tag_patterns(pk, rules, cmap=None):
    """(패턴, 담보) — 담보명·담보 핵심어(3자 이상)·키워드 별칭·광고 동의어. 긴 패턴 우선."""
    terms = list(coverage_terms.load().get("terms", {}).get(pk, []))
    mapped = [c for c in ((cmap or {}).get("products", {}).get(pk, {}).get("coverages") or {}) if c != cd.GENERAL]

    def canonical(term):
        # 담보 사전의 변형(변호사선임 ↔ 변호사선임비용)은 키워드 맵에 있는 이름으로 모은다
        if term in mapped:
            return term
        return next((m for m in mapped if m.startswith(term) or term.startswith(m) or m.endswith(term)), term)

    pats = {}
    for t in terms + mapped:
        c = canonical(t)
        pats.setdefault(cd._nospace(t), c)
        core = cd._core(t)
        if len(core) >= 3:
            pats.setdefault(core, c)
    prod_rules = (rules or {}).get("products", {}).get(pk, {})
    for word, term in {**(prod_rules.get("aliases") or {}), **(prod_rules.get("ad_synonyms") or {})}.items():
        pats.setdefault(cd._nospace(word), canonical(term))
    return sorted(pats.items(), key=lambda kv: -len(kv[0]))


def tag_coverages(text, patterns):
    """광고 문구에서 담보를 찾는다. 이미 잡힌 긴 담보 안의 짧은 담보(일상배상책임 ⊃ 배상책임)는 다시 세지 않는다."""
    s = cd._nospace(text)
    taken, found = [], []
    for pat, cov in patterns:
        start = s.find(pat)
        while start >= 0:
            span = (start, start + len(pat))
            if not any(a < span[1] and span[0] < b for a, b in taken):
                taken.append(span)
                if cov not in found:
                    found.append(cov)
            start = s.find(pat, start + 1)
    return found


def _tidy(t):
    t = soa._clean(t)
    t = re.sub(r"N\s*페이|네이버\s*페이", "네이버페이", t)
    t = re.sub(r"(\d)\s+(만?\s*원|%)", r"\1\2", t)
    t = re.sub(r"만\s+원", "만원", t)
    t = re.sub(r"(고객|가입자)[은는]", r"\1", t)
    t = re.sub(r"(신세계|백화점)\s*상품권", r"\1상품권", t)
    t = re.sub(r"네이버페이\s*포인트", "네이버페이", t)
    t = re.sub(r"최대\s*", "최대 ", t)
    t = re.sub(r"%\s*할인", "% 할인", t)
    t = re.sub(r"원\s*이상", "원 이상", t)
    return t


def offers_of(text, extensions=()):
    """프로모션·경품·가격 표현을 짧은 표준 토큰으로(예: '신세계상품권 최대 3만원', '자동차보험 고객 7% 할인')."""
    out = []

    def add(t):
        t = _tidy(t)
        if t and t not in out:
            out.append(t)

    for m in GIFT_RE.finditer(text):
        add(f"{m.group(1)} {m.group(2)}")
    if not GIFT_RE.search(text):
        for m in GIFT_AFTER_RE.finditer(text):
            add(f"{m.group(2)} {m.group(1)}")
    for m in DISCOUNT_RE.finditer(text):
        add(m.group(1))
    for m in MONTHLY_RE.finditer(text):
        add(m.group(0))
    if FEE_RE.search(text):
        add("판매수수료 0원")
    for ext in extensions or ():
        ext = soa._clean(ext)
        if len(ext) <= 12 and SHORT_OFFER_RE.search(ext) and not any(ext in o for o in out):
            add(cd._nospace(ext))
    return out[:6]


# ── 정규화·누적 ───────────────────────────────────────────
def normalize(dom_rows, products, rules, cmap=None):
    special = {p.get("key"): list(p.get("special") or []) for p in products}
    patterns = {}
    out, index = [], {}
    for row in dom_rows or []:
        if row.get("kind") != "powerlink":
            continue
        pk, date = row.get("product"), str(row.get("date") or "")[:10]
        device = "mobile" if row.get("device") == "mobile" else "pc"
        keyword = soa._clean(row.get("keyword"))
        if not pk or not _d(date):
            continue
        ads = soa.split_raw_lines(row.get("lines")) if row.get("raw") else [row]
        for ad in ads:
            obs = soa.normalize_ad(ad, pk, date, keyword, special.get(pk, []))
            if not obs:
                continue
            ext = list((obs.get("extensions") or {}).get("sitelinks") or []) + list((obs.get("extensions") or {}).get("promotions") or [])
            text = " ".join([obs["title"], obs["desc"]] + ext)
            who = f"{obs['brand']} {obs.get('domain', '')}"
            if NON_INSURER_RE.search(who) or not INSURER_RE.search(f"{who} {obs['title']}"):
                continue
            if pk not in patterns:
                patterns[pk] = tag_patterns(pk, rules, cmap)
            brand = canon_brand(obs["brand"], obs.get("domain", ""))
            key = (date, pk, device, brand, obs["title"], obs["desc"])
            if key in index:
                hit = index[key]
                if keyword and keyword not in hit["keywords"]:
                    hit["keywords"].append(keyword)
                continue
            item = {
                "date": date, "product": pk, "device": device, "brand": brand,
                "keywords": [keyword] if keyword else [], "rank": int(ad.get("rank") or obs.get("rank") or 0),
                "title": obs["title"][:TEXT_MAX], "desc": obs["desc"][:TEXT_MAX],
                "coverages": tag_coverages(text, patterns[pk]), "offers": offers_of(text, ext),
                "cta": obs.get("cta", ""),
            }
            index[key] = item
            out.append(item)
    return out


def merge(existing, new_rows, today, keep_days=KEEP_DAYS):
    """새 수집이 있는 (날짜, 상품, 기기)는 교체, 보관 기간이 지난 행은 정리."""
    refreshed = {(o["date"], o["product"], o["device"]) for o in new_rows}
    cutoff = today - dt.timedelta(days=keep_days)
    kept = [o for o in existing or [] if (o.get("date"), o.get("product"), o.get("device")) not in refreshed
            and (_d(o.get("date")) or cutoff) >= cutoff]
    rows = kept + list(new_rows)
    rows.sort(key=lambda o: (o["date"], o["product"], o["device"], o.get("rank") or 0))
    return rows


# ── 분석 ──────────────────────────────────────────────────
def _runs(rows, pk):
    return sorted({o["date"] for o in rows if o["product"] == pk})


def baseline_date(dates, latest, gap=BASELINE_GAP_DAYS):
    """주간 비교 기준일 — 최신보다 gap일 이상 앞선 가장 최근 수집, 없으면 직전 수집."""
    ld = _d(latest)
    older = [d for d in dates if d < latest]
    weekly = [d for d in older if (ld - _d(d)).days >= gap]
    return (weekly or older or [""])[-1]


def classify(volume, mentions, total):
    """포화 = 3개 사 이상이 밀고 광고주 4곳 중 1곳 이상 / 공백 = 수요는 있는데 1개 사 이하."""
    if mentions >= SATURATED_BRANDS and mentions * 4 >= max(total, 1):
        return "포화"
    if volume < cd.GROUP_MIN_VOL:
        return "수요 적음"
    if mentions <= 1:
        return "공백"
    return "경쟁 보통"


def _appeals(rows):
    return {(o["brand"], c) for o in rows for c in o.get("coverages") or []}


def _offers(rows):
    return {(o["brand"], t) for o in rows for t in o.get("offers") or []}


def analyze(rows, cmap, demand, products):
    names = {p.get("key"): p.get("name") for p in products}
    status = {(i.get("product"), i.get("coverage")): i for i in (demand or {}).get("items") or [] if i.get("tier") == "담보"}
    out, asof = {}, ""
    for pk in sorted({o["product"] for o in rows}):
        dates = _runs(rows, pk)
        latest = dates[-1]
        base = baseline_date(dates, latest)
        asof = max(asof, latest)
        cur = [o for o in rows if o["product"] == pk and o["date"] == latest]
        prev = [o for o in rows if o["product"] == pk and o["date"] == base] if base else []
        brands = sorted({o["brand"] for o in cur})
        prod_map = (cmap.get("products") or {}).get(pk, {})
        covs = [c for c in (prod_map.get("coverages") or {}) if c != cd.GENERAL]
        for c in (c for o in cur for c in o.get("coverages") or []):
            if c not in covs:
                covs.append(c)
        cov_rows = []
        for cov in covs:
            vol = int(((prod_map.get("coverages") or {}).get(cov) or {}).get("volume") or 0)
            hit = [o for o in cur if cov in (o.get("coverages") or [])]
            mention = sorted({o["brand"] for o in hit})
            prev_mention = sorted({o["brand"] for o in prev if cov in (o.get("coverages") or [])})
            d = status.get((pk, cov)) or {}
            cov_rows.append({
                "coverage": cov, "volume": vol, "brands": mention, "ads": len(hit),
                "devices": sorted({o["device"] for o in hit}),
                "state": classify(vol, len(mention), len(brands)),
                "prev_brands": len(prev_mention) if base else None,
                "demand_status": d.get("status", ""), "demand_change_pct": d.get("change_pct"),
            })
        order = {"공백": 0, "경쟁 보통": 1, "포화": 2, "수요 적음": 3}
        cov_rows.sort(key=lambda r: (order[r["state"]], -r["volume"]))
        changes = None
        if base:
            now_a, prev_a = _appeals(cur), _appeals(prev)
            now_o, prev_o = _offers(cur), _offers(prev)
            prev_brands = {o["brand"] for o in prev}
            changes = {
                "new_appeals": [{"brand": b, "coverage": c} for b, c in sorted(now_a - prev_a)
                                if b in prev_brands],   # 새 광고주의 담보는 '신규 광고주'로 따로 보인다
                "dropped_appeals": [{"brand": b, "coverage": c} for b, c in sorted(prev_a - now_a)
                                    if b in set(brands)],
                "new_offers": [{"brand": b, "text": t} for b, t in sorted(now_o - prev_o) if b in prev_brands][:10],
                "dropped_offers": [{"brand": b, "text": t} for b, t in sorted(prev_o - now_o) if b in set(brands)][:10],
                "new_brands": sorted(set(brands) - prev_brands),
                "dropped_brands": sorted(prev_brands - set(brands)),
            }
        out[pk] = {
            "name": names.get(pk) or prod_map.get("name") or pk,
            "latest": latest, "baseline": base,
            "brands": brands, "ads": len(cur),
            "devices": {dv: len([o for o in cur if o["device"] == dv]) for dv in ("pc", "mobile")},
            "keywords": sorted({k for o in cur for k in o.get("keywords") or []}),
            "coverages": cov_rows,
            "gaps": [r["coverage"] for r in cov_rows if r["state"] == "공백"],
            "saturated": [r["coverage"] for r in cov_rows if r["state"] == "포화"],
            "changes": changes,
        }
    return {"asof": asof, "products": out}


# ── 경쟁 변화 알림 ─────────────────────────────────────────
MAJOR_BRANDS = {name for _, name in BRAND_CANON}


def alerts_of(rows, products, main=(), own_terms=None, log=None, today=None,
              lookback=ALERT_LOOKBACK_DAYS, cooldown=ALERT_COOLDOWN_DAYS):
    """주요 보험사가 최근 lookback일 어느 수집에도 없던 담보 소구·프로모션을 새로 띄웠을 때만 알림 후보.

    반환 (alerts, log) — log는 {키: 마지막 알림일}이며 cooldown일 안의 같은 키는 다시 알리지 않는다.
    자사 담보(coverage_terms)에 없는 담보 소구는 대응할 수 없으므로 뺀다.
    """
    today = today or _today()
    own_terms = own_terms if own_terms is not None else coverage_terms.load().get("terms", {})
    names = {p.get("key"): p.get("name") for p in products}
    log = {k: v for k, v in (log or {}).items() if (today - _d(v)).days < cooldown}
    out = []
    for pk in sorted({o["product"] for o in rows}, key=lambda k: (k not in main, k)):
        dates = _runs(rows, pk)
        latest = dates[-1]
        prior = [d for d in dates[:-1] if (_d(latest) - _d(d)).days <= lookback]
        if len(prior) < ALERT_MIN_PRIOR_RUNS:
            continue
        cur = [o for o in rows if o["product"] == pk and o["date"] == latest and o["brand"] in MAJOR_BRANDS]
        old = [o for o in rows if o["product"] == pk and o["date"] in prior]
        own = set(own_terms.get(pk, []))
        items = []
        for b, c in sorted(_appeals(cur) - _appeals(old)):
            if c in own:
                items.append({"kind": "소구", "brand": b, "coverage": c, "key": f"{pk}|소구|{b}|{c}"})
        for b, t in sorted(_offers(cur) - _offers(old)):
            items.append({"kind": "프로모션", "brand": b, "text": t, "key": f"{pk}|프로모션|{b}|{t}"})
        fresh = [i for i in items if i["key"] not in log]
        picked = ([i for i in fresh if i["kind"] == "소구"][:ALERT_PER_PRODUCT]
                  + [i for i in fresh if i["kind"] == "프로모션"][:ALERT_PER_PRODUCT])
        for i in picked:
            log[i["key"]] = today.isoformat()
        if picked:
            out.append({"product": pk, "name": names.get(pk) or pk, "main": pk in main, "date": latest,
                        "items": [{k: v for k, v in i.items() if k != "key"} for i in picked]})
    return out, dict(sorted(log.items()))


def format_telegram(result):
    import html
    e = html.escape
    alerts = result.get("alerts") or []
    if not alerts:
        return ""
    cov_state = {(pk, c["coverage"]): c for pk, p in (result.get("products") or {}).items() for c in p.get("coverages") or []}
    lines = [f"<b>🥊 경쟁 소구 변화</b> ({e(result.get('asof') or '')} 수집)", ""]
    for a in alerts:
        lines.append(f"<b>{'⭐ ' if a.get('main') else ''}{e(a['name'])}</b>")
        for i in a["items"]:
            if i["kind"] == "소구":
                st = cov_state.get((a["product"], i["coverage"])) or {}
                tail = f" (지금 {len(st.get('brands') or [])}개 사 · {st.get('state', '')})" if st else ""
                lines.append(f"  • {e(i['brand'])} — {e(i['coverage'])} 소구 시작{e(tail)}")
            else:
                lines.append(f"  • {e(i['brand'])} — 프로모션 '{e(i['text'])}'")
        lines.append("")
    lines.append("최근 14일 수집에 없던 주요 보험사 항목만. 경쟁 문구는 판단 근거로만 쓰고 복제하지 않습니다.")
    lines.append(f'<a href="{HUB}">대시보드 · 경쟁 소구 담보별</a>')
    return "\n".join(lines)


# ── 파일 입출력 ───────────────────────────────────────────
def _write_obs(path, obj):
    rows = obj.get("observations") or []
    head = {k: v for k, v in obj.items() if k != "observations"}
    body = ",\n".join(" " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2] + ',\n "observations": [\n' + body + "\n ]\n}\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def run(root=ROOT, ingest=None, today=None):
    today = today or _today()
    products = _load(PRODUCTS_REL, {}, root).get("products", [])
    cmap = _load(cd.MAP_REL, {}, root)
    rules = cd.load_rules(root)
    store = _load(OBS_REL, {}, root)
    rows = store.get("observations") or []
    added = 0
    if ingest:
        with open(ingest, encoding="utf-8") as f:
            dom = json.load(f)
        new_rows = normalize(dom.get("observations") or [], products, rules, cmap)
        added = len(new_rows)
        rows = merge(rows, new_rows, today)
        _write_obs(os.path.join(root, OBS_REL), {
            "_comment": "경쟁사 파워링크(PC·모바일) 담보 키워드 관측 — capture_coverage_serp.mjs 수집, "
                        "competitor_coverage.py 정규화·담보 태깅. 자사 광고·비보험 광고 제외. 공개 광고 문구만 담으며 "
                        "무엇을 미는지 판단하는 근거로만 쓰고 복제하지 않는다.",
            "asof": max([o["date"] for o in rows], default=""),
            "keep_days": KEEP_DAYS, "observations": rows,
        })
    result = analyze(rows, cmap, _load(cd.DEMAND_REL, {}, root), products)
    prev_out = _load(OUT_REL, {}, root)
    if ingest and added:
        alerts, log = alerts_of(rows, products, main=_load(PRODUCTS_REL, {}, root).get("main") or [],
                                log=prev_out.get("alert_log"), today=today)
    else:   # 새 수집이 없으면 알림 상태를 그대로 둔다(재실행으로 같은 알림이 다시 나가지 않게)
        alerts, log = [], prev_out.get("alert_log") or {}
    result = {
        "_comment": "경쟁사 검색광고 소재의 담보 단위 분석 — 상품 × 담보별 언급 경쟁사·포화/공백·주간 변화. "
                    "competitor_coverage.py가 생성. 광고주·담보·짧은 프로모션 표현만 담는다(문구 복제 금지).",
        "generated": today.isoformat(), **result,
        "alerts": alerts, "alert_log": log,
    }
    with open(os.path.join(root, OUT_REL), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return result, added


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", action="store_true", help="수집 키워드 목록(JSON) 출력")
    ap.add_argument("--ingest", help="capture_coverage_serp.mjs 수집 결과 파일")
    ap.add_argument("--telegram", action="store_true", help="새 경쟁 변화 알림 발송(COMP_ALERT_SEND=1일 때만 실제 발송)")
    args = ap.parse_args(argv)
    if args.telegram:
        msg = format_telegram(_load(OUT_REL, {}))
        if not msg:
            print("새 경쟁 변화 없음 — 발송 생략")
        elif os.environ.get("COMP_ALERT_SEND") == "1":
            import trend_radar as tr
            print("텔레그램 발송", "완료" if tr.send_telegram(msg) else "실패")
        else:
            print(msg)
            print("(dry-run — COMP_ALERT_SEND=1일 때 발송)")
        return 0
    if args.plan:
        products = _load(PRODUCTS_REL, {}).get("products", [])
        print(json.dumps(plan(_load(cd.MAP_REL, {}), products), ensure_ascii=False))
        return 0
    result, added = run(ingest=args.ingest)
    prods = result["products"]
    print(f"✔ {OUT_REL} · 기준 {result['asof'] or '-'} · 상품 {len(prods)} · 이번 관측 {added}건")
    for p in prods.values():
        ch = p.get("changes") or {}
        print(f"  {p['name']}: 광고주 {len(p['brands'])} · 공백 {', '.join(p['gaps']) or '-'} · 포화 {', '.join(p['saturated']) or '-'}"
              f" · 새 소구 {len(ch.get('new_appeals') or [])} · 새 프로모션 {len(ch.get('new_offers') or [])}")
    if args.ingest and added == 0:
        print("⚠ 담보 키워드 파워링크 0건 — 네이버 마크업 변경 가능성")
    return 0


if __name__ == "__main__":
    sys.exit(main())
