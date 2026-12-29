# STATE — 세션 재개용 현재 상태

_최종 갱신: 2026-10-08_

## 한 줄 요약

Modooflow는 13개 보험상품의 SEO·키워드·뉴스·SERP·시즌·광고소재 업무를 잇는 GitHub Pages 기반 부서용 대시보드다. 현재 단계는 **제품화 중인 팀 도구**이며, 사용자 인증·서버 저장·완전한 단일 App Shell은 아직 없다.

## 지금 먼저 볼 것 (2026-12)

- **허브 개편(12/18)**: 홈이 도구 바로가기에서 데이터 기반 운영 대시보드로 바뀜. 공개 데이터 파일(volume-history·trends·signals·events/recommendations·briefing·serp/ad_analysis·seasonal)만 읽고 화면에서 집계한다. 메인 상품은 `data/products.json`의 `main`.
- **업계 트렌드 레이더(12/19)**: `scripts/trend_radar.py` + `trend-radar.yml`(매일 07:05 KST). 출시·배타적사용권·신담보 **헤드라인**에서 담보 후보어 추출 + 검색광고 연관검색어(상품 13종 시드) 신규·급증 → 데이터랩 주간 지수로 확인(신규 부상/급등/상승) → 검색광고 검색량 → 상품·담보 매핑 → `data/trends/radar.json`. 대시보드 패널·`event_engine` '트렌드' 이벤트로 연결. 백테스트: 산후조리원 특약은 **10-27 실행이면 급등**(지수 100, 기준 1.9) — 정점(11-23)보다 4주 빠름(`tests/test_trend_radar.py`). 검색 채널은 웜업 7일 뒤(12/26~)부터 후보를 낸다. 텔레그램은 저장소 Variable `TREND_ALERT_SEND=1`로 옵트인(수신자 `TREND_TELEGRAM_CHAT_IDS` 또는 기본 브리프 수신자).
- **담보별 키워드 맵·수요(12/20, 주간 소재 플래닝 1·2단계)**: `scripts/coverage_demand.py` + `coverage-demand.yml`(매일 06:50 KST).
  - 맵(주 1회 자동): 상품 시드+담보명 → 검색광고 연관검색어 → 정제(규칙 `data/keywords/coverage-keyword-rules.json`: 경쟁사·담당 외 상품·사업자·치과/지역 노이즈 제외, 공통 담보명은 상품 단어 필요) → 상품×담보×의도(정보·비교·가입·청구)×시즌, **보험 키워드**와 **상황 키워드**(침수·누수·홀인원기념패) 분리 → `data/keywords/coverage-map.json`, 주차 스냅샷 `coverage-weekly.json`(전주 대비).
  - 지수(매일): 상품 전체·상위 담보·개별 키워드(시드 계열 제외 상위 5 + 전주 급증) 묶음별 데이터랩 일간 지수 → 최근 7일 vs 직전 4주, 작년 같은 시기 흐름으로 **시즌 상승**과 **예상 밖 급상승** 구분 → `data/trends/coverage-demand.json`. 월 검색량 100 미만 묶음은 경보 제외.
  - 백테스트: 산후조리원은 상품 묶음에선 11-03, **개별 키워드 층에선 10-28** 감지 → 개별 키워드 층을 둔 이유.
  - 대시보드 '담보별 수요'(메인 상품 담보 히트 행 + 상승 카드).
