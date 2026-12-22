#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
결정적 코드 사실 추출기 (reverse-spec / reverse-prd 공용).

reference.md의 1-A~1-H 추출 규칙을 파서(정규식 + 경량 스캐너)로 구현한다. LLM 없이
동작하며, 같은 입력 → 항상 같은 출력 (모든 목록 정렬, 실행 시각 미포함 — 스냅샷은
커밋 시각 사용).

역할 분담(하이브리드):
  - 이 스크립트: 사실(라우트/컴포넌트/API/상수/규칙/문구/상태/연동/스냅샷) 추출
  - LLM: 사실 표를 근거로 한 해석·서술 (사실 표 밖의 내용을 도입하지 않음)

사용법:
  python extract.py <대상경로> --output facts.md [--emit-flow flow.json]

출력:
  facts.md   : 1-A~1-H, 1-J 사실 표 (Markdown) — 문서의 사실 계층에 그대로 사용
  flow.json  : (선택) flowgen.py 입력용 흐름도 스켈레톤 — LLM이 라벨/점선 보강 후 사용
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

SRC_EXT = (".tsx", ".ts", ".jsx", ".js", ".mjs", ".vue", ".html")
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", ".nuxt", ".output",
             "coverage", "__tests__", "__mocks__", "storybook-static"}
SKIP_NAME_RE = re.compile(r"\.(?:test|spec|stories|story)\.\w+$|\.d\.ts$")
MAX_FILE_BYTES = 1_000_000  # 번들/minified 산출물 방지
I18N_DIRS = {"locales", "locale", "i18n", "lang", "langs", "translations", "messages"}

# 라우트 element를 감싸는 흔한 래퍼 — 페이지 컴포넌트 판정 시 건너뛴다.
WRAPPER_COMPONENTS = {
    "Suspense", "ErrorBoundary", "Fragment", "Outlet", "StrictMode",
}
_WRAPPER_NAME_RE = re.compile(r"(?:Layout|Provider|Boundary|Wrapper|Suspense)$")
# 인증/인가 가드 래퍼로 보는 태그명. 'AuthCallback'/'AuthLayout' 같은 일반 화면이
# 가드로 오탐되지 않도록, 'Auth'만 들어간 이름은 제외하고 가드 관용 접미/접두만 허용.
_GUARD_TAG_RE = re.compile(
    r"^(?:Require\w*|\w*Guard\w*|\w*Protected\w*|\w*Private\w*|\w*Authenticated\w*|"
    r"Auth(?:Route|Gate|Wrapper|Required|Check|Only)\w*|"
    r"\w*(?:AuthRoute|RoleRoute|AdminRoute|UserRoute|Gate))$")
# element={withAuth(Page)} 형태의 HOC 가드
_GUARD_HOC_RE = re.compile(
    r"\b((?:with|require|protect|private|auth)\w*)\(\s*([A-Z]\w*)")
_ROLE_ATTRS = ("role", "roles", "allowedRoles", "requiredRole", "requiredRoles",
               "requireRole", "permission", "permissions", "authority")

SECRET_FILENAMES = {"secrets.json", "credentials.json", "id_rsa", "id_rsa.pub"}
SECRET_SUFFIXES = (".pem", ".key")
SECRET_KEY_PATTERNS = [
    (r"AKIA[0-9A-Z]{16}", "AWS access key"),
    (r"AIza[0-9A-Za-z_\-]{35}", "Google API key"),
    (r"sk_(?:live|test)_[0-9a-zA-Z]{16,}", "Stripe secret key"),
    (r"gh[pousr]_[0-9A-Za-z]{20,}", "GitHub token"),
    (r"xox[baprs]-[0-9A-Za-z-]{10,}", "Slack token"),
    (r"(?:test|live)_(?:sk|gsk)_[0-9A-Za-z]{16,}", "토스페이먼츠 시크릿 키"),
    (r"(?:test|live)_(?:ck|gck)_[0-9A-Za-z]{16,}",
     "토스페이먼츠 클라이언트 키 (공개용일 수 있음 — 확인)"),
    (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----", "Private key (PEM)"),
    (r"eyJ[0-9A-Za-z_-]{10,}\.eyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}", "JWT 토큰"),
]

# 서드파티 판정에서 제외할 프레임워크/유틸·UI 라이브러리 (서비스 연동이 아닌 것).
# 정확성 검증 발견: 이전에는 `d.split("/")[-1]`로 비교해 `@sentry/react`가
# 'react'로 오인돼 연동 목록에서 사라졌다 — 이제 패키지 전체 이름으로 비교한다.
FRAMEWORK_DEPS = {
    "react", "react-dom", "react-router", "react-router-dom", "vue", "vue-router",
    "next", "nuxt", "svelte", "typescript", "vite", "webpack", "axios", "lodash",
    "dayjs", "date-fns", "classnames", "clsx", "zod", "yup", "joi", "valibot",
    "@reduxjs/toolkit", "react-redux", "redux", "pinia", "vuex", "zustand", "recoil",
    "jotai", "mobx", "mobx-react", "swr", "@tanstack/react-query", "react-query",
    "@tanstack/vue-query", "antd", "@mui/material", "@emotion/react", "@emotion/styled",
    "styled-components", "tailwindcss", "sass", "less", "postcss", "autoprefixer",
    "vee-validate", "react-hook-form", "formik", "moment", "immer", "uuid", "qs",
    "element-plus", "vuetify", "bootstrap", "react-i18next", "i18next", "vue-i18n",
    "eslint", "prettier", "jest", "vitest", "babel-loader", "ts-node",
}
# 서비스 SDK로 볼 만한 패키지명 힌트 (결제/로그인/지도/분석/모니터링/채팅 등)
_SERVICE_HINT_RE = re.compile(
    r"toss|iamport|portone|bootpay|nicepay|inicis|stripe|paypal|kakao|naver|daum|google|"
    r"firebase|sentry|amplitude|mixpanel|segment|posthog|hotjar|datadog|logrocket|"
    r"react-ga|vue-gtag|gtag|analytics|clarity|appsflyer|braze|onesignal|airbridge|"
    r"aws|amplify|supabase|twilio|sendbird|channel|crisp|intercom|zendesk|algolia|"
    r"mapbox|leaflet|tmap|auth0|clerk|okta|cognito|next-auth|socket\.io|pusher|apple|facebook")

TRACKING_PATTERNS = [
    (r"\bgtag\(\s*['\"]event['\"]\s*,\s*['\"]([^'\"]+)['\"]", "gtag"),
    (r"\bga\(\s*['\"]send['\"]\s*,\s*['\"]([^'\"]+)['\"]", "ga"),
    (r"\bReactGA\d*\.event\(\s*['\"]([^'\"]+)['\"]", "react-ga"),
    (r"\bReactGA\d*\.event\(\s*\{[^}]*?action\s*:\s*['\"]([^'\"]+)['\"]", "react-ga"),
    (r"\$gtag\.event\(\s*['\"]([^'\"]+)['\"]", "vue-gtag"),
    (r"\bamplitude(?:\.getInstance\(\))?\.(?:track|logEvent)\(\s*['\"]([^'\"]+)['\"]", "amplitude"),
    (r"\bmixpanel\.track\(\s*['\"]([^'\"]+)['\"]", "mixpanel"),
    (r"\bposthog\.capture\(\s*['\"]([^'\"]+)['\"]", "posthog"),
    (r"\banalytics\.(?:track|logEvent)\(\s*['\"]([^'\"]+)['\"]", "analytics"),
    (r"\blogEvent\(\s*\w+\s*,\s*['\"]([^'\"]+)['\"]", "firebase"),
    (r"\bfbq\(\s*['\"]track['\"]\s*,\s*['\"]([^'\"]+)['\"]", "fbq"),
    (r"\bttq\.track\(\s*['\"]([^'\"]+)['\"]", "ttq"),
    (r"\bdataLayer\.push\(\s*\{[^}]*event\s*:\s*['\"]([^'\"]+)['\"]", "dataLayer"),
    # 마지막은 generic — 위의 벤더 패턴과 겹치면 build 단계에서 제외된다.
    (r"\b(?:track|logEvent|trackEvent)\(\s*['\"]([^'\"]+)['\"]", "custom"),
]

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_API_ANNOTATION = re.compile(r"^//\s*(?:GET|POST|PUT|PATCH|DELETE)\s+/\S+")
_METHODS = "get|post|put|patch|delete"


# ── 공용 스캐너 유틸 ─────────────────────────────────────────

def _str_lit_at(src: str, i: int):
    """src[i]가 따옴표(' " `)일 때 문자열 리터럴을 읽어 (값, 끝 인덱스)를 반환한다.
    ' " 는 개행에서 끝난다(JSX 텍스트의 아포스트로피 등으로 스캐너가 줄을 넘어
    폭주하지 않게 하는 안전장치). 닫히지 않으면 (None, i+1)."""
    q = src[i]
    j, n = i + 1, len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == q:
            return src[i + 1:j], j + 1
        if c == "\n" and q != "`":
            return None, i + 1
        j += 1
    return None, i + 1


def _find_matching(src: str, open_idx: int, open_ch: str, close_ch: str) -> int:
    """open_idx의 여는 괄호에 대응하는 닫는 괄호 인덱스를 중첩까지 셈해 찾는다.
    문자열 리터럴 안의 괄호는 세지 않는다(예: `if (s === ")")`)."""
    depth, i, n = 0, open_idx, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            _, i = _str_lit_at(src, i)
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_matching_paren(src: str, open_idx: int) -> int:
    return _find_matching(src, open_idx, "(", ")")


def _scan_args(text: str) -> list:
    """텍스트 안의 문자열 리터럴을 (위치, 값, 중첩깊이, 직전 객체키)로 나열한다."""
    out, depth, i, n = [], 0, 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            val, end = _str_lit_at(text, i)
            if val is not None:
                m = re.search(r"([A-Za-z_$][\w$]*)\s*:\s*$", text[max(0, i - 40):i])
                out.append((i, val, depth, m.group(1) if m else None))
            i = end
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        i += 1
    return out


def _collapse(s: str, limit: int = 0) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit - 1] + "…" if limit and len(s) > limit else s


def _tpl(s: str) -> str:
    """템플릿 리터럴 `${expr}` → `{expr}` (문서에서 보기 쉬운 자리표시자)."""
    return re.sub(r"\$\{([^}]*)\}", r"{\1}", s)


def _is_ui_text(t: str) -> bool:
    """사용자에게 보이는 문구로 볼 만한가 (CSS 클래스명·enum 값 등 제외)."""
    return bool(_HANGUL_RE.search(t)) or (" " in t.strip() and re.search(r"[A-Za-z]{2,}", t) is not None)


def _looks_like_message(t: str) -> bool:
    t = t.strip()
    return bool(_HANGUL_RE.search(t)) or (len(t) >= 6 and " " in t) or t.endswith((".", "!", "?"))


