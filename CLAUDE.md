# CLAUDE.md — CM-CMO 프로젝트 가이드

이 파일은 Claude Code가 이 저장소에서 작업할 때 참고하는 가이드입니다. **새 세션은 먼저 `STATE.md`를 읽으세요** (지금까지의 작업과 재개 절차).

## 프로젝트
**Modooflow** — 한화손해보험 장기CM 마케팅 콘솔. 담당 상품(홈·장기7·일반2·간편심사, 13종)의 검색·마케팅을 돕는 **정적 웹 도구 모음**. 7개 도구(SEO·키워드·뉴스·SERP·시즌·SA 소재·파워콘텐츠) + 팀 실시간 연동 + 자동화(뉴스클리핑·SERP캡쳐·수요신호). BSA(브랜드검색) 운영 CLI는 민감데이터라 **부서 전용 private 저장소**로 분리. 디자인=Clean SaaS Light(흰 배경·Pretendard 자체호스팅).

## 저장소 지도
| 구분 | 위치 |
|---|---|
| 현재 상태·재개 | `STATE.md` (최우선) |
| 위키(정리 문서) | `docs/` — `README.md`(색인)·`architecture.md`·`tools.md`·`검색광고-BSA-로드맵.md`·`roadmap.md`·`daily-brief.md`·`api-from-url.md`(프록시)·`oss-leverage.md` |
| 허브 | `index.html` — **오늘의 운영 대시보드**(KPI·메인 상품 보드[검색량 추이·계절성·경쟁 변화·추천 소재]·지금 할 일·뉴스·시즌 레이더·수요 신호·데이터 상태) + 상단 고정 내비·API 사용량 · 전체 안내 `overview.html` |
| 도구 7종 | `seo-audit.html` · `keyword-tool.html`(+네이버 대량등록 파일) · `news-tool.html`(업계·경쟁사+수요 트리거) · `serp-tool.html`(자동 캡쳐+브랜드검색) · `seasonal-tool.html` · `adcopy-tool.html`(SA 소재 6블록·확장소재 검수·엑셀) · `powercontent-tool.html`(검색 근거 기반 콘텐츠·추가소재 브리프) |
| 별도 도구(부서 전용) | BSA(브랜드검색) 운영 CLI는 **부서 전용 private 저장소 `imsplendid8/Private`** 로 분리(계약·단가 등 민감데이터). 공개 CM-CMO엔 포함하지 않음 |
| 팀 실시간 프록시 | `proxy/naver-proxy-worker.js` (Cloudflare Worker · 키=워커 시크릿) |
| 폰트 | `fonts/PretendardVariable.woff2` (자체호스팅) |
| 스크립트 | `scripts/` (workflow용: `naver_searchad_volume`·`naver_trends`·`daily_brief`·`capture_serp`·`check_products_sync`; 디버그: `debug-monitor.js`) |
| 운영 설정 | `docs/운영-설정-체크리스트.md` — 워커 Secret·KV·Cron, GitHub Secrets, data.go.kr 활용신청(누락 시 헬스 체크가 이슈·텔레그램) |
| 디버그 시스템 | 🐛 `docs/DEBUG.md` — 모든 도구에 내장된 자동 에러 추적·localStorage 로그·GitHub Actions 헬스체크 |
| 스킬 7종 | `.claude/skills/` — 뉴스·카드뉴스·한국어 윤문 + SERP 소재·FAQ·`insurance-ad-review`(현행 금소법·시행령·감독규정 기반 사전검수)·`cm-seo-title-ops`(SearchAd/GSC 기반 파워컨텐츠 제목 운영) |
| 배포·자동화 | `.github/workflows/` — pages·ci·daily-brief·trends·searchad·serp-capture(브랜드검색)·news-clip(하루 2회)·signals(수요 신호)·trend-radar(업계 트렌드 레이더: 신규 담보 이슈 조기 감지)·coverage-demand(담보별 키워드 맵·수요 급상승)·competitor-coverage(경쟁 소구 담보별 포화·공백·주간 변화, 월·목)·weekly-plan(이번 주 소재 플랜·SA 후보·텔레그램·엑셀, 매주 월)·technical-seo·health-check(6시간마다 도구 렌더링 검사) |

## 작업 규칙
- **트렁크 기반**: main에서 짧은 브랜치 → 검증 → 바로 병합·push(자동 배포). 롱리브 브랜치 금지.
- 도구는 **자체완결 단일 HTML**(외부 라이브러리·빌드 0). 사용자 입력 출력은 `esc()`, 객체 키는 `safeKey()`.
- **디자인**: 각 도구 `<head>`의 `id="mf-saas-theme"` 블록이 통일 뉴트럴 토큰+Pretendard 주입. 툴별 액센트색 유지. 전 페이지 CSP + no-referrer.
- **실시간 데이터**: 브라우저는 네이버 직접호출 불가(CORS·HMAC) → **프록시 경유**(`DEFAULT_PROXY`). 키는 **워커 시크릿(팀 공유)/GitHub Secrets(Action)만** — 브라우저 키 입력·localStorage 저장은 폐지(워커 인증·요청허용 정책 적용). 파일·커밋 금지.
- 새 기능 = 도구 HTML 1개 + 허브 `TOOLS` 카드 1개 + (선택) Artifact 발행. 방법은 `docs/architecture.md`.
- 상품 기반 도구 7종은 동일한 13종을 사용 — `scripts/check_products_sync.py` 드리프트 가드(CI). 업계·경쟁사(뉴스툴 INDUSTRY)는 상품 마스터와 분리.

## ⚠️ 데이터 거버넌스 (최우선)
- 고객·임직원 개인정보·회사 영업비밀은 **외부 AI/커밋 금지**. 반드시 **샘플·공개·비식별/가상 데이터**만.
- 뉴스 헤드라인·링크·SERP는 공개 정보만. 요약·시사점은 자체 분석.
- 광고성 문구는 `shared/insurance-ad-review.js`로 1차 검수하고 최신 상품자료·약관·준법감시인·손해보험협회 최종 심의를 거친다. `자동 위험표현 없음`은 심의 승인이 아니다. 검색량/입찰가는 각 광고 플랫폼에서 확정.

## 🐛 자동 모니터링 (디버그 시스템)
모든 도구는 **DebugMonitor** 시스템으로 자동 감시됩니다.
- **대시보드 패널**: index.html의 🐛 디버그 버튼으로 실시간 에러·경고·성능 추적
- **localStorage 기록**: 모든 도구의 JS 에러·네트워크 실패·느린 로드 자동 저장
- **GitHub Actions**: 6시간마다 모든 도구의 렌더링 검사, 실패 시 Issues 자동 생성
- **사용법**: `docs/DEBUG.md` 참고. 개발 중 `window.DEBUG?.error()`, `window.DEBUG?.warn()` 호출로 로깅

## 분석 산출물 톤 (cm-news-analysis 스킬)
인사말·미사여구 없이 **[핵심 요약]→[상세]** 2단계, 뉴스는 **이슈–업계영향–담당자 참고** 3요소, **메인 3종(운전자·주택화재·골프)** 비중 강조.
