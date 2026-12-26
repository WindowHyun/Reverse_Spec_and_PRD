# 공통 코드 파싱 규칙 (Phase 1)

`reverse-spec` / `reverse-prd` 공용 파싱 스펙. 두 스킬의 **Step 1**은 이 규칙을 따른다.

- 추출 결과는 **내부 메모로만** 정리하고 사용자에게 출력하지 않는다.
- 추출은 "있는 그대로의 원자료"만 모은다. 의미 해석(정책 규칙화 / 요구사항화)은
  각 스킬의 **Step 2**에서 목적에 맞게 수행한다.

> **⚙️ 파서 자동 / ✍️ LLM 보완 구분 (중요)**
> 이 문서는 Phase 1의 **추출 대상 전체**를 정의한다. 그중 상당수는 `scripts/extract.py`
> (파서)가 결정적으로 자동 추출하지만(⚙️), 정규식으로 안정적으로 잡기 어려운 항목은
> 파서가 다루지 않으며 LLM이 Step 1 보완 단계에서 코드를 직접 읽어 채운다(✍️).
> 아래 각 항목에 ⚙️/✍️를 표기했다. ✍️ 항목은 파서 출력(`_facts.md`)에 없으므로,
> LLM이 보완할 때 `[파서 미탐지 — 수동 확인]` 태그를 붙인다. (코드 감사에서 "문서에는
> 있으나 코드에 없다"고 지적된 항목들을 이 구분으로 정직하게 반영했다.)

---

## 0. 파일 탐색 우선순위

```
1순위: *.html               (nav/routing 구조 포함 가능성 높음)
2순위: router.js / router.ts / routes.js / routes.ts
3순위: App.vue / App.tsx / index.js
4순위: src/ 하위 전체 컴포넌트
5순위: package.json / README (제품 의도·도메인 단서 — 배경/목표 추론에 사용)
```

> `README`, `package.json`의 `description`, 폴더명, 커밋 메시지는 "제품 의도"를
> 추론하는 강력한 단서다. 배경/목표/도메인 섹션을 채울 때 우선 참고한다.

---

## 1-A. 네비게이션 / 라우트 구조

```
추출 대상:
⚙️ React Router createBrowserRouter/createHashRouter/useRoutes(객체형, children 중첩),
   JSX <Route> (중첩·index·레이아웃 라우트·`path="*"`)
⚙️ Vue Router routes 배열 (path/component, meta 중첩·lazy import·children 포함)
⚙️ 라우트 가드: 래퍼 태그명(Require*/*Guard/*Private*/*Protected*/AuthRoute 등),
   HOC(`withAuth(Page)`), `role`/`roles`/`allowedRoles` 속성, Vue `meta`(requiresAuth·role),
   레이아웃 라우트 가드의 자식 상속
⚙️ Next.js app/·pages/ 파일 기반 라우팅, Nuxt pages/ (동적 세그먼트·라우트 그룹·API 핸들러)
⚙️ Next.js middleware `matcher`에 걸리는 라우트, Vue `beforeEnter` → `⚠️ 가드 코드 있음`
   (조건 자체는 확정 불가 — ✍️ LLM이 코드를 직접 읽어 판정)
✍️ <nav> 내부 메뉴 구조, 앵커 #섹션ID (단일 페이지)

추출 형식:
  [depth] path → 화면명 [보호여부]  (예: [1] /checkout → 결제화면 [로그인필요])
```

## 1-B. 컴포넌트 & 화면 목록

```
추출 대상:
⚙️ default/named export 컴포넌트(PascalCase), default/named 상대경로 import
   → 소스 포함 여부(분석 가능/import만)까지 판정
✍️ class명·id명에서 화면 의미 추론
   (placeholder, aria-label, title 등 UI 속성은 1-E 메시지 카탈로그에서 수집)

추출 형식:
  컴포넌트명 → 추정 역할 (예: LoginForm → 로그인 폼)
```

## 1-C. 조건 · 검증 · 권한 · API (로직 단서)

```
추출 대상:
- if / else / switch 조건문        → 분기 규칙 단서 (⚙️ 메시지·리다이렉트·반환·값 대입이
                                      있는 if, switch 값 매핑, 상수 간 삼항 계산을 자동 추출)
- validation 함수                  → 입력 규칙 단서 (필수/형식/길이)
- API endpoint 호출                → 기능/데이터 흐름 (⚙️ axios/fetch/$fetch/useSWR,
                                      TS 제네릭 `http.get<T>("/x")`·템플릿 리터럴 포함)
- 에러 처리                        → 예외 규칙 단서
- 권한 체크 (role, permission, auth) → 접근 통제 / 사용자 롤 단서
- 상수/임계값 (가격, 한도, 기준액)   → 비즈니스 규칙 단서

추출 형식:
  코드 근거 → [단서]  (예: if (!token) → 미인증 시 로그인으로 리다이렉트)
```

## 1-D. 화면 간 전환 관계

```
추출 대상:
⚙️ navigate(), router.push/replace(), redirect(), location.assign/replace, <Navigate to>,
   <Link to>/<NavLink>/<router-link>/<NuxtLink>, 내부 <a href="/…">, window.location 할당
   (삼항·템플릿 리터럴 인자, `{ name: "route" }` 형태 포함)
✍️ 모달 open/close 트리거
✍️ 탭 전환, 단계(step) 이동, 결제/가입 등 퍼널 단계

추출 형식:
  출발화면 → [트리거조건] → 도착화면
```

## 1-E. 사용자 노출 문구 (에러/메시지 카탈로그)

```
추출 대상:
⚙️ alert()/confirm()/prompt(), toast·message·notification·Modal·Swal·ElMessage 등 알림/
   대화상자 계열의 문자열 인자(title/content/okText/cancelText 포함)
⚙️ 검증 함수가 return하는 에러 메시지, setError()/set*Error() 인자, `error.value = "…"`·
   `errors.x = "…"` 대입, zod/yup/joi 검증 메시지(`.min(8, "…")`, `{ message: "…" }`)
⚙️ placeholder, aria-label, title/alt/label 속성
⚙️ JSX/Vue 템플릿 텍스트 노드(빈 상태 문구 포함), {cond && "…"} / 삼항 조건부 문자열
   — 노출 조건은 둘러싼 `if`·`v-if`·`cond && <…>`·삼항식에서 자동 연결
⚙️ i18n: `t("key")` — locales/·i18n/ 아래 JSON(ko 우선)이 있으면 문구로 해소,
   없으면 키만 기록(`i18n 키(문구 미확인)`)
✍️ 위에 없는 사내 래퍼 알림 함수(예: `showSnack()`)

추출 형식:
  [ID | 문구(코드 원문 그대로) | 유형(에러/안내/빈상태/확인) | 노출 조건 | 근거 파일]

주의: 문구를 의역·수정하지 말 것 — 번역/CS 참조용이므로 원문 보존이 원칙.
```

## 1-F. 상태 관리 & 데이터 흐름

```
추출 대상:
⚙️ createContext/createStore/defineStore/createSlice 정의(slice·store 이름 포함)
⚙️ use*() 훅 사용(구조분해/단일변수, 인자 유무 무관 — useSelector/useContext 포함),
   읽는 상태 조각(`useSelector((s) => s.cart.items)`)·queryKey 표기. 라우터/React
   빌트인 훅(useNavigate·useState 등)은 상태가 아니므로 제외
✍️ 각 화면(컴포넌트)이 어떤 상태를 읽는지/쓰는지의 세부 매핑

추출 형식:
  상태 단위 → 보유 필드/액션 → [읽는 화면들] / [쓰는 화면들]
```

## 1-G. 외부 연동 & 트래킹

```
추출 대상:
⚙️ package.json dependencies 중 서드파티 서비스 SDK
  (프레임워크/UI/상태관리 제외. 결제 PG·소셜 로그인·지도·분석·모니터링 등 이름 힌트가 있는
  것은 '서비스 SDK 후보', 나머지는 '기타 라이브러리'로 분리 — 최종 판단은 사람/LLM)
⚙️ 트래킹 호출: gtag(), ga(), ReactGA.event(), $gtag.event(), amplitude.track(),
  mixpanel.track(), posthog.capture(), firebase logEvent(), fbq(), dataLayer.push(),
  커스텀 track()/logEvent() 등
✍️ 서드파티 도메인으로의 fetch/<script src> 로드 분류

추출 형식:
  연동: [대상 서비스 | 용도 | 사용 위치(파일) | 근거(패키지명/import)]
  트래킹: [이벤트명 | 트리거(어떤 행동) | 파라미터 | 위치(파일)]
```

## 1-H. As-Is 스냅샷 (비교 기준선)

```
수집 대상:
- git 저장소면: git log -1 --format=%H (전체 커밋 해시), %ci (시점)
  ※ 축약 해시 %h는 clone 방식/core.abbrev에 따라 값이 달라져 결정성을 해치므로 전체 해시 사용
- 분석에 실제 포함된 파일 목록 (경로 정렬)
- git이 아니면 파일 목록 + 수정 시각만 기록

기록 위치: 문서 1장(Overview)의 As-Is 스냅샷 절.
목적: 이후 코드가 변경됐을 때 "이 문서가 유효한 기준 시점"을 판정.
```

## 1-I. 알려진 파서 커버리지 한계 (중요)

`scripts/extract.py`는 정규식 기반이라 다음 패턴은 **놓칠 수 있다**:

- Next.js/Nuxt 파일 기반 라우팅 (`app/`, `pages/` 디렉토리 구조 자체가 라우트)
- Vue `<script setup>` 문법, Svelte 컴포넌트
- styled-components/emotion 등 CSS-in-JS 기반 상태·문구
- Redux Toolkit 외의 커스텀 상태관리 패턴, 비표준 훅 네이밍(`use[A-Z]` 밖의 이름)
- Firestore·Supabase·GraphQL처럼 **SDK로 직접 접근하는 데이터 호출** — API 표에 없고
  `⚠️ 추출 범위 경고`에 파일명만 나온다
- JS 프런트엔드가 아닌 코드(Kotlin·Swift·Dart·Python·Java·Rust 등) — 분석하지 않는다
- 규칙의 유형·효과와 문구의 노출 조건은 둘러싼 구문에서 **추론한 값**이라 틀릴 수 있다
- `1-K`(미사용 추정)는 import 그래프 기준이다. 별칭·동적 import를 해석하지 못하면 표시를 생략한다
- 정규식 리터럴 안의 따옴표(`/["']/`) 등 문자열 스캐너를 속이는 코드 — 실패 방향은
  '주석이 덜 지워짐'(죽은 코드가 남음)이며, 문자열 안의 `//`·`/*`는 보존된다
- 동적으로 조립되는 라우트/경로(`path: BASE + "/x"`), 변수에 담긴 메시지(`message.error(msg)`),
  사내 래퍼 함수로 감싼 알림·라우팅, 설정 파일/DB에서 읽는 가드 규칙
- `beforeEnter`·Next `middleware` 같은 **조건부 가드**: `⚠️ 가드 코드 있음`으로만 표시되고
  실제 조건(누가 통과하는가)은 LLM/사람이 코드를 읽어 확정해야 함
- 위 `## 1-A`~`1-G`에서 **✍️로 표시된 항목**(파서 미구현, LLM 수동 보완 대상)

> 그래도 추출기는 '문서에 쓸 수 있는 사실'이 아니라 **'사실 후보'** 를 만든다. 특히 보호(🔒)
> 표기·규칙 표·메시지 카탈로그는 코드와 한 번 대조한 뒤 문서에 넣는다.

**추출 통계가 비정상적으로 낮으면(예: 라우트 0 · 컴포넌트 0인데 명백히 화면이 있는 코드)
파서가 해당 코드의 패턴을 못 잡은 것으로 간주**하고, Step 1에서 다음을 수행한다:

1. 사실 표를 그대로 문서에 쓰지 않는다 — LLM이 Read로 직접 확인해 보완한다.
2. 보완한 항목에는 `[파서 미탐지 — 수동 확인]` 태그를 붙여 자동 추출 항목과 구분한다.
3. Step 5 완료 보고에 "파서 커버리지 경고"를 한 줄로 남긴다 (사용자가 인지하도록).

이 스킬은 몇 가지 프레임워크로만 실전 검증되었으며, 위 목록에 없는 스택에서도
동일한 원칙(비정상적으로 낮은 통계 → 수동 보완 + 경고)을 적용한다.

## 1-J. 하드코딩 시크릿 노출 스캔 (reverse-backend에서 이식)

```
추출 대상 (실제 값은 절대 열람·출력하지 않고 "발견 위치"만 보고):
- 파일명 기반: secrets.json, credentials.json, .env(.env.local/.env.production 등
  .env* 변형 포함), *.pem, *.key, id_rsa
- 코드 내 키 접두어 패턴: AKIA... (AWS), AIza... (Google), sk_live_/sk_test_
  (Stripe), ghp_/gho_ (GitHub), xox[baprs]- (Slack)
- 스캔 대상 확장자: .ts/.tsx/.js/.jsx/.vue/.json/.yml/.yaml
- 사실 표·흐름 JSON에 옮겨지는 값은 `[REDACTED]`로 가린다. 판별 기준은 위 키 패턴과
  이름(`apiKey`·`secret`·`token`·`password` 등)이므로, **다른 이름에 담긴 비밀값은 가리지
  못한다** — 문서를 내보내기 전에 상수 표를 눈으로 확인할 것
- git 추적 대상이면 이미 커밋 이력에 남았다는 뜻이므로 위험도를 더 높게 표기
- 심볼릭 링크는 따라가지 않는다(저장소 밖 파일 접근 차단)

보고 형식 (문서에는 이렇게만 기재, 값 자체는 절대 포함 금지):
  ⚠️ [파일 경로] — [패턴 종류] 발견, git 추적 여부: [예/아니오] — 즉시 확인 및 로테이션 권고
```

> 이 규칙은 `reverse-backend`(자매 스킬)에서 실전 코드베이스 검증 중 처음
> 구현·확인된 뒤 이식되었다. 이전에는 "민감 정보는 문서에 포함하지 않고
> 경고로 표시한다"는 원칙(2장)이 선언만 있고 이를 강제하는 도구가 없었다.

## 2. 범위·정확성 표기 규칙 (필수)

정적 분석의 한계를 문서가 정직하게 드러내도록, 아래 규칙을 항상 적용한다.

- **소스 미포함 컴포넌트**: 라우터 등에서 `import`만 되고 실제 소스 파일이
  분석 대상에 없으면, 그 화면의 내부 동작은 `[정보 없음 — 별도 확인 필요]`로 표기한다.
  (라우트 존재만으로 화면 내부 기능을 단정하지 말 것.)
- **추정 항목**: 코드에 근거가 없는 의도/목표/배경/페르소나는 `[추정]` 태그를 붙인다.
- **민감 정보**: API key, password, 토큰 등이 코드에 노출돼 있으면 **문서에 포함하지 않고**
  별도 보안 경고로만 표시한다.
- **대용량 파일**: 500줄을 초과하는 파일은 섹션별로 나누어 순차 분석한다.
- **동적 생성 화면**: 런타임에 동적으로 만들어지는 화면은 누락될 수 있음을 명시한다.