- **이번 주 소재 플랜(12/21, 4단계)**: `scripts/weekly_plan.py` + `scripts/review_weekly_plan.mjs` + `weekly-plan.yml`(매주 월 07:15 KST).
  - 우선순위 = 수요(담보별 수요·개별 키워드 급상승·트렌드 레이더 + 검색량) 0.4 + 경쟁 공백(경쟁 소구) 0.3 + 시즌 적합(시즌 캘린더→season_hints, 지금 1.0·4주 안 0.7, 한 시즌이 여러 담보를 가리키면 0.85배) 0.3, 자사 담보(coverage-terms)만, 예상 밖 급상승·급등 +0.1, 메인 상품 ×1.15. 월 100회 미만은 급상승일 때만. 상위 8개(상품당 2개).
  - 담보마다 키워드(보험·급상승·상황)·소구 방향(공백=담보 전면, 포화=검색 의도 각도로 차별, 경쟁 경품 경쟁 회피)·SA 후보(제목 15자·설명 2안 42~45자·(특약), 짧은 상품명)·파워콘텐츠 질문형 주제. 상황어는 실제 위험 상황(누수·사고·분실 등)만 문구에 씀. 조사는 받침에 맞춤.
  - SA 후보는 `shared/insurance-ad-review.js`로 1차 검수 + 규격 표시(심의 승인 아님). 산출 `data/plans/weekly-plan.json`.
  - 순환(12/28): 직전 주에 나온 담보 ×0.88, 2주 이상 연속 ×0.75(예상 밖 급상승·급등·신규 부상은 예외). 메인 상품은 후보가 있으면 매주 1자리 보장, 상위 3위 안 메인 외 상품은 1개까지. 플랜 파일에 `history`(최근 4주)·`changes`(지난주 대비 신규·유지·빠짐)·담보별 `rotation`(신규/재등장/N주 연속)을 남기고 대시보드·텔레그램에 표시.
  - 도구 이동(12/29): 플랜 카드의 'SA 소재 도구로 열기'·'파워콘텐츠 브리프로 열기' → `?product=&coverage=` → `shared/plan-handoff.js`가 해당 상품을 열고 상단에 근거·SA 초안·주제(복사 버튼)를 보여 준다. 파워콘텐츠는 플랜 주제를 첫 후보로 넣어 원고·키워드 전략까지 그 주제로 만든다.
  - **실제 광고 성과(노출·클릭·전환) 데이터는 의도적으로 연동하지 않는다**(사용자 결정 12/28). 플랜은 공개 데이터(검색 수요·경쟁 소구·시즌)와 지난 플랜 기록만 쓴다 — 성과 연동을 다시 제안하지 말 것.
  - 대시보드 '이번 주 소재 플랜'(점수 히트맵 + 담보 카드 + **엑셀 받기**: 브라우저에서 xlsx 생성, `shared/zip-store.js`). 텔레그램 요약은 기본 발송, 저장소 Variable `WEEKLY_PLAN_SEND=0`이면 끔(수신자 `TREND_TELEGRAM_CHAT_IDS` 또는 기본 브리프 수신자).
- **경쟁 소구 담보 분석(12/21, 3단계)**: `scripts/capture_coverage_serp.mjs` + `scripts/competitor_coverage.py` + `competitor-coverage.yml`(월·목 06:35 KST).
  - 수집: `--plan` = 상품 대표어 + 검색량 상위 담보 키워드 4개(월 50회 이상) → 네이버 PC·모바일 파워링크 **문구만**(스크린샷 없음). 첫 실측 39키워드×2기기 광고 532건·5분. 모바일은 '관련 광고' 머리글이 없어 추출기(`serp_powerlink_extract.mjs`)에 adcr 목록 분기 추가(픽스처 `naver_powerlink_mobile.html`).
  - 정제: 자사·법무법인·병원 등 비보험 광고 제외, 광고주 표준화(KB손해보험다이렉트→KB손해보험), 담보 태깅(담보 사전 + 키워드 aliases + 규칙 파일 `ad_synonyms`, 긴 담보 우선), 프로모션은 짧은 토큰('신세계상품권 최대 3만원', '자동차보험 고객 7% 할인', '월 9,000원 이상').
  - 판정: 담보별 언급 경쟁사 수 → **포화**(3곳 이상·광고주 4곳 중 1곳 이상) / **공백**(월 100회 이상인데 1곳 이하) / 경쟁 보통 / 수요 적음. 주간 비교(6일 이상 앞선 수집 대비): 새 소구·빠진 소구·새 프로모션·신규/이탈 광고주.
  - 산출: 누적 `serp/coverage_observations.json`(35일), 대시보드용 `data/trends/competitor-coverage.json`(광고주·담보·짧은 프로모션만). 대시보드 '경쟁 소구 · 담보별' 패널 + 담보 히트 칩에 '공백/N사' 표시.
  - 텔레그램 알림(12/29): 주요 보험사(BRAND_CANON)가 **최근 14일 어느 수집에도 없던** 자사 담보 소구·프로모션을 띄웠을 때만(광고 로테이션 노이즈 제외), 앞선 수집 2회 이상인 상품만, 같은 항목 14일에 한 번(`alerts`·`alert_log`). 메인 상품 먼저·상품당 소구 3·프로모션 3. 기본 발송, 저장소 Variable `COMP_ALERT_SEND=0`이면 끔.
- **담보 단위 시즌 매핑**: `data/adcopy/coverage-terms.json`의 `season_hints`(시즌·이슈 키워드→담보) + `coverage_terms.coverage_for()`. 이벤트 추천이 시즌에 맞는 담보를 고르고(장마→풍수재, 동파→급배수시설누수손해, 귀성→형사합의금, 결항→항공기지연비용) 추천에 `coverage` 필드를 남긴다. 트렌드 이슈는 정확히 일치하는 기존 담보만 쓰고, 없으면 '필요한 보장'으로 두고 '담보 미매핑'을 근거에 표시.

## 2026-10 기록

