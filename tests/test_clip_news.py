"""clip_news 관련도 필터 — 가상의 기사 제목·설명문으로 검증."""
from scripts import clip_news as cn

GOLF = {"key": "golf", "name": "골프보험", "q": "골프보험", "special": []}
SAMSUNG = {"key": "ind_samsung", "name": "삼성화재", "q": "삼성화재"}


def item(t, gist=""):
    return {"t": t, "gist": gist, "url": "https://example.com/" + t}


def test_product_needs_term_and_insurance_title():
    assert cn.is_relevant(item("골프보험 가입 늘어", "라운딩 사고 보장"), GOLF)
    # 설명문에만 골프·보험 단어가 섞인 행사 기사는 제외
    assert not cn.is_relevant(item("자선 대회 성료", "골프대회 수익은 치료비와 건강보험 지원"), GOLF)
    # 보험 맥락 없는 골프 기사는 제외
    assert not cn.is_relevant(item("골프 코스 리뉴얼 개장"), GOLF)


def test_company_category_title_or_insurance_title():
    assert cn.is_relevant(item("삼성화재, 신상품 출시"), SAMSUNG)
    assert cn.is_relevant(item("보험사 실적 발표", "삼성화재 순이익 증가"), SAMSUNG)
    assert not cn.is_relevant(item("반도체 수출 증가", "삼성화재 본사 인근"), SAMSUNG)


def test_filter_items_counts_dropped_and_caps():
    items = [item(f"골프보험 소식 {i}") for i in range(15)] + [item("골프 코스 개장")]
    kept, dropped = cn.filter_items(items, GOLF, keep=10)
    assert len(kept) == 10 and dropped == 1
