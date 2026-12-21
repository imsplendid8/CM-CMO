#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""뉴스 클리핑 — 카테고리별 최신 뉴스를 날짜별로 적립(하루 2회: 09·13시).

출력:
  data/clips/<YYYY-MM-DD>.json   — 그날의 클리핑(카테고리별 items + 일 요약). 같은 날 재실행 시 병합·dedup.
  data/clips/index.json          — 날짜 목록 + 일/월 집계(뉴스툴 아카이브·날짜검색·월요약용).

- 네이버 검색 API(개발자센터) 사용: 환경변수 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET.
- 이 샌드박스는 외부망 차단 → 실행은 GitHub Actions(news-clip.yml). 로컬 미리보기는 --sample.
- 공개 뉴스 헤드라인·링크만 저장(데이터 거버넌스).
"""
import os, sys, json, re, time, datetime, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from scripts.io_utils import atomic_json_write
except ModuleNotFoundError:  # python scripts/clip_news.py
    from io_utils import atomic_json_write

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIPS = os.path.join(ROOT, "data", "clips")
ID = os.environ.get("NAVER_CLIENT_ID", "").strip()
SECRET = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
KST = datetime.timezone(datetime.timedelta(hours=9))
NOW = datetime.datetime.now(KST)
TODAY = NOW.strftime("%Y-%m-%d")
PART = "오전" if NOW.hour < 12 else "오후"
KEEP_DAYS = 30   # 아카이브 보관 기간 — 최신 30일치만 유지(이전 일자 파일은 정리)

# 상품 카테고리(products.json) + 업계·경쟁사
def load_cats():
    p = json.load(open(os.path.join(ROOT, "data", "products.json"), encoding="utf-8"))
    items = p if isinstance(p, list) else p.get("products", [])
    cats = [{"key": x["key"], "name": x["name"], "q": x.get("newsQuery") or x.get("serpKw") or x["name"],
             "special": x.get("special") or []} for x in items]
    cats += [
        {"key": "ind_biz", "name": "손보업계 전반", "q": "손해보험"},
        {"key": "ind_samsung", "name": "삼성화재", "q": "삼성화재"},
        {"key": "ind_db", "name": "DB손해보험", "q": "DB손해보험"},
        {"key": "ind_hyundai", "name": "현대해상", "q": "현대해상"},
        {"key": "ind_kb", "name": "KB손해보험", "q": "KB손해보험"},
        {"key": "ind_meritz", "name": "메리츠화재", "q": "메리츠화재"},
    ]
    return cats

# ── 관련도 필터 ──
# 네이버 뉴스 검색은 질의어를 느슨하게 맞춰('골프보험' → 골프코스 칼럼·무역 기사) 노이즈가 많다.
# 제목·설명문에 카테고리 단어가 있고(상품은 보험 맥락 단어도 함께) 있어야 남긴다.
FETCH = 40          # 필터 전에 넉넉히 받고
KEEP = 10           # 걸러낸 뒤 카테고리당 이만큼만 저장
INSURANCE_CTX = re.compile(r"보험|보장|특약|손보|보상|배상|청구|가입|담보|보험료|손해율")
CAT_TERMS = {
    "home": ["한화손해보험", "한화손보", "한화 손보"],
    "autoins": ["자동차보험", "자동차 보험", "차보험", "車보험"],
    "ind_biz": ["손해보험", "손보", "보험업계", "보험사"],
    "ind_samsung": ["삼성화재"],
    "ind_db": ["DB손해보험", "DB손보"],
    "ind_hyundai": ["현대해상"],
    "ind_kb": ["KB손해보험", "KB손보"],
    "ind_meritz": ["메리츠화재", "메리츠"],
}


def relevance_terms(cat):
    """카테고리별 관련 단어 — 상품은 키워드 규칙(include)·담보명·상품 특징어, 업계·경쟁사는 회사명."""
    key = cat["key"]
    if key in CAT_TERMS:
        return CAT_TERMS[key]
    terms = [cat["name"], *cat["q"].split()]
    try:
        rules = json.load(open(os.path.join(ROOT, "data", "keywords", "coverage-keyword-rules.json"), encoding="utf-8"))
        terms += rules.get("products", {}).get(key, {}).get("include", [])
    except (OSError, ValueError):
        pass
    try:
        cov = json.load(open(os.path.join(ROOT, "data", "adcopy", "coverage-terms.json"), encoding="utf-8"))
        terms += cov.get("terms", {}).get(key, [])
    except (OSError, ValueError):
        pass
    terms += cat.get("special") or []
    return list(dict.fromkeys(t for t in terms if t and len(t.replace(" ", "")) >= 2))


def is_relevant(item, cat, terms=None):
    terms = terms if terms is not None else relevance_terms(cat)
    title, gist = item.get("t", ""), item.get("gist", "")
    flat = lambda s: s.replace(" ", "")
    hay = flat(title + " " + gist)
    hit_title = any(flat(t) in flat(title) for t in terms)
    hit_any = hit_title or any(flat(t) in hay for t in terms)
    if not hit_any:
        return False
    if cat["key"].startswith("ind_") or cat["key"] in CAT_TERMS:
        # 회사·업계 카테고리: 제목에 회사명이 있거나, 설명문에 있고 제목이 보험 기사일 때
        return hit_title or bool(INSURANCE_CTX.search(title))
    # 상품: 상품·담보 단어가 제목·설명문에 있고, 제목 자체가 보험 기사여야 한다
    # (설명문만 보면 '자선 골프대회 … 건강보험 급여' 같은 제약 기사도 통과했다)
    return bool(INSURANCE_CTX.search(title))


def filter_items(items, cat, keep=KEEP):
    terms = relevance_terms(cat)
    kept = [it for it in items if is_relevant(it, cat, terms)]
    return kept[:keep], len(items) - len(kept)


def strip(s):
    return re.sub(r"<[^>]*>", "", str(s or "")).replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'").strip()
def host(u):
    try: return urllib.parse.urlparse(u).hostname.replace("www.", "")
    except Exception: return ""

def naver_news(q, display=FETCH, attempts=3):
    url = "https://openapi.naver.com/v1/search/news.json?" + urllib.parse.urlencode({"query": q, "display": display, "sort": "date"})
    req = urllib.request.Request(url, headers={"X-Naver-Client-Id": ID, "X-Naver-Client-Secret": SECRET})
    for attempt in range(attempts):     # 초당 호출 한도(429)·일시 오류는 잠시 쉬고 다시
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                d = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503) or attempt == attempts - 1:
                raise
            time.sleep(1.5 * (attempt + 1))
    out = []
    for it in d.get("items", []):
        u = it.get("link") or it.get("originallink")
        if not u: continue
        pd = it.get("pubDate", "")
        try: dt = datetime.datetime.strptime(pd[:25], "%a, %d %b %Y %H:%M:%S").strftime("%Y-%m-%d")
        except Exception: dt = TODAY
        # 채널 공통 브리프가 문장 단위로 요약할 수 있도록 검색 설명문을 충분히 보존한다.
        # 원문 전체가 아니라 네이버 검색 API가 제공한 공개 설명문만 저장한다.
        out.append({"t": strip(it.get("title")), "src": host(it.get("originallink") or u), "date": dt, "url": u, "gist": strip(it.get("description"))[:320]})
    return out

def build_sample(cats):
    cl = {}
    for c in cats[:3]:
        cl[c["key"]] = {"name": c["name"], "q": c["q"], "items": [{"t": f"[샘플] {c['name']} 관련 최신 이슈", "src": "sample", "date": TODAY, "url": "https://search.naver.com", "gist": "실행 시 네이버 실뉴스로 채워짐"}]}
    return cl

def main():
    os.makedirs(CLIPS, exist_ok=True)
    cats = load_cats()
    sample = "--sample" in sys.argv or not (ID and SECRET)
    clip_cats = {}
    if sample:
        clip_cats = build_sample(cats)
        src = "sample"
    else:
        src = "naver"
        with ThreadPoolExecutor(max_workers=3) as executor:   # 6개 동시 호출은 초당 한도에 걸려 카테고리가 통째로 비었다
            futures = {executor.submit(naver_news, c["q"]): c for c in cats}
            for future in as_completed(futures):
                c = futures[future]
                try:
                    raw = future.result()
                    items, dropped = filter_items(raw, c)
                    clip_cats[c["key"]] = {"name": c["name"], "q": c["q"], "items": items, "filtered": dropped}
                except Exception as e:
                    clip_cats[c["key"]] = {"name": c["name"], "q": c["q"], "items": [], "error": str(e)[:100]}

    # 같은 날 파일 병합(오전+오후) · url dedup
    fpath = os.path.join(CLIPS, f"{TODAY}.json")
    prev = {}
    try: prev = json.load(open(fpath, encoding="utf-8"))
    except Exception: pass
    merged = prev.get("categories", {})
    by_key = {c["key"]: c for c in cats}
    for k, v in clip_cats.items():
        base = merged.get(k, {"name": v["name"], "q": v["q"], "items": []})
        if v.get("error"):
            base["error"] = v["error"]          # 실패를 조용히 빈 카테고리로 남기지 않는다
            print(f"  ⚠ {v['name']} 수집 실패: {v['error']}")
        else:
            base.pop("error", None)
        base["filtered"] = base.get("filtered", 0) + v.get("filtered", 0)
        seen = {it["url"] for it in base["items"]}
        for it in v["items"]:
            if it["url"] not in seen: base["items"].append(it); seen.add(it["url"])
        base["items"].sort(key=lambda x: x.get("date", ""), reverse=True)
        if k in by_key and src == "naver":       # 오전 실행분(필터 도입 전)까지 같은 기준으로 정리
            base["items"] = [it for it in base["items"] if is_relevant(it, by_key[k])][:KEEP * 2]
        base["name"], base["q"] = v["name"], v["q"]
        merged[k] = base

    # 네이버 API의 잘린 제목·설명문('...')을 기사 원문으로 보강 — 완결 문장 요약(summary)과 전체 제목.
    # 이미 보강된 기사(오전 실행분)는 다시 받지 않는다.
    if not sample:
        try:
            import news_enrich
        except ModuleNotFoundError:
            from scripts import news_enrich
        ok, n = news_enrich.enrich_items([it for v in merged.values() for it in v["items"]])
        print(f"  · 원문 보강 {ok}/{n}건 (나머지는 설명문의 완결 문장만 사용)")

    total = sum(len(v["items"]) for v in merged.values())
    by = {k: len(v["items"]) for k, v in merged.items() if v["items"]}
    top = sorted([it for v in merged.values() for it in v["items"]], key=lambda x: x.get("date", ""), reverse=True)[:6]
    runs = sorted(set(prev.get("runs", []) + [PART]))
    day = {"date": TODAY, "source": src, "runs": runs, "asof": NOW.strftime("%Y-%m-%d %H:%M"),
           "summary": {"total": total, "byCat": by, "top": top}, "categories": merged}
    atomic_json_write(fpath, day, indent=1)

    # index.json 갱신
    ipath = os.path.join(CLIPS, "index.json")
    idx = {"dates": [], "months": {}}
    try: idx = json.load(open(ipath, encoding="utf-8"))
    except Exception: pass
    dates = {d["date"]: d for d in idx.get("dates", [])}
    dates[TODAY] = {"date": TODAY, "total": total, "runs": runs}
    idx["dates"] = sorted(dates.values(), key=lambda x: x["date"], reverse=True)[:KEEP_DAYS]
    keep = {d["date"] for d in idx["dates"]}
    months = {}
    for d in idx["dates"]:
        m = d["date"][:7]; months.setdefault(m, {"total": 0, "days": 0}); months[m]["total"] += d["total"]; months[m]["days"] += 1
    idx["months"] = months
    idx["updated"] = TODAY
    atomic_json_write(ipath, idx, indent=1)

    # 대시보드·텔레그램·이메일이 함께 읽는 공통 의사결정형 뉴스 브리프.
    # 채널마다 별도 요약을 만들지 않아 최신성·표현 불일치를 막는다.
    try:
        import content_brief
        pdata = json.load(open(os.path.join(ROOT, "data", "products.json"), encoding="utf-8"))
        plist = pdata if isinstance(pdata, list) else pdata.get("products", [])
        products = {p["key"]: p for p in plist}
        main_keys = [] if isinstance(pdata, list) else pdata.get("main", [])
        digest = content_brief.build_digest(day, products, main_keys)
        brief_dir = os.path.join(ROOT, "data", "briefing")
        os.makedirs(brief_dir, exist_ok=True)
        for name in (f"{TODAY}.json", "latest.json"):
            atomic_json_write(os.path.join(brief_dir, name), digest, indent=1)
        keep_briefs = {(NOW.date() - datetime.timedelta(days=i)).isoformat() for i in range(14)}
        for fn in os.listdir(brief_dir):
            mm = re.match(r"^(\d{4}-\d{2}-\d{2})\.json$", fn)
            if mm and mm.group(1) not in keep_briefs:
                try: os.remove(os.path.join(brief_dir, fn))
                except OSError: pass
    except Exception as e:
        print(f"  ! 공통 뉴스 브리프 생성 실패: {e}", file=sys.stderr)
        raise

    # 최신 30일치만 보관 — 보관 기간을 벗어난 이전 일자 파일 정리
    pruned = 0
    for fn in os.listdir(CLIPS):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\.json$", fn)
        if m and m.group(1) not in keep:
            try: os.remove(os.path.join(CLIPS, fn)); pruned += 1
            except OSError: pass
    print(f"✔ data/clips/{TODAY}.json ({src}) · {PART} · 총 {total}건 · 카테고리 {len(by)}개 · 보관 {len(keep)}일" + (f" · 정리 {pruned}일" if pruned else ""))

if __name__ == "__main__":
    main()