- **설정 위치·누락 점검**: `docs/운영-설정-체크리스트.md` — 워커 Secret·KV·Cron, GitHub Secrets, data.go.kr 활용신청. 누락은 헬스 체크(`worker-config`)가 이슈+텔레그램으로 알림.
- **정시 발송**: 워커 Cron(`*/5`) + `GH_DISPATCH_TOKEN`이 06:30~14:00 KST에 workflow_dispatch. 토큰이 없으면 GitHub cron 예비 실행이 1~3시간 늦게 발송하고 브리프 맨 위에 경고.
- **(특약) 표기 규칙**: `X 보장` → `X 보장(특약)`, `X 특약` → `X(특약)`, SA는 단독 담보명도 표기·파워콘텐츠는 비용 자체 언급엔 미표기. 세 구현 일치 검사 `scripts/check_rider_parity.mjs`.
- **SA 설명·추가설명**: 42~45자(`coverage_terms.fit_sa`), 안내형 문구 금지.
- **자동차 등록대수**: 통계누리 form 5498은 누적 등록대수 — 합계 행·열 1회만 사용.
- **SERP 캡처**: JPEG q80 저장, 공개 사이트엔 최근 4주치만. 저장소 이력(약 530MB) 정리는 별도 결정 필요.
- **데모 서버 제거**: `server.js`·`api/`·`oauth-dashboard.html` 삭제(10/8). 워커 대시보드 AI 경로는 기본 꺼짐.

## GSC 통합 현황 (2026-09-11)

### 구현 완료 항목
1. **OAuth 2.0 흐름**: Cloudflare Worker에서 `/gsc/authorize`, `/gsc/callback`, `/gsc/query-metrics` 경로 구현
2. **seo-audit.html UI**: "검색 성과" 탭 추가, 샘플 데이터로 미인증 진입 가능
3. **토큰 관리**: KV namespace에 sessionId 기반 토큰 저장, 자동 갱신 로직
4. **샘플 데이터**: `data/gsc-sample.json`으로 UI/UX 검증, 인증 전 미리보기

### 필요한 외부 작업 (배포)
1. Google Cloud OAuth 클라이언트 ID/보안비밀 생성 → Cloudflare 시크릿 등록
2. KV namespace `GSC_TOKENS` 생성 → wrangler.toml에 바인딩
3. Worker 재배포 → `/gsc/*` 경로 활성화
4. seo-audit.html 자체호스팅 페이지 갱신

## 사용자 화면

| 화면 | 역할 | 상태 |
|---|---|---|
| `index.html` | 오늘의 업무 흐름, 5종 데이터 상태, 도구 허브 | 구현 |
| `seo-audit.html` | 기술 SEO 운영 보드 (GSC 통합 중) | 코드 완료, 배포 대기 |
| `keyword-tool.html` | 키워드·검색량과 내부 검토용 내보내기 | 운영 |
| `news-tool.html` | 뉴스 모니터링과 클리핑 | 운영 |
| `serp-tool.html` | 검색결과 캡처·diff·광고 관측 | 운영 |
| `seasonal-tool.html` | 시즌·이벤트 추천과 상태 전이 | 운영 |
| `adcopy-tool.html` | 12개 보험종목 소재 후보, 검토 상태, 심의안·내부 검토용 50/600행 내보내기 | 제품화 |
| `powercontent-tool.html` | 키워드 전략, 콘텐츠 3안, 본문 5개 섹션·FAQ·광고 문안 브리프 | 제품화 |
| `overview.html` | 전체 기능 안내 | 운영 |

모바일 사이드바 도구는 `shared/mobile-sidebar.css`와 `shared/mobile-sidebar.js`를 사용한다. 피드백 UI는 `shared/feedback-client.js`를 사용한다.

## 상품 마스터

- 정본: `data/products.json`
- 총 13개 상품
- `scripts/check_products_sync.py`가 7개 상품 기반 화면의 키·이름 드리프트를 검사
- 광고소재 검증: `scripts/check_adcopy_export.mjs`가 보험종목별 50행, 총 600행과 길이·금지어·중복을 검사

## Secret과 프록시

- 브라우저 API Secret 저장은 제거했다. 공개 클라이언트 비밀번호도 인증으로 사용하지 않는다.
- Worker: `proxy/naver-proxy-worker.js`
- 실시간 뉴스·데이터랩: 허용된 `/naver/*` 경로
- SearchAd 검색량: 정확히 `GET /searchad/keywordstool`만 허용
- 요청 크기·쿼리 제한, Origin/Referer 허용 목록, KV rate-limit fail-closed 적용
- **중요:** 저장소의 Worker 보강 코드는 Cloudflare에 별도 재배포해야 실제 운영에 반영된다.
- 설정: `docs/api-from-url.md`

## 광고소재 내보내기 원칙