# ── 주석 제거 ────────────────────────────────────────────────

def _strip_comments(src: str, markup: bool = False) -> str:
    """주석 처리된 죽은 코드가 실제 정책/화면/API로 오탐되는 것을 막는다.

    문자열 인식 스캐너 — `//`, `/* */`(JSX `{/* */}` 포함, 여러 줄), 마크업
    파일의 `<!-- -->`(여러 줄)을 제거하고 줄 수는 보존한다. 문자열 리터럴 안의
    `//`·`/*`(예: URL, `"/admin/*"`)는 건드리지 않는다. 의도적 API 주석 표기
    (`// POST /api/x`)는 보존한다. 스캐너가 판단을 잘못하는 경우의 실패 방향은
    '덜 지움'(죽은 코드가 남음)이지 '과하게 지움'이 아니다.

    실전 검증 교훈: 이전 구현은 한 줄 주석만 처리해 JSX 블록 주석 안의
    `fetch("/api/old")`가 실제 API로, 주석 속 버튼 문구가 화면 문구로 보고됐다."""
    if markup:
        src = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)),
                     src, flags=re.S)
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            val, end = _str_lit_at(src, i)
            out.append(src[i:end])
            i = end
            continue
        if c == "/" and i + 1 < n:
            nxt = src[i + 1]
            if nxt == "*":
                j = src.find("*/", i + 2)
                j = n if j == -1 else j + 2
                out.append(re.sub(r"[^\n]", " ", src[i:j]))
                i = j
                continue
            if nxt == "/" and (i == 0 or src[i - 1] in " \t\n;{},("):
                j = src.find("\n", i)
                j = n if j == -1 else j
                text = src[i:j]
                if _API_ANNOTATION.match(text):
                    out.append(text)
                i = j
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _is_within(root: pathlib.Path, p: pathlib.Path) -> bool:
    """p의 실제 경로(심볼릭 링크 해석 후)가 root 하위에 있는지 확인 (심링크로 저장소
    밖 파일을 읽는 것을 차단)."""
    try:
        rp = root.resolve()
        rr = p.resolve()
        return rr == rp or rp in rr.parents
    except (OSError, RuntimeError):
        return False


def _walk_safe_files(root: pathlib.Path):
    """root 하위 파일을 순회하되 심볼릭 링크(파일/디렉토리)는 건너뛴다."""
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            continue
        if not p.is_file():
            continue
        if not _is_within(root, p):
            continue
        yield p


def read_sources(root: pathlib.Path) -> dict:
    files = {}
    for p in _walk_safe_files(root):
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if SKIP_NAME_RE.search(p.name):
            continue
        if p.suffix in SRC_EXT or p.name == "package.json":
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if p.name != "package.json":
                text = _strip_comments(text, markup=p.suffix in (".vue", ".html"))
            files[str(p.relative_to(root))] = text
    return files