- 기본 CSV는 내부 검토용이며 `심의 검토 전`, `상품 근거 미확인`, `운영 후보` 상태다.
- SA 소재는 심의안에 없는 네이버 확장소재 추가설명 4개도 별도 제안한다. 내보내기는 심의안+추가소재 초안과 내부 검토용 CSV로만 제공하며 광고주센터 공식 템플릿 열 매핑은 제공하지 않는다.
- “바로 등록”, “업로드 가능”, “심의 통과”를 자동으로 표시하지 않는다.
- 키워드 도구의 대량등록 파일은 실제 광고주센터 샘플로 인코딩과 열 구성을 추가 검증해야 한다.
- 파워콘텐츠 도구는 선택 상품의 SearchAd 실측 연관어와 대표·담보·의사결정·질문·시즌 키워드를 중복·범위 필터 후 전체 키워드셋 Excel로 제공한다.

## 자동화

| 워크플로 | 역할 | 최신 운영 확인 |
|---|---|---|
| `signals.yml` | 수요 신호 | 데이터 신선도에 포함 |
| `news-clip.yml` | 뉴스 클리핑 | 데이터 신선도에 포함 |
| `automation-status.yml` | 5종 상태 읽기 전용 점검 | 2026-08-19 수동 실행 성공, healthy 5/5 |
| `weekly-plan.yml` | 이번 주 소재 플랜·SA 후보 검수·텔레그램(매주 월) | 2026-12-21 추가 |
| `competitor-coverage.yml` | 경쟁사 파워링크 담보 태깅·포화/공백·주간 변화(월·목) | 2026-12-21 추가 |
| `coverage-demand.yml` | 담보별 키워드 맵(주간)·수요 지수(매일) | 2026-12-20 추가 |
| `trend-radar.yml` | 업계 트렌드 레이더(뉴스·검색광고 발견→데이터랩 확인) | 2026-12-19 추가 |
| `event-reco.yml` | 이벤트 추천·상태 저널 재생성 | 2026-08-19 수동 실행 성공, main 갱신 |
| `daily-brief.yml` | Telegram 브리프 | 최근 예약 실행 성공; 수동 발송 금지 |
| `daily-email.yml` | 이메일 브리프 | 예약 실행 |
| `fire-watch.yml` | 긴급 화재 뉴스 감시 | 2026-08-19 브랜치 `send=false` 성공; 후보 16건→사건 2건, 실제 발송 없음 |
| `searchad.yml` | 주간 검색량 | 데이터 신선도에 포함 |
| `trends.yml` | 월간 트렌드 | 데이터 신선도에 포함 |
| `serp-capture.yml` | 주간 SERP 캡처 | 데이터 신선도에 포함 |
| `ci.yml` | 테스트, 전체 HTML/공유 JS, 상품·600행 계약 검사 | 운영 중 |

과거 Daily Brief 실패 원인은 `signals.weather.active`에 문자열이 들어왔는데 객체로 가정한 것이었다. 현재 브랜치에서 문자열·객체 혼재와 잘못된 상위 데이터 형식을 방어하고 회귀 테스트를 추가했다.

## 피드백 루프

- 소재 카드에서 `채택`, `수정 필요`, `반려`를 선택할 수 있다.
- 현재 저장 endpoint는 비어 있으며, UI는 저장 성공을 거짓으로 표시하지 않는다.
- 원문 대신 해시를 준비하며 D1 스키마는 `docs/feedback-schema.sql`에 있다.
- 서버 연결 전 결정할 것: 인증, 역할, 보존기간, 원문 저장 금지, 조회·삭제 권한.

## 테스트

- Python: `python -m unittest discover -s tests -p "test_*.py" -v`
- 상품: `python scripts/check_products_sync.py`
- 소재: `node scripts/check_adcopy_export.mjs`
- 공유 JS: `node --check shared/mobile-sidebar.js`, `node --check shared/feedback-client.js`
- CI는 루트의 모든 HTML 인라인 JavaScript를 검사

## 재개 순서

1. `git status --short --branch`와 `git log --oneline --decorate -10` 확인
2. `NEXT.md`의 상태 원장과 P0 완료 조건 확인
3. `git fetch origin` 후 main이 자동화 커밋으로 전진했는지 확인
4. 전체 테스트 실행
5. 브랜치 푸시 후 Fire Watch를 `send=false`로 브랜치에서 재실행
6. Draft PR CI 확인

## 절대 커밋하지 않는 것

- 실제 API Secret, Telegram 토큰, 광고계정 자격증명
- 개인정보·임직원 정보·계약 원본·실제 광고계정 원본
- 보험 광고심의 최종 승인으로 오해할 수 있는 자동 상태
- 근거 없는 성과 수치