def load_i18n(root: pathlib.Path) -> dict:
    """로케일 JSON(locales/·i18n/ 등)을 평탄화한 {키: 문구}. 한국어(ko) 파일이
    있으면 그것만, 없으면 전체를 병합(먼저 읽은 값 우선). 못 찾으면 빈 dict."""
    cands = []
    for p in _walk_safe_files(root):
        rel = p.relative_to(root).parts
        if p.suffix != ".json" or p.name == "package.json":
            continue
        if any(part in SKIP_DIRS for part in rel):
            continue
        if not any(part.lower() in I18N_DIRS for part in rel[:-1]):
            continue
        cands.append(p)
    ko = [p for p in cands if re.search(r"(?:^|[^a-z])ko(?:[^a-z]|$)", str(p.relative_to(root)).lower())]
    out = {}

    def flat(prefix, v):
        if isinstance(v, dict):
            for k, vv in v.items():
                flat(f"{prefix}.{k}" if prefix else str(k), vv)
        elif isinstance(v, str):
            out.setdefault(prefix, v)

    for p in (ko or cands):
        try:
            flat("", json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            continue
    return out


# ── JSX 태그 파서 ────────────────────────────────────────────

def _parse_jsx_open_tag(src: str, i: int):
    """src[i] == '<' 인 여는 태그를 파싱해 (태그명, 속성 dict, 끝 인덱스(exclusive),
    self_closing)을 반환. 속성값은 문자열 리터럴이면 따옴표 안쪽, `{...}`면 중괄호
    안쪽 원문. 실패하면 None."""
    m = re.match(r"<([A-Za-z][\w.]*)", src[i:i + 80])
    if not m:
        return None
    name = m.group(1)
    j = i + m.end()
    attrs, n = {}, len(src)
    while j < n:
        while j < n and src[j].isspace():
            j += 1
        if j >= n:
            return None
        if src.startswith("/>", j):
            return name, attrs, j + 2, True
        if src[j] == ">":
            return name, attrs, j + 1, False
        if src[j] == "{":  # {...spread}
            e = _find_matching(src, j, "{", "}")
            if e == -1:
                return None
            j = e + 1
            continue
        am = re.match(r"[\w:.@-]+", src[j:j + 80])
        if not am:
            return None
        key = am.group(0)
        j += am.end()
        k = j
        while k < n and src[k].isspace():
            k += 1
        if k < n and src[k] == "=":
            k += 1
            while k < n and src[k].isspace():
                k += 1
            if k >= n:
                return None
            if src[k] in "'\"":
                val, end = _str_lit_at(src, k)
                if val is None:
                    return None
                attrs[key] = val
                j = end
            elif src[k] == "{":
                e = _find_matching(src, k, "{", "}")
                if e == -1:
                    return None
                attrs[key] = src[k + 1:e]
                j = e + 1
            else:
                return None
        else:
            attrs[key] = True
    return None


# ── 1-A. 라우트 ──────────────────────────────────────────────

_GUARD_RANK = {"public": 0, "custom": 1, "login": 2}


def _guard_rank(g: str) -> int:
    return 3 if g.startswith("role:") else _GUARD_RANK.get(g, 0)


def _merge_guard(parent: str, own: str) -> str:
    """부모(레이아웃) 가드는 자식에게 상속된다. 더 강한 가드를 채택."""
    return own if _guard_rank(own) >= _guard_rank(parent) else parent


def _roles_from_attrs(attrs: dict) -> list:
    roles = []
    for k in _ROLE_ATTRS:
        v = attrs.get(k)
        if isinstance(v, str):
            roles += [x[1] for x in _scan_args(v)] or [v.strip()]
    return [r for r in roles if r]


def _component_and_guard(elem_str: str) -> tuple:
    """JSX element 문자열에서 (페이지 컴포넌트명, 보호등급)을 파싱한다.

    가드 판정은 태그 이름 패턴(`Require*`, `*Guard`, `*Protected*`, `*Private*` 등)과
    HOC(`withAuth(Page)`)를 모두 본다. 실전 검증 발견: 이전에는 `RequireAuth`라는
    이름만 가드로 인식해 `PrivateRoute`로 감싼 라우트를 전부 '공개'로, 컴포넌트를
    'PrivateRoute'로 잘못 보고했다(정반대 사실). 가드 래퍼는 자식을 감싸는
    (`</Tag>`가 있는) 경우에만 가드로 본다 — `<AuthCallback />` 같은 화면 오탐 방지."""
    guard, roles = "public", []
    page = None
    for m in re.finditer(r"<([A-Za-z][\w.]*)\b", elem_str):
        tag = m.group(1)
        wraps = f"</{tag}>" in elem_str
        if wraps and _GUARD_TAG_RE.match(tag):
            parsed = _parse_jsx_open_tag(elem_str, m.start())
            attrs = parsed[1] if parsed else {}
            r = _roles_from_attrs(attrs)
            if not r and re.search(r"Admin", tag):
                r = ["admin"]
            roles += r
            guard = _merge_guard(guard, f"role:{','.join(roles)}" if roles else "login")
            continue
        if tag in WRAPPER_COMPONENTS or _WRAPPER_NAME_RE.search(tag):
            continue
        if page is None:
            page = tag
    if guard.startswith("role:") or guard == "login":
        pass
    hm = _GUARD_HOC_RE.search(elem_str)
    if hm and page is None:
        page = hm.group(2)
        guard = _merge_guard(guard, "login")
    if page is None:
        tags = re.findall(r"<([A-Za-z][\w.]*)\b", elem_str)
        page = tags[0] if tags else "?"
    if page == "Navigate":
        nm = re.search(r"<Navigate\b[^>]*?\bto=(?:\{\s*)?['\"`]([^'\"`]+)", elem_str)
        page = f"(리다이렉트 → {nm.group(1)})" if nm else "(리다이렉트)"
    if guard.startswith("role:") and roles:
        guard = f"role:{','.join(dict.fromkeys(roles))}"
    return page, guard


def _basename_no_ext(path: str) -> str:
    base = path.rstrip("/").split("/")[-1]
    return base.split(".")[0] or path


def _join_path(parent: str, p: str) -> str:
    if p == "*" and parent in ("", "/"):
        return "*"
    if p.startswith("/"):
        full = p
    else:
        full = (parent.rstrip("/") + "/" + p) if p else (parent or "/")
    if len(full) > 1:
        full = full.rstrip("/")
    return full or "/"


_META_AUTH_RE = re.compile(
    r"\b(?:requires?Auth\w*|requires?Login|requireAuthentication|auth|authRequired|"
    r"needAuth|needLogin|isAuth|isPrivate|private|protected)\s*:\s*true")
_META_ROLE_RE = re.compile(
    r"\b(?:roles?|permissions?|allowedRoles|requiredRoles?|authorit(?:y|ies))\s*:\s*"
    r"(\[[^\]]*\]|['\"][^'\"]*['\"])")


def _guard_from_object(own: str) -> str:
    """Vue/객체형 라우트의 `meta`·`beforeEnter`·`loader`에서 가드를 판정."""
    guard = "public"
    mm = re.search(r"\bmeta\s*:\s*\{", own)
    meta = ""
    if mm:
        e = _find_matching(own, mm.end() - 1, "{", "}")
        meta = own[mm.end() - 1:e + 1 if e != -1 else len(own)]
    text = meta or own
    if _META_AUTH_RE.search(text):
        guard = "login"
    rm = _META_ROLE_RE.search(text)
    if rm:
        roles = [x[1] for x in _scan_args(rm.group(1))]
        if roles:
            guard = f"role:{','.join(roles)}"
    if guard == "public" and re.search(r"\bloader\s*:\s*\w*[Aa]uth\w*", own):
        guard = "login"
    if guard == "public" and re.search(r"\bbeforeEnter\b", own):
        guard = "custom"
    return guard


def _array_span_after(src: str, idx: int):
    """idx 이후 첫 `[`의 (시작, 끝) 인덱스."""
    b = src.find("[", idx)
    if b == -1:
        return None
    e = _find_matching(src, b, "[", "]")
    return (b, e) if e != -1 else None


def _top_level_objects(arr: str) -> list:
    """배열 본문에서 최상위 `{...}` 객체들의 (시작, 끝) 인덱스."""
    objs, i, n = [], 0, len(arr)
    while i < n:
        c = arr[i]
        if c in "'\"`":
            _, i = _str_lit_at(arr, i)
            continue
        if c == "{":
            e = _find_matching(arr, i, "{", "}")
            if e == -1:
                break
            objs.append((i, e))
            i = e + 1
            continue
        if c in "([":
            e = _find_matching(arr, i, c, ")" if c == "(" else "]")
            i = (e + 1) if e != -1 else i + 1
            continue
        i += 1
    return objs


def _parse_route_objects(arr: str, parent_path: str, parent_guard: str, fname: str,
                         out: list, base: int, consumed: list) -> None:
    """객체형 라우트 배열(React Router `createBrowserRouter`, Vue Router `routes`)을
    children 중첩까지 재귀 파싱한다. 중괄호를 정확히 세므로 meta 같은 중첩 객체와
    children 배열이 있어도 경로·가드가 섞이지 않는다."""
    for s, e in _top_level_objects(arr):
        obj = arr[s:e + 1]
        children_arr = None
        own = obj
        cm = re.search(r"\bchildren\s*:\s*\[", obj)
        if cm:
            b = cm.end() - 1
            ce = _find_matching(obj, b, "[", "]")
            if ce != -1:
                children_arr = obj[b + 1:ce]
                own = obj[:b] + " " * (ce - b + 1) + obj[ce + 1:]
        pm = re.search(r"\bpath\s*:\s*(['\"`])(.*?)\1", own)
        is_index = bool(re.search(r"\bindex\s*:\s*true", own))
        raw = pm.group(2) if pm else ""
        full = _join_path(parent_path, raw) if (pm or is_index) else (parent_path or "/")
        nm = re.search(r"\bname\s*:\s*['\"]([^'\"]+)['\"]", own)
        guard = _merge_guard(parent_guard, "public")
        comp = None
        if re.search(r"\belement\s*:", own):
            comp, g = _component_and_guard(own[own.index("element"):])
            guard = _merge_guard(guard, g)
        else:
            cm2 = re.search(r"\b[Cc]omponent\s*:\s*(?:\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]"
                            r"|(?:\w+\(\s*)?([A-Z]\w*))", own)
            lm = re.search(r"\blazy\s*:\s*\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]", own)
            if cm2:
                comp = _basename_no_ext(cm2.group(1)) if cm2.group(1) else cm2.group(2)
            elif lm:
                comp = _basename_no_ext(lm.group(1))
            hm = _GUARD_HOC_RE.search(own)
            if hm and not comp:
                comp = hm.group(2)
            if hm:
                guard = _merge_guard(guard, "login")
        guard = _merge_guard(guard, _guard_from_object(own))
        if comp and (pm or is_index or not children_arr):
            out.append({"path": full, "component": comp, "guard": guard,
                        "source": fname, "name": nm.group(1) if nm else ""})
        if children_arr is not None:
            _parse_route_objects(children_arr, full if (pm or is_index) else parent_path,
                                 guard, fname, out, base, consumed)


_ROUTE_ARRAY_RE = re.compile(
    r"(?:create(?:Browser|Hash|Memory)Router\(|useRoutes\(|"
    r"\b(?:routes|routeConfig|routerConfig|appRoutes|\w*Routes)\s*(?::\s*[\w<>\[\], .]+)?\s*[=:]\s*)")


def _scan_jsx_routes(src: str, fname: str, out: list) -> None:
    """React Router JSX `<Route>`를 중첩(레이아웃 라우트·index·상속 가드)까지 파싱."""
    stack = []  # (full_path, guard)
    skip_until = 0
    for m in re.finditer(r"<(/?)([A-Za-z]*Route)\b", src):
        if m.start() < skip_until:
            continue
        if m.group(1):  # 닫는 태그
            if stack:
                stack.pop()
            skip_until = m.end()
            continue
        parsed = _parse_jsx_open_tag(src, m.start())
        if not parsed:
            continue
        tag, attrs, end, self_closing = parsed
        skip_until = end
        parent_path, parent_guard = stack[-1] if stack else ("", "public")
        raw = attrs.get("path")
        if isinstance(raw, str) and raw.strip().startswith(("'", '"', "`")):
            raw = raw.strip()[1:-1]
        is_index = "index" in attrs
        has_path = isinstance(raw, str)
        full = _join_path(parent_path, raw) if has_path else (
            _join_path(parent_path, "") if is_index else parent_path)
        if is_index and not has_path:
            full = parent_path or "/"
        guard = parent_guard
        comp = None
        el = attrs.get("element")
        if isinstance(el, str):
            comp, g = _component_and_guard(el)
            guard = _merge_guard(guard, g)
        else:
            cv = attrs.get("component") or attrs.get("Component")
            if isinstance(cv, str):
                hm = _GUARD_HOC_RE.search(cv)
                if hm:
                    comp = hm.group(2)
                    guard = _merge_guard(guard, "login")
                else:
                    comp = cv.strip()
        # v5 스타일 `<PrivateRoute path=... component={X}/>` — 태그명 자체가 가드
        if tag != "Route" and _GUARD_TAG_RE.match(tag + "") or (
                tag != "Route" and re.search(r"(Private|Protected|Auth|Guard)", tag)):
            roles = _roles_from_attrs(attrs)
            guard = _merge_guard(guard, f"role:{','.join(roles)}" if roles else "login")
        if comp and (has_path or is_index or self_closing):
            out.append({"path": full, "component": comp, "guard": guard,
                        "source": fname, "name": ""})
        if not self_closing:
            stack.append((full if (has_path or is_index) else parent_path, guard))


def _next_route_path(parts: list) -> str:
    segs = []
    for p in parts:
        if p.startswith("(") and p.endswith(")"):
            continue  # 라우트 그룹
        if p.startswith("@"):
            return ""  # 병렬 슬롯
        p = re.sub(r"^\[\[\.\.\.(\w+)\]\]$", "*", p)
        p = re.sub(r"^\[\.\.\.(\w+)\]$", "*", p)
        p = re.sub(r"^\[(\w+)\]$", r":\1", p)
        p = re.sub(r"^_(\w+)$", r":\1", p) if p.startswith("_") and p != "_" else p
        segs.append(p)
    return "/" + "/".join(s for s in segs if s)


def _pascal(parts: list) -> str:
    words = []
    for p in parts:
        words += re.findall(r"[A-Za-z0-9]+", p)
    return "".join(w[:1].upper() + w[1:] for w in words) or "Index"


def extract_file_routes(files: dict) -> list:
    """파일 기반 라우팅: Next.js(app/·pages/)·Nuxt(pages/). middleware의 matcher에
    걸리는 라우트는 가드를 `custom`(수동 확인)으로 표기한다."""
    pkg_text = " ".join(v for k, v in files.items() if k.endswith("package.json"))
    has_next = bool(re.search(r'"next"\s*:', pkg_text)) or any(
        re.match(r"^(?:src/)?app/layout\.\w+$", k) for k in files)
    has_nuxt = bool(re.search(r'"nuxt3?"\s*:', pkg_text))
    routes = []
    for fname in sorted(files):
        src = files[fname]
        m = re.match(r"^(?:.*?/)?(?:src/)?app/((?:.*/)?)page\.(?:tsx|jsx|js|ts)$", fname) if has_next else None
        kind = "app"
        if not m and has_next:
            m = re.match(r"^(?:.*?/)?(?:src/)?pages/(.+)\.(?:tsx|jsx|js|ts)$", fname)
            kind = "pages"
            if m and (m.group(1).startswith(("_app", "_document", "_error", "api/")) or "/_" in m.group(1)):
                m = None
        if not m and has_nuxt:
            m = re.match(r"^(?:.*?/)?pages/(.+)\.vue$", fname)
            kind = "nuxt"
        if m:
            rel = m.group(1)
            parts = [p for p in rel.split("/") if p]
            if kind in ("pages", "nuxt") and parts:
                parts[-1] = re.sub(r"\.\w+$", "", parts[-1])
                if parts[-1] == "index":
                    parts = parts[:-1]
            path = _next_route_path(parts)
            if path == "" or path.startswith("//"):
                continue
            dm = re.search(r"export\s+default\s+(?:async\s+)?function\s*\*?\s*([A-Z]\w*)", src) or \
                re.search(r"export\s+default\s+(?:class\s+)?([A-Z]\w*)\s*;?\s*$", src, re.M)
            comp = dm.group(1) if dm else (_pascal(parts) + ("Page" if kind != "nuxt" else ""))
            if kind == "nuxt":
                comp = _basename_no_ext(fname)
            guard = "public"
            if kind == "nuxt" and re.search(r"definePageMeta\([^)]*middleware", src, re.S):
                guard = "custom"
            routes.append({"path": path, "component": comp, "guard": guard,
                           "source": fname, "name": "", "file_defined": True})
            continue
        # 라우트 핸들러(API)
        am = re.match(r"^(?:.*?/)?(?:src/)?app/((?:.*/)?)route\.(?:ts|js)$", fname) if has_next else None
        pm = re.match(r"^(?:.*?/)?(?:src/)?pages/api/(.+)\.(?:ts|js)$", fname) if has_next else None
        if am or pm:
            parts = [p for p in (am.group(1) if am else "api/" + pm.group(1)).split("/") if p]
            if pm and parts and parts[-1] == "index":
                parts = parts[:-1]
            path = _next_route_path(parts)
            hm = re.findall(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b", src)
            label = "(API 핸들러" + (": " + "/".join(sorted(set(hm))) if hm else "") + ")"
            routes.append({"path": path or "/", "component": label, "guard": "public",
                           "source": fname, "name": ""})
    # middleware.matcher → 보호 후보
    for fname, src in files.items():
        if re.match(r"^(?:.*?/)?(?:src/)?middleware\.(?:ts|js)$", fname) and routes:
            mm = re.search(r"matcher\s*:\s*(\[[^\]]*\]|['\"][^'\"]*['\"])", src, re.S)
            prefixes = []
            if mm:
                for _, v, _, _ in _scan_args(mm.group(1)):
                    if v.startswith("/(") or v in ("/:path*", "/(.*)"):
                        prefixes.append("/")
                    else:
                        prefixes.append(re.sub(r"/:[\w*+?]+.*$|/\(.*$|\*.*$", "", v) or "/")
            for r in routes:
                if r["component"].startswith("(API"):
                    continue
                if any(pf == "/" or r["path"] == pf or r["path"].startswith(pf + "/") for pf in prefixes):
                    r["guard"] = _merge_guard(r["guard"], "custom")
    return routes


def extract_routes(files: dict) -> list:
    routes = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        consumed = []
        # 객체형 라우트 배열 (React Router createBrowserRouter / Vue Router routes)
        for m in _ROUTE_ARRAY_RE.finditer(src):
            if any(a <= m.start() < b for a, b in consumed):
                continue
            span = _array_span_after(src, m.end() - 1 if src[m.end() - 1] == "(" else m.end() - 1)
            if not span:
                continue
            b, e = span
            if src[m.end():b].strip() not in ("", "(") and "\n" in src[m.end():b]:
                continue
            if "path" not in src[b:e] and "index" not in src[b:e]:
                continue
            consumed.append((b, e))
            _parse_route_objects(src[b + 1:e], "", "public", fname, routes, b, consumed)
        # React Router JSX <Route>
        if "<Route" in src or "Route " in src:
            _scan_jsx_routes(src, fname, routes)
    routes += extract_file_routes(files)
    uniq = {(r["path"], r["source"], r["component"]): r for r in routes}
    return sorted(uniq.values(), key=lambda r: (r["path"], r["source"], r["component"]))


# ── 1-B. 컴포넌트 ────────────────────────────────────────────

_COMP_NAME_RE = re.compile(r"^[A-Z]\w*$")
_REL_IMPORT = r"""["'](?:\.{1,2}/|@/|~/|src/)"""


def _is_component_name(name: str) -> bool:
    """PascalCase만 컴포넌트로 본다 — SCREAMING_CASE 상수(`MAX_QTY`)는 제외.
    정확성 검증 발견: `export const BASE_SHIPPING = ...`이 컴포넌트 표에 섞였다."""
    return bool(_COMP_NAME_RE.match(name)) and bool(re.search(r"[a-z]", name))


def extract_components(files: dict, routes: list = None) -> list:
    """컴포넌트(PascalCase)의 정의/참조를 수집한다. named export/import, async
    default export, HOC 래핑(`export default memo(Foo)`), 동적 import, `.vue` 파일,
    `@/` 별칭 import도 인식한다."""
    defined, referenced = {}, set()
    for fname, src in files.items():
        if fname.endswith(".vue"):
            defined.setdefault(_basename_no_ext(fname), fname)
        if fname.endswith("package.json"):
            continue
        for m in re.finditer(r"export\s+default\s+(?:async\s+)?(?:function\s*\*?|class)\s+([A-Z]\w*)", src):
            defined[m.group(1)] = fname
        for m in re.finditer(r"export\s+default\s+([A-Z]\w*)\s*;?", src):
            defined.setdefault(m.group(1), fname)
        for m in re.finditer(r"export\s+default\s+[\w.]+\(\s*([A-Z]\w*)\s*[,)]", src):
            defined.setdefault(m.group(1), fname)
        for m in re.finditer(r"export\s+(?:const|let|var|function|class)\s+([A-Z]\w*)", src):
            defined.setdefault(m.group(1), fname)
        for m in re.finditer(r"import\s+([A-Z]\w*)\s+from\s+" + _REL_IMPORT, src):
            referenced.add(m.group(1))
        for m in re.finditer(r"import\s+\{([^}]+)\}\s+from\s+" + _REL_IMPORT, src):
            for name in m.group(1).split(","):
                name = name.split(" as ")[-1].strip()
                if _COMP_NAME_RE.match(name):
                    referenced.add(name)
        for m in re.finditer(r"import\(\s*['\"](?:\.{1,2}/|@/|~/|src/)([^'\"]+)['\"]", src):
            base = _basename_no_ext(m.group(1))
            if _COMP_NAME_RE.match(base):
                referenced.add(base)
    for r in routes or []:
        c = r["component"]
        if r.get("file_defined"):
            defined.setdefault(c, r["source"])
        elif _is_component_name(c):
            referenced.add(c)
    names = {n for n in (referenced | set(defined)) if _is_component_name(n)}
    return [{"name": n, "source": defined.get(n, ""), "analyzed": n in defined}
            for n in sorted(names)]


# ── 1-C. API / 상수 / 검증·차단 규칙 ─────────────────────────

_GENERIC = r"(?:<[^()]*?>)?"  # axios.get<Order[]>(...) 같은 TS 제네릭


def _norm_endpoint(s: str) -> str:
    return _tpl(s).strip()


def extract_api_calls(files: dict) -> list:
    calls = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        for m in re.finditer(r'\bfetch\(\s*[\'"`]([^\'"`]+)[\'"`]', src):
            paren_idx = src.index("(", m.start())
            close_idx = _find_matching_paren(src, paren_idx)
            call_text = src[paren_idx:close_idx + 1] if close_idx != -1 else m.group(0)
            method = "GET"
            m_method = re.search(r'method:\s*[\'"](\w+)[\'"]', call_text)
            if m_method:
                method = m_method.group(1).upper()
            calls.append({"endpoint": _norm_endpoint(m.group(1)), "method": method, "source": fname})
        # Nuxt/SWR/ky 계열: $fetch("/api/x"), useFetch("/api/x"), useSWR("/api/x")
        for m in re.finditer(r'\b(?:\$fetch|useFetch|useLazyFetch|useSWR|ky)\(\s*[\'"`]([^\'"`]+)[\'"`]', src):
            close_idx = _find_matching_paren(src, src.index("(", m.start()))
            call_text = src[m.start():close_idx + 1] if close_idx != -1 else m.group(0)
            mm = re.search(r'method:\s*[\'"](\w+)[\'"]', call_text)
            calls.append({"endpoint": _norm_endpoint(m.group(1)),
                          "method": mm.group(1).upper() if mm else "GET", "source": fname})
        # axios 직접 호출 및 인스턴스(`const http = axios.create()` → `http.get<T>("/x")`)
        # 호출. 정확성 검증 발견: 제네릭 `get<Order[]>(` 형태를 놓쳐 API 일부가 누락됐다.
        for m in re.finditer(
                r"\b[\w$]+(?:\.[\w$]+)*\.(" + _METHODS + r")" + _GENERIC + r"\(\s*[\'\"`]"
                r"(/[^\'\"`]*|https?://[^\'\"`]+|\$\{[^}]+\}[^\'\"`]*)", src):
            calls.append({"endpoint": _norm_endpoint(m.group(2)), "method": m.group(1).upper(),
                          "source": fname})
        for m in re.finditer(r"//\s*(GET|POST|PUT|PATCH|DELETE)\s+(/\S+)", src):
            calls.append({"endpoint": m.group(2), "method": m.group(1),
                          "source": fname + " (주석)"})
    uniq = {}
    for c in calls:
        key = (c["endpoint"], c["method"])
        # 실제 호출 근거가 있으면 주석 근거보다 우선
        if key not in uniq or "(주석)" in uniq[key]["source"]:
            uniq[key] = c
    return sorted(uniq.values(), key=lambda c: (c["endpoint"], c["method"], c["source"]))


def extract_base_urls(files: dict) -> list:
    out = set()
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        for m in re.finditer(r"\bbaseURL\s*:\s*([^,\n}]+)", src):
            out.add((_collapse(m.group(1)), fname))
    return sorted(out)


def extract_constants(files: dict) -> list:
    """SCREAMING_CASE 상수의 값. 숫자·문자열뿐 아니라 배열/객체 리터럴(상태 목록,
    라벨 매핑 등)도 수집한다 — 정책서의 코드값 정의표 근거가 된다."""
    consts = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        for m in re.finditer(
                r"\bconst\s+([A-Z][A-Z0-9_]+)\s*(?::[^=\n]+)?=\s*"
                r"(?:(-?[\d_.]+)\b|(['\"`])((?:[^'\"`\\\n]|\\.){0,80})\3|([\[{]))", src):
            name = m.group(1)
            if m.group(2) is not None:
                val = m.group(2)
            elif m.group(3):
                val = f'"{m.group(4)}"'
            else:
                op = m.end() - 1
                close = _find_matching(src, op, m.group(5), "]" if m.group(5) == "[" else "}")
                if close == -1:
                    continue
                val = _collapse(src[op:close + 1], 160)
            consts.append({"name": name, "value": val, "source": fname})
    uniq = {(c["name"], c["source"]): c for c in consts}
    return sorted(uniq.values(), key=lambda c: (c["name"], c["source"]))


# ── 메시지 / 규칙 공용: if 블록 + 메시지 항목 ─────────────────

_MSG_KEYS = {"title", "content", "message", "msg", "text", "description", "okText",
             "cancelText", "confirmButtonText", "cancelButtonText", "html", "header",
             "required_error", "invalid_type_error", "error", "errorMessage", "label"}
_BUTTON_KEYS = {"okText", "cancelText", "confirmButtonText", "cancelButtonText"}
_TYPE_WORDS = {"error", "success", "warning", "warn", "info", "question", "danger"}
_DIALOG_OBJS = {"Modal", "Swal", "swal", "ElMessageBox", "$confirm", "$alert"}

_NOTIFY_RE = re.compile(
    r"(?<![\w$.])(?:this\.|window\.|vm\.|app\.)?"
    r"(alert|confirm|prompt|toast|Toast|message|Message|notification|notify|Notify|"
    r"Swal|swal|Modal|ElMessageBox|ElMessage|ElNotification|\$toast|\$message|\$notify|"
    r"\$alert|\$confirm|enqueueSnackbar|showToast|showAlert|showMessage|snackbar)"
    r"(?:\.(error|success|warning|warn|info|loading|fire|confirm|alert|show|open|danger))?\s*\(")
_NEEDS_METHOD = {"message", "Message", "notification", "Modal", "ElMessageBox"}
_SETTER_RE = re.compile(
    r"(?<![\w$])set[A-Z]?\w*(?:Error|Err|Message|Msg|Alert|Toast|Notice|Warning|Success|"
    r"Feedback|Status|Text)\w*\s*\(")
_ASSIGN_RE = re.compile(
    r"(?<![\w$])[\w$.]*?(?:[Ee]rr(?:or)?s?|[Mm]sg|[Mm]essage|[Ww]arn(?:ing)?|[Nn]otice|"
    r"[Hh]elp(?:er)?Text|[Ff]eedback)[\w$]*(?:\.value|\.\w+|\[[^\]\n]+\])*\s*=(?!=)\s*(?=['\"`])")
_PROP_RE = re.compile(
    r"\b(?:message|msg|errorMessage|errMsg|error|helperText|errorText|help)\s*:\s*(?=['\"`])")
_RETURN_LIT_RE = re.compile(r"\breturn\s+(?=['\"`])")
_VALID_RE = re.compile(
    r"\.(min|max|length|email|url|regex|uuid|cuid|nonempty|required|positive|negative|"
    r"nonnegative|int|gt|gte|lt|lte|refine|superRefine|matches|oneOf|test|date|startsWith|"
    r"endsWith|includes|ip)\s*\(")
_SCHEMA_LIB_RE = re.compile(
    r"""from\s+['"](?:zod|yup|joi|valibot|vee-validate|@vuelidate/[\w-]+|class-validator)['"]|"""
    r"""require\(['"](?:zod|yup|joi)['"]\)|\bz\.\w+\(""")
_I18N_CALL_RE = re.compile(r"(?<![\w$])\$?t\(\s*(?=['\"`])")


def _method_kind(obj: str, method: str) -> str:
    dlg = obj in _DIALOG_OBJS
    suffix = "대화상자" if dlg else "알림"
    if method in ("error", "danger"):
        return f"에러({suffix})"
    if method in ("warning", "warn"):
        return f"경고({suffix})"
    if method == "success":
        return f"성공({suffix})"
    if method in ("info", "loading"):
        return f"안내({suffix})"
    if method in ("confirm", "fire", "show", "open") or dlg:
        return f"확인({suffix})" if method != "fire" else f"대화상자({obj})"
    if obj == "alert":
        return "확인(alert)"
    if obj == "confirm":
        return "확인(confirm)"
    if obj == "prompt":
        return "입력(prompt)"
    return f"알림({obj.lstrip('$')})"


_PRIO = {"에러(검증)": 2, "에러": 2}


def _kind_prio(kind: str) -> int:
    if kind in ("UI 텍스트", "UI 텍스트(조건부)", "placeholder", "aria-label") or kind.startswith("속성:"):
        return 0
    if kind in ("에러(속성)", "안내(속성)"):
        return 1
    return 3 if "(알림)" in kind or "대화상자" in kind or kind.startswith(
        ("확인(", "입력(", "알림(")) else 2


def _if_blocks(src: str) -> list:
    """`if (cond) …` 블록 목록: {cond, body_start, body_end, body}."""
    blocks = []
    for m in re.finditer(r"\bif\s*\(", src):
        p = m.end() - 1
        c = _find_matching_paren(src, p)
        if c == -1:
            continue
        cond = _collapse(src[p + 1:c], 160)
        j = c + 1
        while j < len(src) and src[j].isspace():
            j += 1
        if j >= len(src):
            continue
        if src[j] == "{":
            e = _find_matching(src, j, "{", "}")
            if e == -1:
                continue
            bs, be = j + 1, e
        else:
            e = src.find(";", j)
            nl = src.find("\n", j)
            if e == -1:
                e = nl if nl != -1 else len(src)
            bs, be = j, e + 1
        blocks.append({"cond": cond, "start": bs, "end": be, "body": src[bs:be]})
    return blocks


def _innermost(blocks: list, pos: int):
    best = None
    for b in blocks:
        if b["start"] <= pos < b["end"] and (best is None or (b["end"] - b["start"]) < (best["end"] - best["start"])):
            best = b
    return best


def _text_cond(src: str, text_start: int) -> str:
    """JSX/Vue 텍스트 노드의 노출 조건: 직전 여는 태그의 `v-if`/`v-show`, 또는
    `{cond && <tag>텍스트</tag>}`·`{cond ? <tag>…` 형태의 단락/삼항 평가식.
    여는 태그는 `_parse_jsx_open_tag`로 정확히 파싱한다(속성 안의 `=>`·`{}` 대응)."""
    lo = max(0, text_start - 600)
    before = src[lo:text_start]
    tag_start = None
    for m in re.finditer(r"<[A-Za-z]", before):
        parsed = _parse_jsx_open_tag(src, lo + m.start())
        if parsed and parsed[2] == text_start:
            tag_start = m.start()
            attrs = parsed[1]
    if tag_start is None:
        return ""
    for key in ("v-if", "v-else-if", "v-show"):
        if isinstance(attrs.get(key), str):
            return f"{key}: {_collapse(attrs[key], 100)}"
    if "v-else" in attrs:
        return "v-else"
    pre = before[:tag_start]
    am = re.search(r"\{\s*([^{}<>]+?)\s*&&\s*\(?\s*$", pre)
    if am:
        return _collapse(am.group(1), 100)
    qm = re.search(r"\{\s*([^{}<>?]+?)\s*\?\s*\(?\s*$", pre)
    if qm:
        return _collapse(qm.group(1), 100)
    return ""


def _message_items(src: str, i18n: dict = None) -> list:
    """사용자 노출 문구를 (위치, 문구, 유형) 목록으로 수집한다(조건 연결 전)."""
    items = []

    def add(pos, text, kind):
        text = _tpl(text).strip()
        if not text:
            return
        if len(text) < 2 and not _HANGUL_RE.search(text):
            return
        items.append({"pos": pos, "text": text, "kind": kind})

    # 알림/대화상자/alert/toast
    for m in _NOTIFY_RE.finditer(src):
        obj, method = m.group(1), m.group(2)
        if obj in _NEEDS_METHOD and not method:
            continue
        op = m.end() - 1
        cl = _find_matching_paren(src, op)
        if cl == -1:
            continue
        args = src[op + 1:cl]
        kind = _method_kind(obj, method or "")
        for apos, val, depth, key in _scan_args(args):
            if depth == 0 and key is None:
                pass
            elif key in _MSG_KEYS:
                pass
            else:
                continue
            if val.strip().lower() in _TYPE_WORDS:
                continue
            k = f"버튼({obj})" if key in _BUTTON_KEYS else kind
            add(op + 1 + apos, val, k)
    # set*Error("…") 류
    for m in _SETTER_RE.finditer(src):
        op = m.end() - 1
        cl = _find_matching_paren(src, op)
        if cl == -1:
            continue
        for apos, val, depth, key in _scan_args(src[op + 1:cl]):
            if depth <= 1 and _looks_like_message(val):
                add(op + 1 + apos, val, "에러" if re.search(r"Err", m.group(0)) else "안내")
                break
    # error.value = "…" / errors.email = "…"
    for m in _ASSIGN_RE.finditer(src):
        val, _ = _str_lit_at(src, m.end())
        if val and _looks_like_message(val):
            add(m.end(), val, "에러" if re.search(r"[Ee]rr", m.group(0)) else "안내")
    for m in _PROP_RE.finditer(src):
        val, _ = _str_lit_at(src, m.end())
        if val and _looks_like_message(val):
            add(m.end(), val, "에러(속성)")
    for m in _RETURN_LIT_RE.finditer(src):
        val, _ = _str_lit_at(src, m.end())
        if val and _looks_like_message(val) and not val.startswith("/"):
            add(m.end(), val, "에러")
    # zod / yup / joi 검증 메시지
    if _SCHEMA_LIB_RE.search(src):
        for m in _VALID_RE.finditer(src):
            op = m.end() - 1
            cl = _find_matching_paren(src, op)
            if cl == -1:
                continue
            args = src[op + 1:cl]
            for apos, val, depth, key in _scan_args(args):
                if not (depth == 0 or key in _MSG_KEYS):
                    continue
                if m.group(1) == "test" and re.match(r"^[\w.-]+$", val):
                    continue
                if re.match(r"^[gimsuy]{1,6}$", val) or not val.strip():
                    continue
                add(op + 1 + apos, val, "에러(검증)")
                first = _scan_args(args)[0][0] if _scan_args(args) else len(args)
                head = _collapse(re.split(r",\s*(?=['\"`])", args, maxsplit=1)[0], 40)
                head = "" if head.startswith(("'", '"', "`", "{")) else head
                fm = re.findall(r"([\w$]+)\s*:\s*(?:z|yup|Yup|Joi|v)\.", src[max(0, m.start() - 400):m.start()])
                items[-1]["cond_override"] = (f"{fm[-1]}: " if fm else "") + f".{m.group(1)}({head})"
    for m in re.finditer(r"""\b(?:required_error|invalid_type_error)\s*:\s*(?=['"`])""", src):
        val, _ = _str_lit_at(src, m.end())
        if val:
            add(m.end(), val, "에러(검증)")
    # i18n 키
    for m in _I18N_CALL_RE.finditer(src):
        val, _ = _str_lit_at(src, m.end())
        if val and re.match(r"^[\w.:-]+$", val):
            if i18n and val in i18n:
                add(m.end(), i18n[val], "i18n(ko)")
            else:
                add(m.end(), val, "i18n 키(문구 미확인)")
    # placeholder / aria-label / 기타 UI 속성
    for m in re.finditer(r'\bplaceholder="([^"]+)"', src):
        add(m.start(1), m.group(1), "placeholder")
    for m in re.finditer(r'\baria-label="([^"]+)"', src):
        add(m.start(1), m.group(1), "aria-label")
    for m in re.finditer(r'(?<![\w:-])(title|alt|label|emptyText|helperText)="([^"{]+)"', src):
        add(m.start(2), m.group(2), f"속성:{m.group(1)}")
    # JSX/HTML 텍스트 노드 — 정확성 검증 발견: TS 제네릭(`<Order[]>(`)·화살표(`=>`)가
    # `>…<`로 오인돼 코드 조각이 문구로 수집됐다. 코드 표지(; => && || ==)와 직전
    # 문자(`=`,`-`,`]`)를 보고 걸러낸다.
    for m in re.finditer(r">([^<>{}]+)<", src):
        t = m.group(1).strip()
        if not t or (m.start() > 0 and src[m.start() - 1] in "=-]"):
            continue
        if re.search(r";|=>|&&|\|\||==", t) or "\n" in t and re.search(r"\b(?:return|const|let)\b", t):
            continue
        if (not t.isascii()) or (re.search(r"[A-Za-z]{2,}", t) and len(t) > 3):
            items.append({"pos": m.start(1), "text": _tpl(re.sub(r"\s+", " ", t)),
                          "kind": "UI 텍스트", "text_node": True})
    # {cond && "메시지"} / {cond ? "A" : `B`}
    lit = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
    for m in re.finditer(r"\{\s*([^{}]*?)\s*&&\s*" + lit, src):
        v = next(g for g in m.groups()[1:] if g is not None)
        if _is_ui_text(v):
            add(m.start(), v, "UI 텍스트(조건부)")
            items[-1]["cond_override"] = _collapse(m.group(1), 100)
    for m in re.finditer(r"\?\s*" + lit + r"\s*:\s*" + lit, src):
        g = m.groups()
        a = next((x for x in g[:3] if x is not None), None)
        b = next((x for x in g[3:] if x is not None), None)
        pre = src[max(0, m.start() - 100):m.start()]
        pre = re.split(r"[{(\n;]|=>|(?<![=!<>])=(?!=)", pre)[-1].strip()
        for v, neg in ((a, False), (b, True)):
            if v and _is_ui_text(v):
                add(m.start(), v, "UI 텍스트(조건부)")
                if pre:
                    items[-1]["cond_override"] = _collapse(f"!({pre})" if neg else pre, 100)
    return items


def _attach_conditions(src: str, items: list, blocks: list) -> None:
    for it in items:
        cond = it.get("cond_override", "")
        if not cond and it.get("text_node"):
            cond = _text_cond(src, it["pos"])
        b = _innermost(blocks, it["pos"])
        it["block"] = b
        if not cond and b:
            cond = b["cond"]
        it["cond"] = cond or ("-" if it["kind"] in ("UI 텍스트", "placeholder", "aria-label")
                              or it["kind"].startswith("속성:") else "코드 분기")


def extract_messages(files: dict, i18n: dict = None) -> list:
    msgs = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        items = _message_items(src, i18n)
        _attach_conditions(src, items, _if_blocks(src))
        for it in items:
            msgs.append({"text": it["text"], "kind": it["kind"], "cond": it["cond"],
                         "source": fname})
    # 중복 제거: 의미 있는 유형(알림/에러)이 같은 문구의 단순 UI 텍스트를 대체한다.
    strong = {}
    for m in msgs:
        if _kind_prio(m["kind"]) > 0:
            k = (m["text"], m["source"])
            if k not in strong or _kind_prio(m["kind"]) > _kind_prio(strong[k]["kind"]):
                strong[k] = m
    seen, out = set(), []
    for m in sorted(msgs, key=lambda x: (x["source"], x["kind"], x["text"], x["cond"])):
        if _kind_prio(m["kind"]) > 0:
            if strong[(m["text"], m["source"])] is not m:
                continue
        else:
            if (m["text"], m["source"]) in strong:
                continue
        key = (m["text"], m["kind"], m["source"])
        if key not in seen:
            seen.add(key)
            out.append(m)
    return out


# ── 규칙 ─────────────────────────────────────────────────────

def _redirect_targets(body: str) -> list:
    out = []
    for m in re.finditer(r"<Navigate\b[^>]*?\bto=(?:\{\s*)?(['\"`])(.*?)\1", body):
        out.append(m.group(2))
    for m in re.finditer(r"(?:navigate|redirect|\.push|\.replace)\s*\(", body):
        cl = _find_matching_paren(body, m.end() - 1)
        for _, v, _, _ in _scan_args(body[m.end():cl if cl != -1 else len(body)]):
            if v.startswith("/"):
                out.append(v)
    for m in re.finditer(r"\breturn\s+(['\"`])(/[^'\"`]*)\1", body):
        out.append(m.group(2))
    for m in re.finditer(r"\bname\s*:\s*['\"]([^'\"]+)['\"]", body):
        out.append(f"name:{m.group(1)}")
    return [_tpl(t) for t in dict.fromkeys(out)]


def extract_rules(files: dict, i18n: dict = None) -> list:
    """정책 규칙 후보: (1) 메시지를 띄우는 if 조건, (2) 리다이렉트하는 if 조건,
    (3) 값을 반환/계산하는 분기, (4) switch 값 매핑, (5) 상수 간 삼항 계산,
    (6) 입력 속성(min/max/maxLength/disabled).

    실전 검증 발견: 이전 구현은 `if (x) return "msg"`와 `disabled={}`만 잡아 배송비
    계산·등급 할인·최소 주문금액 같은 핵심 비즈니스 규칙이 사실 표에 없었다."""
    rules = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        blocks = _if_blocks(src)
        items = _message_items(src, i18n)
        by_block = {}
        for it in items:
            b = _innermost(blocks, it["pos"])
            if b is not None and _kind_prio(it["kind"]) > 0 and not it["kind"].startswith(("버튼",)):
                by_block.setdefault(id(b), []).append(it)
        for b in blocks:
            body = b["body"]
            msgs = by_block.get(id(b), [])
            stops = bool(re.search(r"\b(?:return|throw)\b", body))
            targets = _redirect_targets(body)
            if msgs:
                texts = " / ".join(f'"{m["text"]}"' for m in msgs[:3])
                effect = f"메시지 {texts}" + (" 후 중단" if stops else "")
                kind = "입력 검증"
            elif targets:
                kind, effect = "접근 제어/이동", "이동 → " + ", ".join(f"`{t}`" for t in targets[:3])
            elif stops:
                rv = re.search(r"\b(?:return|throw)\b\s*([^;\n]*)", body)
                rtxt = rv.group(1).strip() if rv else ""
                if rtxt.startswith(("<", "(<")):
                    shown = _collapse(re.sub(r"<[^>]+>", " ", rtxt), 60)
                    kind, effect = "조건부 렌더링", f'화면 대체 "{shown}"' if shown else "화면 대체"
                elif re.search(r"\bthrow\b[^;\n]*['\"`]", body):
                    tm = re.search(r"\bthrow\b\s*([^;\n]*)", body)
                    kind, effect = "예외 발생", "throw " + _collapse(tm.group(1), 60)
                elif re.match(r"^(?:-?\d|[A-Z][A-Z0-9_]{2,}\b|true\b|false\b|['\"`])", rtxt):
                    # 정책 값(숫자·상수·문자열)을 돌려주는 분기만 규칙으로 본다. `if (!x) return;`
                    # 같은 가드절·`return x`는 노이즈라 제외 — 비프런트엔드 코드에서 규칙 표의
                    # 85%가 이런 행이었다(검증: npm CLI 소스).
                    kind, effect = "조건 반환", "반환 " + _collapse(rtxt, 60)
                else:
                    continue
            elif re.search(r"[A-Z][A-Z0-9_]{2,}|[+\-*/]?=\s*-?\d", body) and len(body) < 240:
                kind, effect = "분기 규칙", _collapse(body, 90)
            else:
                continue
            rules.append({"kind": kind, "condition": b["cond"], "effect": effect, "source": fname})
        # switch/case 값 매핑
        for m in re.finditer(r"\bswitch\s*\(", src):
            cl = _find_matching_paren(src, m.end() - 1)
            if cl == -1:
                continue
            ob = src.find("{", cl)
            if ob == -1:
                continue
            ce = _find_matching(src, ob, "{", "}")
            if ce == -1:
                continue
            body = src[ob + 1:ce]
            pairs = []
            for cm in re.finditer(r"\bcase\s+(['\"`][^'\"`]*['\"`]|[\w.]+)\s*:\s*\{?\s*return\s+([^;\n]+)", body):
                pairs.append(f"{cm.group(1)} → {_collapse(cm.group(2), 30)}")
            dm = re.search(r"\bdefault\s*:\s*\{?\s*return\s+([^;\n]+)", body)
            if dm:
                pairs.append(f"default → {_collapse(dm.group(1), 30)}")
            if pairs:
                rules.append({"kind": "값 매핑", "condition": f"switch ({_collapse(src[m.end():cl], 50)})",
                              "effect": "; ".join(pairs), "source": fname})
        # 상수 간 삼항 계산: x = cond ? 0 : FEE
        val = r"(-?\d[\d_.]*|[A-Z][A-Z0-9_]{2,})"
        for m in re.finditer(r"(?m)^[ \t]*(.*?[^?]|)\?[ \t]*" + val + r"[ \t]*:[ \t]*" + val + r"\b", src):
            raw = m.group(1)
            cond = re.sub(r"^\s*(?:export\s+)?(?:const|let|var)\s+[\w$]+\s*(?::[^=]+)?=\s*|"
                          r"^\s*return\s+|^\s*[\w$.]+\s*=(?!=)\s*", "", raw).strip()
            if cond:
                rules.append({"kind": "조건 계산", "condition": _collapse(cond, 80),
                              "effect": f"참 → {m.group(2)}, 거짓 → {m.group(3)}", "source": fname})
        # 입력 속성
        for m in re.finditer(r"\bmin=\{(\w+)\}[^>]*?\bmax=\{([\w.]+)\}", src):
            rules.append({"kind": "범위 제한", "condition": f"min {m.group(1)} / max {m.group(2)}",
                          "effect": "입력값 범위 강제", "source": fname})
        for m in re.finditer(r"\bmax=\{([\w.]+)\}[^>]*?\bmin=\{(\w+)\}", src):
            rules.append({"kind": "범위 제한", "condition": f"min {m.group(2)} / max {m.group(1)}",
                          "effect": "입력값 범위 강제", "source": fname})
        for m in re.finditer(r"\b(maxLength|minLength|maxlength|minlength)=(?:\{(\d+)\}|\"(\d+)\")", src):
            rules.append({"kind": "범위 제한", "condition": f"{m.group(1)} {m.group(2) or m.group(3)}",
                          "effect": "입력 길이 제한", "source": fname})
        for m in re.finditer(r"(?<![\w-])(:?)disabled=\{", src):
            open_idx = src.index("{", m.start())
            close_idx = _find_matching(src, open_idx, "{", "}")
            if close_idx != -1:
                rules.append({"kind": "동작 차단", "condition": _collapse(src[open_idx + 1:close_idx], 120),
                              "effect": "버튼 비활성화", "source": fname})
        for m in re.finditer(r'(?<![\w-]):disabled="([^"]+)"', src):
            rules.append({"kind": "동작 차단", "condition": _collapse(m.group(1), 120),
                          "effect": "버튼 비활성화", "source": fname})
    uniq = {(r["kind"], r["condition"], r["effect"], r["source"]): r for r in rules}
    return sorted(uniq.values(), key=lambda r: (r["kind"], r["condition"], r["source"]))


# ── 1-D. 화면 전환 ───────────────────────────────────────────

def _norm_target(t: str):
    t = _tpl(t).strip()
    if not t.startswith("/") or t.startswith("//"):
        return None
    t = re.split(r"[?#]", t, maxsplit=1)[0]
    t = re.sub(r"\{[^}]*\}", ":param", t)
    return t or "/"


def extract_transitions(files: dict) -> list:
    """화면 이동 호출/링크 수집: navigate·router.push/replace·redirect·location,
    `<Navigate>`·`<Link>`·`<router-link>`·`<a href="/…">`. 삼항/템플릿 리터럴 인자와
    `{ name: "route" }` 형태도 잡는다 — 실전 검증 발견: 문자열 리터럴 한 개만 받아서
    삼항 인자·템플릿 리터럴 인자·`<Link to=…>`가 모두 빠져 흐름도가 사실상 비었다."""
    trans = []

    def add(target, via, fname):
        if target:
            trans.append({"target": target, "via": via, "source": fname})

    call_pats = [
        (re.compile(r"(?<![\w$.])navigate\s*\("), "navigate()"),
        (re.compile(r"(?<![\w$])(?:router|history|Router|\$router)\.(push|replace)\s*\("), None),
        # 변수명이 다른 경우(`const r = useRouter(); r.push("/x")`): push만 허용하고 첫 인자가
        # "/"로 시작하는 경우만 채택된다. replace는 `"a/b".replace("/", "")` 오탐 때문에 제외.
        (re.compile(r"(?<![\w$.])[\w$]+\.(push)\s*\("), "push()"),
        (re.compile(r"(?<![\w$])redirect\s*\("), "redirect()"),
        (re.compile(r"\.redirect\s*\("), "redirect()"),
        (re.compile(r"\blocation\.(assign|replace)\s*\("), None),
    ]
    lit = r"""(?:\{\s*)?(?:"\s*)?(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        for rx, via in call_pats:
            for m in rx.finditer(src):
                cl = _find_matching_paren(src, m.end() - 1)
                if cl == -1:
                    continue
                args = src[m.end():cl]
                v = via or (f"{m.group(0).split('(')[0].strip().split('.')[0]}.{m.group(1)}()")
                for _, val, _, _ in _scan_args(args):
                    add(_norm_target(val), v, fname)
                for nm in re.finditer(r"\bname\s*:\s*['\"]([^'\"]+)['\"]", args):
                    add(f"name:{nm.group(1)}", v, fname)
        for m in re.finditer(r"<Navigate\b[^>]*?\bto=" + lit, src):
            add(_norm_target(next(g for g in m.groups() if g is not None)), "<Navigate>", fname)
        for m in re.finditer(r"<(?:Link|NavLink|router-link|RouterLink|NuxtLink)\b[^>]*?(?<![\w])(?::|v-bind:)?(?:to|href)=" + lit, src):
            add(_norm_target(next(g for g in m.groups() if g is not None)), "링크(Link)", fname)
        for m in re.finditer(r"<a\b[^>]*?\bhref=[\"'](/[^\"'#?]*)", src):
            add(_norm_target(m.group(1)), "링크(<a href>)", fname)
        for m in re.finditer(r"\b(?:window\.)?location(?:\.href)?\s*=(?!=)\s*" + lit, src):
            add(_norm_target(next(g for g in m.groups() if g is not None)), "window.location", fname)
    uniq = {(t["target"], t["source"], t["via"]): t for t in trans}
    return sorted(uniq.values(), key=lambda t: (t["source"], t["target"], t["via"]))


# ── 1-F. 상태 관리 ───────────────────────────────────────────

# 라우터/빌트인 훅은 '전역 상태'가 아니므로 상태 표에서 제외한다.
_NON_STATE_HOOKS = {
    "useNavigate", "useLocation", "useParams", "useSearchParams", "useRouter",
    "useRoute", "usePathname", "useRouteError", "useHistory", "useMatch",
    "useState", "useRef", "useMemo", "useCallback", "useEffect", "useLayoutEffect",
    "useReducer", "useId", "useTransition", "useDeferredValue", "useTranslation",
    "useForm", "useFormik",
}


def extract_state(files: dict) -> list:
    """전역 상태 접근을 수집한다. 인자 있는 훅(`useSelector((s) => s.cart.items)`)은
    첫 인자를 함께 적어 *어느 상태 조각을 읽는지* 보이게 한다. 라우터·React 빌트인
    훅은 제외. Redux slice / Pinia store는 정의 이름을 함께 기록한다."""
    usages = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue

        def arg_of(open_idx):
            cl = _find_matching_paren(src, open_idx)
            if cl == -1:
                return ""
            arg = src[open_idx + 1:cl]
            qk = re.search(r"queryKey\s*:\s*(\[[^\]]*\])", arg)
            mf = re.search(r"mutationFn\s*:\s*([\w.$]+)", arg)
            if qk:
                return "queryKey " + _collapse(qk.group(1), 50)
            if mf:
                return "mutationFn " + mf.group(1)
            return _collapse(arg, 70)

        for m in re.finditer(r"const\s*\{([^}]+)\}\s*=\s*(?:await\s+)?(use[A-Z]\w*)\s*\(", src):
            if m.group(2) in _NON_STATE_HOOKS:
                continue
            fields = ", ".join(sorted(f.strip() for f in m.group(1).split(",") if f.strip()))
            arg = arg_of(m.end() - 1)
            if arg and m.group(2) in ("useQuery", "useMutation", "useInfiniteQuery", "useSWR"):
                fields += f" ← {arg}"
            usages.append({"hook": m.group(2), "fields": fields, "source": fname})
        for m in re.finditer(r"const\s+(\w+)\s*=\s*(?:await\s+)?(use[A-Z]\w*)\s*\(", src):
            if m.group(2) in _NON_STATE_HOOKS:
                continue
            arg = arg_of(m.end() - 1)
            fields = f"{m.group(1)} ← {arg}" if arg else m.group(1)
            usages.append({"hook": m.group(2), "fields": fields, "source": fname})
        for m in re.finditer(r"\bdefineStore\(\s*['\"]([^'\"]+)['\"]", src):
            usages.append({"hook": "(defineStore 정의)", "fields": m.group(1), "source": fname})
        for m in re.finditer(r"\bcreateSlice\(\s*\{[^}]*?name\s*:\s*['\"]([^'\"]+)['\"]", src, re.S):
            usages.append({"hook": "(createSlice 정의)", "fields": m.group(1), "source": fname})
        for m in re.finditer(r"\b(createContext|createStore|configureStore)\b", src):
            if m.group(1) == "createContext" and not re.search(r"\bcreateContext\s*[(<]", src):
                continue
            usages.append({"hook": f"({m.group(1)} 정의)", "fields": "-", "source": fname})
    # createSlice 정의에 이름이 이미 있으면 이름 없는 중복 행 제거
    named = {(u["source"], u["hook"]) for u in usages if u["fields"] != "-"}
    usages = [u for u in usages if not (u["fields"] == "-" and (u["source"], u["hook"]) in named)]
    uniq = {(u["hook"], u["fields"], u["source"]): u for u in usages}
    return sorted(uniq.values(), key=lambda u: (u["hook"], u["source"], u["fields"]))


# ── 1-G. 외부 연동 & 트래킹 ──────────────────────────────────

def extract_integrations(files: dict) -> dict:
    service, other = [], []
    for fname, text in sorted(files.items()):
        if not fname.endswith("package.json"):
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        all_deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        for d in sorted(all_deps):
            if d in FRAMEWORK_DEPS or d.startswith("@types/"):
                continue
            (service if _SERVICE_HINT_RE.search(d) else other).append(d)
    service, other = sorted(set(service)), sorted(set(other))
    tracking = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        # 벤더 패턴을 먼저 적용해 매칭 구간을 기록하고, generic 패턴은 겹치면
        # 건너뛰어 first-match-wins 로 만든다(이중 행 방지).
        claimed = []
        for pattern, tool in TRACKING_PATTERNS[:-1]:
            for m in re.finditer(pattern, src):
                claimed.append((m.start(), m.end()))
                tracking.append({"event": m.group(1), "tool": tool, "source": fname})
        generic_pat, generic_tool = TRACKING_PATTERNS[-1]
        for m in re.finditer(generic_pat, src):
            if any(a <= m.start() < b for a, b in claimed):
                continue
            tracking.append({"event": m.group(1), "tool": generic_tool, "source": fname})
    tracking = sorted({(t["event"], t["tool"], t["source"]): t for t in tracking}.values(),
                      key=lambda t: (t["tool"], t["event"], t["source"]))
    return {"service_deps": service, "other_deps": other,
            "third_party_deps": service + other, "tracking": tracking}


# ── 1-H. As-Is 스냅샷 ────────────────────────────────────────

def extract_snapshot(root: pathlib.Path, files: dict) -> dict:
    # 축약 해시 %h 는 clone 방식/core.abbrev 에 따라 달라져 결정성을 해치므로 %H 사용.
    commit, when = "git 정보 없음", "-"
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%H|%ci"], cwd=root,
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and "|" in out.stdout:
            commit, when = out.stdout.strip().split("|", 1)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"commit": commit, "commit_time": when, "files": sorted(files)}


# ── 1-J. 하드코딩 시크릿 노출 스캔 (reverse-backend에서 검증된 로직 이식) ──

def extract_secret_findings(root: pathlib.Path) -> list:
    """실제 값은 절대 읽어 반환하지 않는다 — 발견 위치와 패턴 종류만 반환."""
    findings = []
    tracked = set()
    try:
        out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True,
                             text=True, timeout=10)
        if out.returncode == 0:
            tracked = set(out.stdout.splitlines())
    except (OSError, subprocess.TimeoutExpired):
        pass

    for p in _walk_safe_files(root):
        if ".git" in p.parts:
            continue
        rel = str(p.relative_to(root))
        if p.name in SECRET_FILENAMES or p.suffix in SECRET_SUFFIXES:
            findings.append({"path": rel, "pattern": f"파일명/확장자: {p.name or p.suffix}",
                             "tracked": rel in tracked})
            continue
        if p.name == ".env" or p.name.startswith(".env."):
            findings.append({"path": rel, "pattern": f"{p.name} 파일", "tracked": rel in tracked})
            continue
        if p.suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".json", ".yml", ".yaml"):
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for pattern, label in SECRET_KEY_PATTERNS:
                if re.search(pattern, text):
                    findings.append({"path": rel, "pattern": label, "tracked": rel in tracked})
                    break
    uniq = {(f["path"], f["pattern"]): f for f in findings}
    return sorted(uniq.values(), key=lambda f: f["path"])


# ── 출력 ─────────────────────────────────────────────────────

def _escape_cell(v: str) -> str:
    """테이블 셀 안전화.

    - 백틱(`...`)으로 감싼 값은 마크다운 코드 스팬이 되어 렌더러가 파이프를
      리터럴로 보존하고 raw HTML도 자동 이스케이프하므로 그대로 둔다.
    - 백틱 밖 순수 텍스트는 `<`,`>`,`&`를 엔티티로 이스케이프(저장형 XSS 차단)하고
      파이프(|)는 `\\|`로 이스케이프한다. 개행은 공백으로 접는다(표 깨짐 방지)."""
    s = re.sub(r"\s*\n\s*", " ", str(v))
    if s.startswith("`") and s.endswith("`") and len(s) >= 2 and s.count("`") == 2:
        return s
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return s.replace("|", "\\|")


def md_table(headers: list, rows: list) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_escape_cell(v) for v in r) + " |")
    return "\n".join(out)


def _code(s: str) -> str:
    return "`" + str(s).replace("`", "'") + "`"


def guard_label(g: str) -> str:
    if g == "public":
        return "공개"
    if g == "login":
        return "🔒 로그인"
    if g == "custom":
        return "⚠️ 가드 코드 있음 — 수동 확인"
    return f"🔒 {g.split(':', 1)[1]}" if g.startswith("role:") else g


def build_facts_md(root, routes, comps, apis, consts, rules, trans, msgs, state,
                   integ, snap, secrets, base_urls=None) -> str:
    s = ["<!-- scripts/extract.py 출력 — 결정적 사실 계층. LLM은 이 표를 근거로만 해석한다. -->",
         ""]
    if secrets:
        s += ["## ⚠️ 1-J. 하드코딩 시크릿 노출 스캔 — 발견됨 (값은 미출력)", "",
              md_table(["파일 경로", "발견 패턴", "git 추적됨"],
                       [[f["path"], f["pattern"], "예 — 즉시 로테이션 권고" if f["tracked"]
                         else "아니오"] for f in secrets]),
              "", "> 실제 값은 이 문서에 포함하지 않았다. git 추적 대상이면 이미 커밋 "
              "이력에 남아있으므로 값 로테이션 + 히스토리 제거를 권고한다.", ""]
    else:
        s += ["## 1-J. 하드코딩 시크릿 노출 스캔", "", "발견된 항목 없음 (스캔 범위 내).", ""]
    api_routes = [r for r in routes if r["component"].startswith("(API")]
    screen_routes = [r for r in routes if not r["component"].startswith("(API")]
    s += ["## 1-H. As-Is 스냅샷 (비교 기준선)", "",
          md_table(["항목", "값"], [["기준 커밋", f"`{snap['commit']}`"],
                                    ["커밋 시점", snap["commit_time"]],
                                    ["분석 파일 수", len(snap["files"])],
                                    ["분석 파일", " · ".join(f"`{f}`" for f in snap["files"])]]),
          "", "## 1-A. 라우트 맵", "",
          md_table(["Path", "컴포넌트", "보호", "근거 파일"],
                   [[r["path"], r["component"], guard_label(r["guard"]), f'`{r["source"]}`']
                    for r in screen_routes]) if screen_routes else "(라우트 정의 미발견)",
          ]
    if api_routes:
        s += ["", "**서버 라우트 핸들러 (Next.js API)**", "",
              md_table(["Path", "핸들러", "근거 파일"],
                       [[r["path"], r["component"], f'`{r["source"]}`'] for r in api_routes])]
    s += ["", "> 가드(🔒) 판정은 `RequireAuth`/`*Guard`/`Private*`/`Protected*` 래퍼, `withAuth(...)` HOC, "
          "Vue `meta`(requiresAuth·role), 레이아웃 라우트 상속을 본다. `⚠️ 가드 코드 있음`은 "
          "`beforeEnter`/Next `middleware` 등 조건을 정규식으로 확정할 수 없는 경우 — 코드를 직접 확인할 것.",
          "", "## 1-B. 컴포넌트 분석 범위", "",
          md_table(["컴포넌트", "소스 파일", "분석 가능"],
                   [[c["name"], f'`{c["source"]}`' if c["source"] else "—",
                     "✅ 소스 포함" if c["analyzed"] else "❌ import만 — [정보 없음]"]
                    for c in comps]) if comps else "(컴포넌트 미발견)",
          "", "## 1-C. API 호출", "",
          md_table(["엔드포인트", "메서드", "근거"],
                   [[_code(a["endpoint"]), a["method"], _code(a["source"])] for a in apis])
          if apis else "(API 호출 미발견)"]
    if base_urls:
        s += ["", "**기본 URL 설정 (baseURL)**", "",
              md_table(["값(원문)", "근거 파일"], [[_code(v), _code(f)] for v, f in base_urls])]
    s += ["", "## 1-C. 비즈니스 상수", "",
          md_table(["상수", "값", "근거 파일"],
                   [[_code(c["name"]), _code(c["value"]), _code(c["source"])] for c in consts])
          if consts else "(상수 미발견)",
          "", "## 1-C. 검증/차단/분기 규칙", "",
          md_table(["유형", "조건", "효과", "근거 파일"],
                   [[r["kind"], _code(r["condition"]), r["effect"], _code(r["source"])]
                    for r in rules]) if rules else "(규칙 미발견)",
          "", "## 1-D. 화면 전환 호출", "",
          md_table(["출발(파일)", "도착 경로", "방식"],
                   [[_code(t["source"]), _code(t["target"]), t["via"]] for t in trans])
          if trans else "(전환 호출 미발견)",
          "", "## 1-E. 사용자 노출 문구 (에러/메시지 카탈로그 원자료)", "",
          md_table(["ID", "문구", "유형", "노출 조건", "근거 파일"],
                   [[f"MSG-{i+1:02d}", m["text"], m["kind"],
                     _code(m["cond"]) if m["cond"] != "-" else "-", _code(m["source"])]
                    for i, m in enumerate(msgs)]) if msgs else "(문구 미발견)",
          "", "## 1-F. 상태 관리 사용처", "",
          md_table(["상태 단위", "사용 필드/액션 (← 선택자)", "사용 파일"],
                   [[_code(u["hook"]), u["fields"], _code(u["source"])] for u in state])
          if state else "(전역 상태 사용 미발견)",
          "", "## 1-G. 외부 연동 & 트래킹", "",
          "서비스 SDK 후보: " + (", ".join(_code(d) for d in integ["service_deps"])
                                if integ["service_deps"] else "**해당 없음**"),
          "",
          "기타 라이브러리(서비스 여부 수동 판단): " + (", ".join(_code(d) for d in integ["other_deps"])
                                                if integ["other_deps"] else "없음"),
          "",
          md_table(["이벤트", "도구", "근거 파일"],
                   [[t["event"], t["tool"], _code(t["source"])] for t in integ["tracking"]])
          if integ["tracking"]
          else "트래킹 호출: **[정보 없음 — 트래킹 미구현 또는 서버 측]**",
          "",
          f"<!-- 추출 통계: 라우트 {len(screen_routes)} · 컴포넌트 {len(comps)} · API {len(apis)} · "
          f"상수 {len(consts)} · 규칙 {len(rules)} · 전환 {len(trans)} · 문구 {len(msgs)} · "
          f"상태 {len(state)} · 트래킹 {len(integ['tracking'])} -->"]
    return "\n".join(s) + "\n"


def _match_route(target: str, route_paths: list):
    """전환 대상 경로를 라우트 경로에 매칭한다(동적 세그먼트 `:id`는 임의 값과 일치)."""
    if target in route_paths:
        return target
    ts = target.strip("/").split("/")
    for rp in route_paths:
        rs = rp.strip("/").split("/")
        if rp == "/" or rp == "*":
            continue
        if len(rs) != len(ts):
            continue
        if all(a == b or a.startswith(":") for a, b in zip(rs, ts)):
            return rp
    return None


def build_flow_skeleton(routes, trans, comps) -> dict:
    """flowgen.py 입력 스켈레톤. LLM이 라벨/점선(추정 표시)을 보강해 사용한다.

    화면 노드는 라우트(와일드카드·API 핸들러 제외), 간선은 '라우트에 연결된 소스
    파일에서 발생한 화면 이동'이다. 컴포넌트→라우트 연결은 라우트의 컴포넌트명과
    정의 파일로 잇는다."""
    screens = [r for r in routes if r["path"] not in ("*", "/*") and not r["component"].startswith(("(API", "(리다이렉트"))]
    nodes, path_id, seen_paths = [], {}, set()
    for r in screens:
        if r["path"] in seen_paths:
            continue
        seen_paths.add(r["path"])
        guard = ("admin" if r["guard"].startswith("role:")
                 else "login" if r["guard"] in ("login",) else "public")
        nid = re.sub(r"[^a-zA-Z0-9]+", "_", r["path"]).strip("_") or "root"
        label = f'{r["component"]} {r["path"]}'
        if r["guard"] == "custom":
            label += " ⚠️가드 수동확인"
        nodes.append({"id": nid, "label": label, "guard": guard})
        path_id[r["path"]] = nid
    name_path = {r["name"]: r["path"] for r in screens if r.get("name")}
    comp_file = {c["name"]: c["source"] for c in comps if c["source"]}
    file_paths = {}
    for r in screens:
        f = r["source"] if r.get("file_defined") else comp_file.get(r["component"])
        if f:
            file_paths.setdefault(f, []).append(r["path"])
    route_paths = list(path_id)
    edges, seen = [], set()
    for t in trans:
        srcs = file_paths.get(t["source"], [])
        target = t["target"]
        if target.startswith("name:"):
            dst = name_path.get(target[5:])
        else:
            dst = _match_route(target, route_paths)
        if not dst:
            continue
        for sp in srcs:
            if sp == dst or (sp, dst) in seen:
                continue
            seen.add((sp, dst))
            edges.append({"from": path_id[sp], "to": path_id[dst], "label": t["via"]})
    entry = path_id.get("/", nodes[0]["id"] if nodes else "root")
    return {"nodes": nodes, "edges": edges, "entry": [entry]}


def main() -> int:
    ap = argparse.ArgumentParser(description="결정적 코드 사실 추출기 (1-A~1-H)")
    ap.add_argument("target", help="분석 대상 디렉토리 또는 파일")
    ap.add_argument("--output", help="사실 표 Markdown 출력 경로 (생략 시 stdout)")
    ap.add_argument("--emit-flow", help="flowgen용 흐름 스켈레톤 JSON 출력 경로")
    args = ap.parse_args()

    root = pathlib.Path(args.target)
    i18n = {}
    if root.is_file():
        text = root.read_text(encoding="utf-8")
        files = {root.name: _strip_comments(text, markup=root.suffix in (".vue", ".html"))
                 if root.name != "package.json" else text}
        root = root.parent
    else:
        files = read_sources(root)
        i18n = load_i18n(root)
    if not files:
        print("❌ 분석 가능한 소스 파일이 없습니다.", file=sys.stderr)
        return 1

    routes = extract_routes(files)
    comps = extract_components(files, routes)
    apis = extract_api_calls(files)
    consts = extract_constants(files)
    rules = extract_rules(files, i18n)
    trans = extract_transitions(files)
    msgs = extract_messages(files, i18n)
    state = extract_state(files)
    integ = extract_integrations(files)
    snap = extract_snapshot(root, files)
    secrets = extract_secret_findings(root)
    base_urls = extract_base_urls(files)

    md = build_facts_md(root, routes, comps, apis, consts, rules, trans, msgs,
                        state, integ, snap, secrets, base_urls)
    if args.output:
        # 스킬 Step 1은 `reverse-*-output/_facts.md`처럼 아직 없는 폴더를 지정한다.
        # allowed-tools에 mkdir가 없으므로 출력 폴더는 스크립트가 직접 만든다.
        pathlib.Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.output).write_text(md, encoding="utf-8")
        print(f"✅ 사실 표 생성 완료: {args.output}", file=sys.stderr)
    else:
        print(md)

    if args.emit_flow:
        flow = build_flow_skeleton(routes, trans, comps)
        pathlib.Path(args.emit_flow).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.emit_flow).write_text(
            json.dumps(flow, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✅ 흐름 스켈레톤 생성 완료: {args.emit_flow}", file=sys.stderr)

    if secrets:
        print(f"⚠️  시크릿 노출 의심 {len(secrets)}건 발견 — facts.md 1-J 참조",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
