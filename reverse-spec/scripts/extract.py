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
  facts.md   : 1-A~1-H, 1-J, 1-K 사실 후보 표 (Markdown) — 코드와 대조한 뒤 문서에 싣는다
  flow.json  : (선택) flowgen.py 입력용 흐름도 스켈레톤 — LLM이 라벨/점선 보강 후 사용
"""
import argparse
import json
import pathlib
import posixpath
import re
import subprocess
import sys

SRC_EXT = (".tsx", ".ts", ".jsx", ".js", ".mjs", ".vue", ".html")
SKIP_DIRS = {"tests", "__tests__", "__mocks__", "e2e", "cypress", "node_modules", ".git", "dist", "build", ".next", ".nuxt", ".output",
             "coverage", "__tests__", "__mocks__", "storybook-static"}
SKIP_NAME_RE = re.compile(r"\.(?:test|spec|stories|story)\.\w+$|\.d\.ts$|"
                          r"^(?:reportWebVitals|setupTests)\.[jt]sx?$")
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
            files[p.relative_to(root).as_posix()] = text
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


# ── import 해석 ──────────────────────────────────────────────

_IMPORT_RE = re.compile(
    r"""(?<![\w$.])(?:import|export)\s+(?:type\s+)?([\w$*{}\s,]+?)\s+from\s*['"]([^'"\n]+)['"]|"""
    r"""(?<![\w$.])import\s*['"]([^'"\n]+)['"]|"""
    r"""(?<![\w$.])(?:import|require)\(\s*['"]([^'"\n]+)['"]|"""
    r"""\bnew\s+URL\(\s*['"](\.[^'"\n]+)['"]\s*,\s*import\.meta""")
_ASSET_RE = re.compile(r"\.(?:css|scss|sass|less|svg|png|jpe?g|gif|webp|ico|json|mp4|webm|woff2?|ttf|md)(?:\?.*)?$", re.I)
_CODE_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".vue")


def _iter_imports(src: str):
    """(import 절, specifier)를 나열한다. 절이 없으면 ''."""
    for m in _IMPORT_RE.finditer(src):
        yield (m.group(1) or ""), next(g for g in m.groups()[1:] if g is not None)


def _resolve_import(from_file: str, spec: str, files: dict):
    """specifier를 분석 대상 파일 경로로 해석한다. 외부 패키지·에셋이면 None."""
    if _ASSET_RE.search(spec):
        return None
    here = posixpath.dirname(from_file)
    src_at = ("/" + from_file).rfind("/src/")
    prefix = from_file[:src_at] if src_at > 0 else ""
    if spec.startswith("."):
        bases = [posixpath.normpath(posixpath.join(here, spec))]
    else:
        rest = spec[2:] if spec.startswith(("@/", "~/")) else spec
        bases = [posixpath.join(prefix, "src", rest), posixpath.join(prefix, rest)]
    for base in bases:
        for cand in [base] + [base + e for e in _CODE_EXT] + [f"{base}/index{e}" for e in _CODE_EXT]:
            cand = cand.lstrip("/")
            if cand in files and cand.endswith(_CODE_EXT):
                return cand
    return None


def _bindings(fname: str, src: str, files: dict) -> dict:
    """{지역 이름: (대상 파일, "default" | 원래 이름)}."""
    out = {}
    for clause, spec in _iter_imports(src):
        target = _resolve_import(fname, spec, files)
        if not target or not clause:
            continue
        named = re.search(r"\{([^}]*)\}", clause)
        if named:
            for part in named.group(1).split(","):
                bits = part.split()
                if bits:
                    out[bits[-1]] = (target, bits[0])
        dm = re.match(r"\s*([A-Za-z_$][\w$]*)", clause)
        if dm and not clause.lstrip().startswith("{"):
            out[dm.group(1)] = (target, "default")
    return out


def _package_deps(files: dict) -> set:
    deps = set()
    for fname, text in files.items():
        if fname.endswith("package.json"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            deps |= set(data.get("dependencies", {})) | set(data.get("devDependencies", {}))
            deps |= set(data.get("peerDependencies", {}))
    return deps


def unreachable_files(files: dict) -> list:
    """진입점(src/index·main, index.html의 script)에서 import로 도달하지 않는 소스.

    판정이 불확실하면 빈 목록을 낸다: 파일 기반 라우팅 프레임워크, 진입점 미발견,
    동적 glob import, 해석 못 한 별칭 import가 있는 경우. 결과는 표에서 지우지 않고
    '(미사용 추정)' 표시에만 쓴다."""
    deps = _package_deps(files)
    if deps & {"next", "nuxt", "gatsby", "@sveltejs/kit", "expo-router", "@remix-run/react"}:
        return []
    entries = [f for f in files
               if re.search(r"(?:^|/)src/(?:index|main)\.(?:[jt]sx?|mjs)$|^(?:index|main)\.(?:[jt]sx?|mjs)$", f)]
    for f, src in files.items():
        if f.endswith(".html"):
            for m in re.finditer(r"""<script\b[^>]*\bsrc=["']([^"']+)["']""", src):
                t = _resolve_import(f, "./" + m.group(1).lstrip("./"), files)
                if t:
                    entries.append(t)
    if not entries:
        return []
    if any(re.search(r"import\.meta\.glob|require\.context|\bimport\(\s*`[^`]*\$\{", src)
           for src in files.values()):
        return []
    seen, todo = set(), list(entries)
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        for _, spec in _iter_imports(files[f]):
            if _ASSET_RE.search(spec):
                continue
            target = _resolve_import(f, spec, files)
            if target:
                todo.append(target)
            elif not spec.startswith("."):
                pkg = "/".join(spec.split("/")[:2 if spec.startswith("@") else 1])
                if spec.startswith(("@/", "~/")) or (deps and pkg not in deps and not spec.startswith("node:")):
                    return []
    if len(seen) < 2 and not any(f.endswith(".html") for f in files):
        return []
    roots = {e[:("/" + e).rfind("/src/")] for e in entries if ("/" + e).rfind("/src/") >= 0}
    out = []
    for f in sorted(files):
        if f in seen or not f.endswith(_CODE_EXT):
            continue
        if roots and not any(f.startswith((r + "/" if r else "") + "src/") for r in roots):
            continue
        if re.search(r"(?:^|/)(?:setupProxy|setupTests|service-?[wW]orker|sw)\.\w+$|\.(?:config|setup)\.\w+$|(?:^|/)(?:mocks|__mocks__)/", f):
            continue
        out.append(f)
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


def _is_component_name(name: str) -> bool:
    """PascalCase만 컴포넌트로 본다 — SCREAMING_CASE 상수(`MAX_QTY`)는 제외.
    정확성 검증 발견: `export const BASE_SHIPPING = ...`이 컴포넌트 표에 섞였다."""
    return bool(_COMP_NAME_RE.match(name)) and bool(re.search(r"[a-z]", name))


def extract_components(files: dict, routes: list = None) -> list:
    """컴포넌트(PascalCase)의 정의/참조를 수집한다. named export/import, async
    default export, HOC 래핑(`export default memo(Foo)`), 동적 import, `.vue` 파일,
    `@/` 별칭 import도 인식한다."""
    defined, referenced, imported_from = {}, set(), {}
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
        for clause, spec in _iter_imports(src):
            local = spec.startswith((".", "@/", "~/", "src/"))
            target = _resolve_import(fname, spec, files)
            if not clause or not (local or target) or _ASSET_RE.search(spec):
                continue  # 에셋(svg 아이콘 등)은 컴포넌트 분석 대상이 아니다
            names = []
            dm = re.match(r"\s*([A-Za-z_$][\w$]*)", clause)
            if dm and not clause.lstrip().startswith("{"):
                names.append(dm.group(1))
            named = re.search(r"\{([^}]*)\}", clause)
            if named:
                names += [part.split()[-1] for part in named.group(1).split(",") if part.split()]
            for name in names:
                if _COMP_NAME_RE.match(name):
                    referenced.add(name)
                    if target:
                        imported_from.setdefault(name, target)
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
    for n, target in imported_from.items():
        defined.setdefault(n, target)  # 소스가 분석 대상에 있으면 "정보 없음"이 아니다
    names = {n for n in (referenced | set(defined)) if _is_component_name(n)}
    return [{"name": n, "source": defined.get(n, ""), "analyzed": n in defined}
            for n in sorted(names)]


# ── 1-C. API / 상수 / 검증·차단 규칙 ─────────────────────────

_GENERIC = r"(?:<[^()]*?>)?"  # axios.get<Order[]>(...) 같은 TS 제네릭


def _norm_endpoint(s: str) -> str:
    return _tpl(s).strip()


def _split_top(expr: str, seps: str) -> list:
    """문자열·괄호를 건너뛰며 최상위의 구분 문자로 나눈다."""
    out, depth, i, last = [], 0, 0, 0
    while i < len(expr):
        c = expr[i]
        if c in "'\"`":
            _, i = _str_lit_at(expr, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and c in seps:
            out.append(expr[last:i])
            last = i + 1
        i += 1
    out.append(expr[last:])
    return out


def _read_expr(src: str, i: int) -> str:
    """src[i]부터 최상위 `,` `;` 개행 또는 닫는 괄호 전까지의 식."""
    depth, j, n = 0, i, len(src)
    while j < n:
        c = src[j]
        if c in "'\"`":
            _, j = _str_lit_at(src, j)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (c in ",;" or (c == "\n" and src[i:j].strip()
                                           and not src[i:j].rstrip().endswith(("+", "||", "??")))):
            break
        j += 1
    return src[i:j].strip()


def _eval_str(expr: str, env: dict, depth: int = 0) -> str:
    """문자열 식을 평가한다. 알 수 없는 부분은 `{식}` 자리표시자로 남긴다."""
    expr = expr.strip()
    if not expr or depth > 6:
        return ""
    for op in ("||", "??"):
        if op in expr:  # `process.env.X || "http://…"` → 코드에 적힌 기본값
            last = expr.rsplit(op, 1)[1].strip()
            if last[:1] in "'\"`":
                return _eval_str(last, env, depth + 1)
    parts = _split_top(expr, "+")
    if len(parts) > 1:
        return "".join(_eval_str(part, env, depth + 1) for part in parts)
    if expr[0] in "'\"`":
        val, end = _str_lit_at(expr, 0)
        if val is None:
            return ""
        if expr[0] != "`":
            return val
        return re.sub(r"\$\{([^}]*)\}",
                      lambda m: env[m.group(1).strip()] if m.group(1).strip() in env
                      else "{" + m.group(1).strip() + "}", val)
    return env[expr] if expr in env else "{" + expr + "}"


def _string_env(fname: str, files: dict, _seen=None) -> dict:
    """파일에서 보이는 문자열 상수(직접 선언 + import한 것)."""
    _seen = _seen or set()
    if fname in _seen:
        return {}
    _seen.add(fname)
    src, env = files[fname], {}
    for name, (target, orig) in _bindings(fname, src, files).items():
        other = _string_env(target, files, _seen) if len(_seen) < 4 else {}
        if orig in other:
            env[name] = other[orig]
    for m in re.finditer(r"(?<![\w$.])const\s+([A-Za-z_$][\w$]*)\s*(?::\s*string\s*)?=\s*(?=['\"`])", src):
        val = _eval_str(_read_expr(src, m.end()), env)
        if val:
            env[m.group(1)] = val
    return env


def _function_spans(src: str) -> list:
    """(이름, [(매개변수, 기본값)], 본문 시작, 본문 끝)."""
    out = []
    pats = (r"(?<![\w$.])(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(",
            r"(?<![\w$.])function\s+([A-Za-z_$][\w$]*)\s*\(")
    for pat in pats:
        for m in re.finditer(pat, src):
            op = m.end() - 1
            cl = _find_matching_paren(src, op)
            if cl == -1:
                continue
            am = re.match(r"\s*(?::\s*[\w<>\[\]]+\s*)?(?:=>)?\s*", src[cl + 1:])
            j = cl + 1 + (am.end() if am else 0)
            if j >= len(src):
                continue
            if src[j] == "{":
                end = _find_matching(src, j, "{", "}")
                if end == -1:
                    continue
            elif "=>" in src[cl + 1:j]:
                end = j + len(_read_expr(src, j)) + 1
            else:
                continue
            params = []
            for part in _split_top(src[op + 1:cl], ","):
                name, _, default = part.partition("=")
                name = name.split(":")[0].strip()
                if name:
                    params.append((name, default.strip()))
            out.append((m.group(1), params, j, end))
    return out


def _base_url_expr(call_args: str) -> str:
    m = re.search(r"\bbaseURL\s*:\s*", call_args)
    if m:
        return _read_expr(call_args, m.end())
    return "baseURL" if re.search(r"[{,]\s*baseURL\s*[,}]", call_args) else ""


def _axios_setup(files: dict) -> dict:
    """파일별 axios 인스턴스·팩토리·export 정보를 모은다."""
    info, global_base = {}, ""
    for fname, src in files.items():
        if fname.endswith(("package.json", ".html")):
            continue
        env = _string_env(fname, files)
        f = info[fname] = {"env": env, "inst": [], "factory": {}, "export": {}}
        m = re.search(r"\baxios\.defaults\.baseURL\s*=(?!=)\s*", src)
        if m:
            global_base = _eval_str(_read_expr(src, m.end()), env)
        spans = _function_spans(src)
        for m in re.finditer(r"\baxios\.create\s*\(", src):
            cl = _find_matching_paren(src, m.end() - 1)
            if cl == -1:
                continue
            expr = _base_url_expr(src[m.end():cl])
            owner = next((sp for sp in sorted(spans, key=lambda sp: sp[3] - sp[2])
                          if sp[2] <= m.start() <= sp[3]), None)
            head = src[max(0, m.start() - 80):m.start()]
            am = re.search(r"((?:this\.)?[A-Za-z_$][\w$]*)\s*=\s*$", head)
            returns = owner and (re.search(r"\breturn\b", src[owner[2]:owner[3]]) or src[owner[2]] != "{")
            if returns:
                f["factory"][owner[0]] = (owner[1], expr)
            elif am:
                f["inst"].append((am.group(1), m.start(), _eval_str(expr, env) if expr else ""))
            elif re.search(r"export\s+default\s*$", head):
                f["export"]["default"] = ("inst", _eval_str(expr, env) if expr else "")
        for m in re.finditer(r"export\s+default\s+function\s+([A-Za-z_$][\w$]*)", src):
            if m.group(1) in f["factory"]:
                f["export"]["default"] = ("factory", f["factory"][m.group(1)])
        for m in re.finditer(r"export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$", src, re.M):
            name = m.group(1)
            if name in f["factory"]:
                f["export"]["default"] = ("factory", f["factory"][name])
            else:
                for n, _, base in f["inst"]:
                    if n == name:
                        f["export"]["default"] = ("inst", base)
        for m in re.finditer(r"export\s+(?:const|let|function)\s+([A-Za-z_$][\w$]*)", src):
            name = m.group(1)
            if name in f["factory"]:
                f["export"][name] = ("factory", f["factory"][name])
            for n, _, base in f["inst"]:
                if n == name:
                    f["export"][name] = ("inst", base)
    # 팩토리 호출과 import한 인스턴스 연결
    for fname, f in info.items():
        src = files[fname]
        factories = {n: (v, f["env"]) for n, v in f["factory"].items()}
        for local, (target, orig) in _bindings(fname, src, files).items():
            exp = info.get(target, {}).get("export", {}).get(orig)
            if not exp:
                continue
            if exp[0] == "factory":
                factories[local] = (exp[1], info[target]["env"])
            else:
                f["inst"].append((local, -1, exp[1]))
        for name, ((params, expr), tenv) in factories.items():
            for m in re.finditer(r"((?:this\.)?[A-Za-z_$][\w$]*)\s*=\s*" + re.escape(name) + r"\s*\(", src):
                cl = _find_matching_paren(src, m.end() - 1)
                if cl == -1:
                    continue
                args = [a.strip() for a in _split_top(src[m.end():cl], ",") if a.strip()]
                env = dict(tenv)
                for i, (pname, default) in enumerate(params):
                    raw = args[i] if i < len(args) else default
                    env[pname] = _eval_str(raw, f["env"]) if raw else ""
                f["inst"].append((m.group(1), m.start(), _eval_str(expr, env) if expr else ""))
    return {"files": info, "global": global_base}


def _join_url(base: str, path: str) -> tuple:
    """(서버, 경로). 서버를 알 수 없으면 ''."""
    if base and not re.match(r"^https?://", path):
        path = base.rstrip("/") + ("/" + path.lstrip("/") if path else "")
    m = re.match(r"^(https?://[^/?#]+|\{[^}]*\}(?=/|$))(.*)$", path)
    if m:
        return m.group(1), m.group(2) or "/"
    return "", path


def extract_api_calls(files: dict) -> list:
    """HTTP 호출을 (메서드, 경로, 서버)로 수집한다. axios 인스턴스·팩토리의 baseURL을
    합쳐 실제 요청 경로를 만든다 — 실코드 검증에서 baseURL을 빠뜨린 경로가 API 표
    대부분을 틀리게 만들었고, 서로 다른 API(`/comments/create`, `/community/create`)가
    하나로 합쳐졌다."""
    setup = _axios_setup(files)
    calls = []

    def add(method, path, base, fname):
        server, endpoint = _join_url(base, _norm_endpoint(path))
        if endpoint:
            calls.append({"endpoint": endpoint, "method": method.upper(),
                          "server": server, "source": fname})

    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        info = setup["files"].get(fname, {"env": {}, "inst": []})
        env = info["env"]

        def base_of(recv, pos, info=info):
            found = [(p, b) for n, p, b in info["inst"] if n == recv]
            if found:
                before = [x for x in found if x[0] <= pos]
                return True, max(before or found)[1] or setup["global"]
            if recv == "axios":
                return True, setup["global"]
            return False, ""

        def resolve(raw, pos, known):
            """호출 첫 인자 → 경로. 알 수 없는 수신자는 경로 모양의 리터럴만 인정한다
            (`map.get("key")` 오탐 방지)."""
            raw = raw.strip()
            if not raw:
                return ""
            if re.match(r"^[A-Za-z_$][\w$]*$", raw):
                decls = list(re.finditer(r"(?<![\w$.])(?:const|let|var)\s+" + re.escape(raw) + r"\s*=\s*",
                                         src[max(0, pos - 1500):pos]))
                if decls and known:
                    local = _read_expr(src, max(0, pos - 1500) + decls[-1].end())
                    val = _eval_str(local, env) if local[:1] in "'\"`" or "+" in local else ""
                else:
                    val = env.get(raw, "")
                return val if val.startswith(("/", "http", "{")) or (known and "/" in val) else ""
            val = _eval_str(raw, env)
            if raw[:1] not in "'\"`" and "+" not in raw:
                return ""
            if known:
                return val
            return val if val.startswith(("/", "http", "{")) and "/" in val else ""

        for m in re.finditer(
                r"(?<![\w$])((?:this\.)?[A-Za-z_$][\w$]*(?:\.[\w$]+)*)\.\$?(" + _METHODS + r")"
                + _GENERIC + r"\(", src):
            known, base = base_of(m.group(1), m.start())
            path = resolve(_read_expr(src, m.end()), m.start(), known)
            if path:
                add(m.group(2), path, base, fname)
        for m in re.finditer(r"(?<![\w$])((?:this\.)?[A-Za-z_$][\w$]*)(?:\.request)?\(\s*\{", src):
            known, base = base_of(m.group(1), m.start())
            if not known:
                continue
            end = _find_matching(src, m.end() - 1, "{", "}")
            obj = src[m.end():end]
            um = re.search(r"\burl\s*:\s*", obj)
            if um:
                mm = re.search(r"\bmethod\s*:\s*['\"](\w+)['\"]", obj)
                add(mm.group(1) if mm else "GET", resolve(_read_expr(obj, um.end()), m.start(), True), base, fname)
        # fetch / Nuxt·SWR·ky 계열
        for m in re.finditer(r"(?<![\w$.])(?:window\.)?(?:fetch|\$fetch|useFetch|useLazyFetch|useSWR|ky)"
                             + _GENERIC + r"\(", src):
            path = resolve(_read_expr(src, m.end()), m.start(), False)
            if not path:
                continue
            cl = _find_matching_paren(src, m.end() - 1)
            mm = re.search(r'method:\s*[\'"](\w+)[\'"]', src[m.start():cl + 1] if cl != -1 else "")
            add(mm.group(1) if mm else "GET", path, "", fname)
        for m in re.finditer(r"//\s*(GET|POST|PUT|PATCH|DELETE)\s+(/\S+)", src):
            calls.append({"endpoint": m.group(2), "method": m.group(1), "server": "",
                          "source": fname + " (주석)"})
    real = {(c["endpoint"], c["method"]) for c in calls if "(주석)" not in c["source"]}
    merged = {}
    for c in calls:
        if "(주석)" in c["source"] and (c["endpoint"], c["method"]) in real:
            continue
        key = (c["endpoint"], c["method"], c["server"])
        merged.setdefault(key, set()).add(c["source"])
    return [{"endpoint": e, "method": m, "server": sv, "source": ", ".join(sorted(src_))}
            for (e, m, sv), src_ in sorted(merged.items())]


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
    literals = _secret_literals(files)
    files = {f: (src if f.endswith("package.json") else redact(src, literals)) for f, src in files.items()}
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
        # 컴포넌트 안에 선언된 정책 목록·수치 — 실코드에서 신고 사유·카테고리·
        # 페이지 크기가 통째로 빠졌다.
        for m in re.finditer(r"(?<![\w$.])(?:const|let)\s+([a-z]\w*)\s*(?::[^=\n]+)?=\s*\[", src):
            close = _find_matching(src, m.end() - 1, "[", "]")
            if close != -1 and _is_string_list(src[m.end():close]):
                consts.append({"name": m.group(1), "value": _collapse(src[m.end() - 1:close + 1], 300),
                               "source": fname})
        for m in re.finditer(r"\{\s*(\[[^\[\]]*\])\s*\.map\(", src):
            if _is_string_list(m.group(1)[1:-1]):
                consts.append({"name": "(인라인 목록)", "value": _collapse(m.group(1), 300), "source": fname})
        for m in re.finditer(r"(?<![\w$.])const\s+((?:max|min)[A-Z]\w*|[a-z]\w*(?:Size|Limit|Max|Min|Count|Fee|"
                             r"Price|Rate|Timeout|Duration|Days|Length|Threshold))\s*=\s*(-?\d[\d_.]*)\s*[;\n]", src):
            consts.append({"name": m.group(1), "value": m.group(2), "source": fname})
        for m in re.finditer(r"(?<![\w$.])(?:const|let)\s+((?:sample|mock|dummy|fake|SAMPLE|MOCK|DUMMY|FAKE)\w*)"
                             r"\s*(?::[^=\n]+)?=\s*\[\s*\{", src):
            consts.append({"name": m.group(1), "value": "⚠️ 샘플/목업 데이터 — 실제 연동 여부 확인 필요",
                           "source": fname})
    uniq = {(c["name"], c["source"], c["value"]): c for c in consts}
    return sorted(uniq.values(), key=lambda c: (c["name"], c["source"], c["value"]))


def _is_string_list(body: str) -> bool:
    """배열 내부가 문자열 리터럴 2개 이상으로만 이루어졌는가."""
    vals = _scan_args(body)
    rest = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"|`[^`]*`", "", body)
    return len(vals) >= 2 and re.fullmatch(r"[\s,]*", rest) is not None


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
    if kind in ("UI 텍스트", "UI 텍스트(조건부)", "표시 문자열", "placeholder", "aria-label") or kind.startswith("속성:"):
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


_ERRORISH_RE = re.compile(
    r"입력|선택해|필수|필요|해야|해\s?주세요|주세요|없습니다|않습니다|실패|오류|에러|올바|잘못|불가|초과|미만|이상|이하|만\s.*수\s?있|"
    r"(?i:invalid|required|\bmust\b|cannot|can't|failed|error|please|too (?:long|short))")
_SUCCESS_RE = re.compile(r"되었습니다|됐습니다|완료|성공|접수|(?i:success|completed|saved)")
_CSS_VALUE_RE = re.compile(r"\d(?:px|rem|em|vh|vw|%)(?:\s|;|$)|#[0-9a-fA-F]{3,8}\b|^(?:rgb|hsl)a?\(")


def _is_style_value(text: str) -> bool:
    """CSS 값·클래스 조합·인증 헤더 접두는 사용자 문구가 아니다."""
    if text.startswith(("Bearer ", "Basic ")):
        return True
    if _HANGUL_RE.search(text):
        return False
    if _CSS_VALUE_RE.search(text):
        return True
    tokens = text.split()
    return (bool(tokens) and all(re.fullmatch(r"[a-z0-9_:/\[\]-]+", t) for t in tokens)
            and any("-" in t for t in tokens))


def _jsx_cond(src: str, tag_start: int) -> str:
    """`{cond && (<Tag …` 형태에서 태그의 노출 조건."""
    pre = src[max(0, tag_start - 200):tag_start]
    m = re.search(r"\{\s*([^{}<>]+?)\s*(?:&&|\?)\s*\(?\s*$", pre)
    return _collapse(m.group(1), 100) if m else ""


def _message_items(src: str, i18n: dict = None) -> list:
    """사용자 노출 문구를 (위치, 문구, 유형) 목록으로 수집한다(조건 연결 전)."""
    items = []

    def add(pos, text, kind):
        text = _tpl(text).strip()
        if not text or _is_style_value(text):
            return False
        if len(text) < 2 and not _HANGUL_RE.search(text):
            return False
        items.append({"pos": pos, "text": text, "kind": kind})
        return True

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
        if val and _looks_like_message(val) and not val.startswith(("/", "http")):
            fn = re.findall(r"(?:function\s+|(?:const|let)\s+)([A-Za-z_$][\w$]*)\s*(?:=\s*(?:async\s*)?\(|\()",
                            src[max(0, m.start() - 600):m.start()])
            validating = bool(fn) and re.search(r"(?i)valid|check|verify|rule|error", fn[-1])
            # 시간 표시("방금 전") 같은 반환 문자열을 '에러'로 보고하지 않는다
            add(m.end(), val, "에러" if validating or _ERRORISH_RE.search(val) else "표시 문자열")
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
                if not add(op + 1 + apos, val, "에러(검증)"):
                    continue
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
    # 커스텀 컴포넌트 prop에 적은 문구 (Content=, message=, text= …)
    skip_keys = {"className", "class", "style", "key", "id", "to", "href", "src", "name", "value", "type",
                 "placeholder", "aria-label", "title", "alt", "label", "emptyText", "helperText"}
    for m in re.finditer(r"""(?<![\w:.-])([A-Za-z]\w*)\s*=\s*\{?\s*(["'`])([^"'`{}\n]*[\uac00-\ud7a3][^"'`{}\n]*)\2""", src):
        if m.group(1) in skip_keys or m.group(1).startswith("data"):
            continue
        lo = max(0, m.start() - 800)
        for tm in reversed(list(re.finditer(r"<[A-Za-z]", src[lo:m.start()]))):
            parsed = _parse_jsx_open_tag(src, lo + tm.start())
            if parsed and parsed[2] > m.start() and m.group(1) in parsed[1]:
                added = add(m.start(3), m.group(3), f"속성:{m.group(1)}")
                cond = _jsx_cond(src, lo + tm.start())
                if added and cond:
                    items[-1]["cond_override"] = cond
                break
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
        if _is_ui_text(v) and add(m.start(), v, "UI 텍스트(조건부)"):
            items[-1]["cond_override"] = _collapse(m.group(1), 100)
    for m in re.finditer(r"\?\s*" + lit + r"\s*:\s*" + lit, src):
        g = m.groups()
        a = next((x for x in g[:3] if x is not None), None)
        b = next((x for x in g[3:] if x is not None), None)
        pre = src[max(0, m.start() - 100):m.start()]
        pre = re.split(r"[{(\n;]|=>|(?<![=!<>])=(?!=)", pre)[-1].strip()
        for v, neg in ((a, False), (b, True)):
            if v and _is_ui_text(v) and add(m.start(), v, "UI 텍스트(조건부)"):
                if pre:
                    items[-1]["cond_override"] = _collapse(f"!({pre})" if neg else pre, 100)
    return items


def _brace_blocks(src: str, pattern: str) -> list:
    """pattern(끝이 `{`)으로 시작하는 블록의 (본문 시작, 끝) 목록."""
    out = []
    for m in re.finditer(pattern, src):
        e = _find_matching(src, m.end() - 1, "{", "}")
        if e != -1:
            out.append((m.end(), e))
    return out


def _else_blocks(src: str) -> list:
    out = []
    for m in re.finditer(r"\bif\s*\(", src):
        c = _find_matching_paren(src, m.end() - 1)
        if c == -1:
            continue
        am = re.compile(r"\s*\{").match(src, c + 1)
        if not am:
            continue
        e = _find_matching(src, am.end() - 1, "{", "}")
        if e == -1:
            continue
        em = re.compile(r"\s*else\s*(?!if\b)(\{)?").match(src, e + 1)
        if not em:
            continue
        if em.group(1):
            end = _find_matching(src, em.end() - 1, "{", "}")
        else:
            end = src.find("\n", em.end())
        if end != -1:
            cond = _collapse(src[m.end():c], 150)
            out.append({"cond": f"!({cond})", "start": em.end(), "end": end, "body": src[em.end():end]})
    return out


def _flow_context(src: str):
    """try/catch·promise 체인 범위를 계산해, 위치 → (설명, 블록 시작) 함수를 돌려준다."""
    catches = [(a, b, "실패 시(catch)") for a, b in
               _brace_blocks(src, r"\bcatch\s*(?:\([^)]*\))?\s*\{")]
    tries = [(a, b, None) for a, b in _brace_blocks(src, r"\btry\s*\{")]
    for m in re.finditer(r"\.(then|catch)\s*\(", src):
        e = _find_matching_paren(src, m.end() - 1)
        if e != -1:
            catches.append((m.end(), e, "실패 시(.catch)" if m.group(1) == "catch" else "성공 후(.then)"))

    def at(pos):
        inside = [x for x in catches + tries if x[0] <= pos < x[1]]
        if not inside:
            return "", -1
        a, _, label = min(inside, key=lambda x: x[1] - x[0])
        if label is None:  # try 본문: 앞에 await가 있으면 요청 성공 뒤에 뜨는 문구
            label = "요청 성공 시(await 이후)" if re.search(r"\bawait\b", src[a:pos]) else ""
        return label, a

    return at


def _attach_conditions(src: str, items: list, blocks: list) -> None:
    all_blocks = blocks + _else_blocks(src)
    flow = _flow_context(src)
    for it in items:
        cond = it.get("cond_override", "")
        if not cond and it.get("text_node"):
            cond = _text_cond(src, it["pos"])
        b = _innermost(all_blocks, it["pos"])
        it["block"] = b
        if not cond and b:
            cond = b["cond"]
        if _kind_prio(it["kind"]) > 0 and not it.get("cond_override") and not it["kind"].startswith(("버튼", "에러(검증)")):
            label, start = flow(it["pos"])
            if label:
                if not cond:
                    cond = label
                elif b and b["start"] >= start:
                    cond = f"{label} · {cond}"  # try/catch 안의 if
                else:
                    cond = f"{cond} · {label}"  # if 안의 try/catch
        it["cond"] = cond or ("-" if it["kind"] in ("UI 텍스트", "placeholder", "aria-label")
                              or it["kind"].startswith("속성:") else "코드 분기")


def extract_messages(files: dict, i18n: dict = None) -> list:
    msgs = []
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        if fname.endswith(".html"):  # noscript·CRA/Vite 기본 제목은 제품 문구가 아니다
            src = re.sub(r"<noscript>.*?</noscript>|<title>\s*(?:React App|Vite App|Vite \+ [\w ]+)\s*</title>",
                         lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)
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
        if not re.search(r"\.\w{2,5}$", m.group(2)):  # "/default.jpg"는 이동이 아니라 파일 경로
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
        flow = _flow_context(src)
        confirmed = set(re.findall(r"([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?(?:window\.)?confirm\s*\(", src))
        by_block = {}
        for it in items:
            b = _innermost(blocks, it["pos"])
            if b is not None and _kind_prio(it["kind"]) > 0 and not it["kind"].startswith(("버튼",)):
                by_block.setdefault(id(b), []).append(it)
        for b in blocks:
            body, cond = b["body"], b["cond"]
            msgs = by_block.get(id(b), [])
            stops = bool(re.search(r"\b(?:return|throw)\b", body))
            targets = _redirect_targets(body)
            bare = re.fullmatch(r"\s*return\s*;?\s*", body) is not None
            if msgs:
                texts = " / ".join(f'"{m["text"]}"' for m in msgs[:3])
                # 블록 안 try/catch에서 뜨는 문구는 요청 결과 안내이지 입력 검증이 아니다
                direct = [m for m in msgs if flow(m["pos"])[1] < b["start"]]
                success = all("성공" in m["kind"] or _SUCCESS_RE.search(m["text"]) for m in msgs)
                errorish = any(_ERRORISH_RE.search(m["text"]) or "에러" in m["kind"] for m in direct)
                if re.match(r"(?:\w*[Ee]rror|err|e)\b(?!\s*[=!]==?\s*['\"]{2})", cond):
                    kind, effect = "실패 처리", f"메시지 {texts}" + (" 후 중단" if stops else "")
                elif re.search(r"\bconfirm\s*\(", cond) or cond in confirmed:
                    kind, effect = "확인 절차", f"확인 승인 후 진행, 결과 메시지 {texts}"
                elif success or not direct or not (stops or errorish or cond.startswith("!")):
                    kind, effect = "분기 안내", f"메시지 {texts}"
                else:
                    kind, effect = "입력 검증", f"메시지 {texts}" + (" 후 중단" if stops else "")
            elif targets:
                kind, effect = "접근 제어/이동", "이동 → " + ", ".join(f"`{t}`" for t in targets[:3])
            elif bare and cond.lstrip("!") in confirmed:
                kind, effect = "확인 절차", "취소하면 중단"
            elif bare and re.match(r"^(?:is[A-Z]\w*ing|isLoading|loading|submitting|pending)\b(?:\[[\w.]+\])?$", cond):
                kind, effect = "중복 실행 방지", "처리 중이면 무시"
            elif re.search(r"\.length\s*(?:(?:<=|<)\s*\d+|>=\s*(?:[2-9]|\d\d)|>\s*[1-9])", cond):
                kind, effect = "범위 제한", ("충족 시 중단" if stops else "충족할 때만 실행: " + _collapse(body, 60))
            elif re.search(r"\.trim\(\)|(?:===|==|!==|!=)\s*(?:\"\"|'')", cond):
                kind, effect = "입력 조건", "중단" if stops else "조건 충족 시에만 실행"
            elif stops:
                rv = re.search(r"\b(?:return|throw)\b\s*([^;\n]*)", body)
                rtxt = rv.group(1).strip() if rv else ""
                if rtxt.startswith(("<", "(<")):
                    shown = _collapse(re.sub(r"<[^>]+>", " ", rtxt), 60)
                    kind, effect = "조건부 렌더링", f'화면 대체 "{shown}"' if shown else "화면 대체"
                elif re.search(r"\bthrow\b[^;\n]*['\"`]", body):
                    tm = re.search(r"\bthrow\b\s*([^;\n]*)", body)
                    kind, effect = "예외 발생", "throw " + _collapse(tm.group(1), 60)
                elif rtxt[:1] in "'\"`" and len(rtxt) > 2:
                    kind, effect = "표시 형식", "표시 " + _collapse(rtxt, 60)
                elif re.match(r"^(?:-?\d|[A-Z][A-Z0-9_]{2,}\b|true\b|false\b|['\"`])", rtxt):
                    # 정책 값(숫자·상수·문자열)을 돌려주는 분기만 규칙으로 본다. `if (!x) return;`
                    # 같은 가드절·`return x`는 노이즈라 제외 — 비프런트엔드 코드에서 규칙 표의
                    # 85%가 이런 행이었다(검증: npm CLI 소스).
                    kind, effect = "조건 반환", "반환 " + _collapse(rtxt, 60)
                else:
                    continue
            else:
                # 로그 출력·문자열 속 대문자는 정책 상수의 근거가 아니다
                core = re.sub(r"console\.\w+\([^\n]*|'[^'\n]*'|\"[^\"\n]*\"|`[^`]*`", "", body)
                if not (re.search(r"\b[A-Z][A-Z0-9_]{2,}\b|[+\-*/]?=\s*-?\d", core) and len(body) < 240):
                    continue
                kind, effect = "분기 규칙", _collapse(body, 90)
            rules.append({"kind": kind, "condition": cond, "effect": effect, "source": fname})
        # `if (ok) {…} else { alert(…) }` — 검증 문구가 else 쪽에 있는 경우
        for b in _else_blocks(src):
            failed = [m for m in items if b["start"] <= m["pos"] < b["end"]
                      and m["kind"].startswith(("확인(alert)", "알림")) and not _SUCCESS_RE.search(m["text"])]
            if failed and _ERRORISH_RE.search(failed[0]["text"]):
                rules.append({"kind": "입력 검증", "condition": b["cond"],
                              "effect": f'메시지 "{failed[0]["text"]}"', "source": fname})
        # 필수 입력 표시
        fields = []
        for m in re.finditer(r"<(?:input|textarea|select|Input|TextField|Select)\b", src):
            parsed = _parse_jsx_open_tag(src, m.start())
            if parsed and "required" in parsed[1]:
                a = parsed[1]
                label = next((a[k] for k in ("name", "value", "v-model", "placeholder", "type")
                              if isinstance(a.get(k), str)), m.group(0)[1:])
                fields.append(_collapse(str(label), 30))
        if fields:
            effect = "required 속성"
            if not re.search(r"onSubmit|@submit|handleSubmit\(", src) or (
                    "<form" in src and not re.search(r"<form[^>]*(?:onSubmit|@submit|action=)", src)):
                effect += " — 폼 제출 처리(onSubmit)가 없어 실제로 검사되는지 확인 필요"
            rules.append({"kind": "필수 입력", "condition": "required: " + ", ".join(dict.fromkeys(fields)),
                          "effect": effect, "source": fname})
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
            opened = []
            for i, ch in enumerate(cond):
                if ch == "(":
                    opened.append(i)
                elif ch == ")" and opened:
                    opened.pop()
            if opened:
                cond = cond[opened[-1] + 1:].strip()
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
    merged = {}  # 여러 파일에 복붙된 같은 규칙은 한 행으로
    for r in rules:
        merged.setdefault((r["kind"], r["condition"], r["effect"]), set()).add(r["source"])
    return [{"kind": k, "condition": c, "effect": e, "source": ", ".join(sorted(src_))}
            for (k, c, e), src_ in sorted(merged.items())]


# ── 1-D. 화면 전환 ───────────────────────────────────────────

def _norm_target(t: str):
    t = _tpl(t).strip()
    if not t.startswith("/") or t.startswith("//"):
        return None
    t = re.split(r"[?#]", t, maxsplit=1)[0]
    t = re.sub(r"\{[^}]*\}", ":param", t)
    return t or "/"


def _norm_external(t: str):
    """location 이동 대상: 내부 경로 또는 외부 URL."""
    t = _tpl(t).strip()
    return t if re.match(r"^https?://", t) else _norm_target(t)


def extract_transitions(files: dict, routes: list = None) -> list:
    """화면 이동 호출/링크 수집: navigate·router.push/replace·redirect·location,
    `<Navigate>`·`<Link>`·`<router-link>`·`<a href="/…">`. 삼항/템플릿 리터럴 인자와
    `{ name: "route" }` 형태도 잡는다. 정의된 라우트와 맞지 않는 내부 경로는
    `missing_route`로 표시한다(없는 화면으로 가는 메뉴)."""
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
    ]
    lit = r"""\s*=\s*(?:\{\s*)?(?:"\s*)?(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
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
        for m in re.finditer(r"(?<![\w$.])navigate\s*\(\s*-\d+\s*\)|\b(?:router|history|\$router)\.(?:back\s*\(|go\s*\(\s*-)", src):
            add("(뒤로가기)", "history back", fname)
        for m in re.finditer(r"<Navigate\b[^>]*?\bto" + lit, src):
            add(_norm_target(next(g for g in m.groups() if g is not None)), "<Navigate>", fname)
        for m in re.finditer(r"<(?:Link|NavLink|router-link|RouterLink|NuxtLink)\b[^>]*?(?<![\w])(?::|v-bind:)?(?:to|href)" + lit, src):
            add(_norm_target(next(g for g in m.groups() if g is not None)), "링크(Link)", fname)
        for m in re.finditer(r"<a\b[^>]*?\bhref\s*=\s*[\"'](/[^\"'#?]*)", src):
            add(_norm_target(m.group(1)), "링크(<a href>)", fname)
        # window.location = / .href = / .assign() / .replace() — 외부 URL·변수 포함
        env = None
        for m in re.finditer(r"(?<![\w$])(?:window\.|document\.)?location(?:(?:\.href)?\s*=(?!=)|\.(?:assign|replace)\s*\()\s*", src):
            if env is None:
                env = _string_env(fname, files)
            expr = _read_expr(src, m.end())
            if expr[:1] in "'\"`" or "+" in expr:
                val = _eval_str(expr, env)
            else:
                val = env.get(expr, "")
            add(_norm_external(val), "window.location", fname)
    uniq = {(t["target"], t["source"], t["via"]): t for t in trans}
    out = sorted(uniq.values(), key=lambda t: (t["source"], t["target"], t["via"]))
    routes = extract_routes(files) if routes is None else routes
    paths = [r["path"] for r in routes if r["path"] not in ("*", "/*")]
    names = {r["name"] for r in routes if r.get("name")}
    fold = not any(r.get("file_defined") for r in routes)
    for t in out:
        target = t["target"]
        if not paths:
            continue
        if target.startswith("name:"):
            t["missing_route"] = bool(names) and target[5:] not in names
        elif target.startswith("/") and not re.search(r"\.\w{2,5}$", target) and not target.startswith("/api/"):
            t["missing_route"] = _match_route(target, paths, fold) is None
    return out


# ── 1-F. 상태 관리 ───────────────────────────────────────────

# 라우터/빌트인 훅은 '전역 상태'가 아니므로 상태 표에서 제외한다.
_NON_STATE_HOOKS = {
    "useNavigate", "useLocation", "useParams", "useSearchParams", "useRouter",
    "useRoute", "usePathname", "useRouteError", "useHistory", "useMatch",
    "useState", "useRef", "useMemo", "useCallback", "useEffect", "useLayoutEffect",
    "useReducer", "useId", "useTransition", "useDeferredValue", "useTranslation",
    "useForm", "useFormik", "useMediaQuery", "useWindowSize", "useDebounce", "useThrottle",
    "useInView", "useOutletContext",
}


def _storage_usages(files: dict) -> list:
    """localStorage/sessionStorage 키별 읽기·저장·삭제. 읽기만 하는 키는 오타·누락
    후보라 표시한다(실코드: `user_id`로 저장하고 `userId`로 읽음)."""
    keys, dynamic = {}, set()
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        env = None
        for m in re.finditer(r"(?<![\w$])(localStorage|sessionStorage)\.(getItem|setItem|removeItem)\s*\(\s*", src):
            expr = _read_expr(src, m.end())
            if expr[:1] in "'\"":
                key = expr.strip("'\"")
            else:
                env = _string_env(fname, files) if env is None else env
                key = env.get(expr)
            op = {"getItem": "읽기", "setItem": "저장", "removeItem": "삭제"}[m.group(2)]
            if key is None:
                if op == "저장":
                    dynamic.add(m.group(1))
                continue
            ops, srcs = keys.setdefault((m.group(1), key), (set(), set()))
            ops.add(op)
            srcs.add(fname)
    out = []
    for (store, key), (ops, srcs) in keys.items():
        fields = "·".join(o for o in ("읽기", "저장", "삭제") if o in ops)
        if "읽기" in ops and "저장" not in ops and store not in dynamic:
            fields += " — ⚠️ 저장하는 코드 미발견"
        out.append({"hook": f'{store}["{key}"]', "fields": fields, "source": ", ".join(sorted(srcs))})
    return out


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
    usages += _storage_usages(files)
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


# ── 비밀값 가리기 ─────────────────────────────────────────────

_SECRET_NAME = (r"(?:api[_-]?key|secret|token|passw(?:or)?d|private[_-]?key|access[_-]?key|"
                r"client[_-]?secret|authorization)")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)([\w$]*" + _SECRET_NAME + r"[\w$]*[\"']?\s*[:=]\s*`?)([\"'])([^\"'\n`]{8,})\2")


def _secret_literals(files: dict) -> set:
    """이름이 비밀값을 뜻하는 상수·속성에 적힌 문자열 값. 표의 어느 칸에 옮겨지든
    가릴 수 있도록 값 자체를 모은다."""
    found = set()
    for fname, src in files.items():
        if fname.endswith("package.json"):
            continue
        for m in _SECRET_ASSIGN_RE.finditer(src):
            value = m.group(3)
            if not (_HANGUL_RE.search(value) or " " in value or value.startswith(("/", "{", "$"))):
                found.add(value)
        for pattern, _ in SECRET_KEY_PATTERNS:
            found.update(m.group(0) for m in re.finditer(pattern, src))
    return found


def redact(text: str, literals=()) -> str:
    """출력물에서 비밀값을 `[REDACTED]`로 바꾼다. 스킬 규칙: 값은 절대 문서에 싣지 않는다."""
    for value in sorted(literals, key=len, reverse=True):
        text = text.replace(value, "[REDACTED]")
    for pattern, _ in SECRET_KEY_PATTERNS:
        text = re.sub(pattern, "[REDACTED]", text)
    return text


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


_OTHER_LANG_EXT = {".rs", ".kt", ".java", ".swift", ".dart", ".py", ".go", ".rb", ".php",
                   ".cs", ".c", ".cpp", ".m"}
_SDK_DATA_RE = re.compile(
    r"\b(?:getDocs?|addDoc|setDoc|updateDoc|deleteDoc|onSnapshot)\s*\(\s*(?:collection|doc|query|\w+Ref)\b|"
    r"\.from\(\s*['\"]\w+['\"]\s*\)\s*\.(?:select|insert|update|delete|upsert)\b|"
    r"\b(?:useQuery|useMutation)\s*\(\s*gql`")


def coverage_warnings(root: pathlib.Path, files: dict) -> list:
    """표에 없는 것이 '없는 것'으로 읽히지 않도록, 추출기가 못 보는 영역을 문서 첫머리에 알린다."""
    out = []
    other = {}
    for p in _walk_safe_files(root):
        if p.suffix in _OTHER_LANG_EXT and not any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            other[p.suffix] = other.get(p.suffix, 0) + 1
    analyzed = sum(1 for f in files if not f.endswith(("package.json", ".html")))
    if sum(other.values()) > analyzed:
        kinds = ", ".join(f"`{k}` {v}개" for k, v in sorted(other.items(), key=lambda kv: -kv[1])[:3])
        out.append(f"**지원 범위 밖 코드가 대부분이다** ({kinds} / 분석한 소스 {analyzed}개). "
                   "이 추출기는 React·Next·Vue·바닐라 JS 프런트엔드만 읽는다. 아래 표로 제품 전체를 설명하지 말 것.")
    sdk = [f for f, src in files.items() if _SDK_DATA_RE.search(src)]
    if sdk:
        out.append("**SDK로 직접 데이터에 접근하는 코드가 있다** (" + ", ".join(f"`{f}`" for f in sdk[:8])
                   + (f" 외 {len(sdk) - 8}개" if len(sdk) > 8 else "")
                   + "). Firestore·Supabase·GraphQL 호출은 `1-C. API 호출` 표에 **나오지 않으므로** 해당 파일을 읽어 채울 것.")
    return out


def build_facts_md(root, routes, comps, apis, consts, rules, trans, msgs, state,
                   integ, snap, secrets, base_urls=None, dead=None, warnings=()) -> str:
    s = ["<!-- scripts/extract.py 출력 — 정규식 기반 사실 후보. 코드와 대조하고 틀린 행은 [수동 정정]으로 고친다. -->",
         ""]
    if warnings:
        s += ["## ⚠️ 추출 범위 경고", ""] + [f"- {w}" for w in warnings] + [""]
    if secrets:
        s += ["## ⚠️ 1-J. 하드코딩 시크릿 노출 스캔 — 발견됨 (값은 미출력)", "",
              md_table(["파일 경로", "발견 패턴", "git 추적됨"],
                       [[f["path"], f["pattern"], "예 — 즉시 로테이션 권고" if f["tracked"]
                         else "아니오"] for f in secrets]),
              "", "> 실제 값은 이 문서에 포함하지 않았다. git 추적 대상이면 이미 커밋 "
              "이력에 남아있으므로 값 로테이션 + 히스토리 제거를 권고한다.", ""]
    else:
        s += ["## 1-J. 하드코딩 시크릿 노출 스캔", "", "발견된 항목 없음 (스캔 범위 내).", ""]
    dead = set(dead or ())

    def src_cell(source):
        return ", ".join(_code(f) + (" (미사용 추정)" if f in dead else "")
                         for f in str(source).split(", "))

    api_routes = [r for r in routes if r["component"].startswith("(API")]
    screen_routes = [r for r in routes if not r["component"].startswith("(API")]
    s += ["## 1-H. As-Is 스냅샷 (비교 기준선)", "",
          md_table(["항목", "값"], [["기준 커밋", f"`{snap['commit']}`"],
                                    ["커밋 시점", snap["commit_time"]],
                                    ["분석 파일 수", len(snap["files"])],
                                    ["분석 파일", " · ".join(f"`{f}`" for f in snap["files"])]]),
          "", "## 1-A. 라우트 맵", "",
          md_table(["Path", "컴포넌트", "보호", "근거 파일"],
                   [[r["path"], r["component"], guard_label(r["guard"]), src_cell(r["source"])]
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
          md_table(["엔드포인트", "메서드", "서버", "근거"],
                   [[_code(a["endpoint"]), a["method"], _code(a["server"]) if a.get("server") else "-",
                     src_cell(a["source"])] for a in apis])
          if apis else "(API 호출 미발견)"]
    if base_urls:
        s += ["", "**기본 URL 설정 (baseURL)**", "",
              md_table(["값(원문)", "근거 파일"], [[_code(v), _code(f)] for v, f in base_urls])]
    s += ["", "## 1-C. 비즈니스 상수", "",
          md_table(["상수", "값", "근거 파일"],
                   [[_code(c["name"]), _code(c["value"]), src_cell(c["source"])] for c in consts])
          if consts else "(상수 미발견)",
          "", "## 1-C. 검증/차단/분기 규칙", "",
          md_table(["유형", "조건", "효과", "근거 파일"],
                   [[r["kind"], _code(r["condition"]), r["effect"], src_cell(r["source"])]
                    for r in rules]) if rules else "(규칙 미발견)",
          "", "## 1-D. 화면 전환 호출", "",
          md_table(["출발(파일)", "도착 경로", "방식", "비고"],
                   [[src_cell(t["source"]), _code(t["target"]), t["via"],
                     "⚠️ 일치하는 라우트 미발견" if t.get("missing_route") else "-"] for t in trans])
          if trans else "(전환 호출 미발견)",
          "", "## 1-E. 사용자 노출 문구 (에러/메시지 카탈로그 원자료)", "",
          md_table(["ID", "문구", "유형", "노출 조건", "근거 파일"],
                   [[f"MSG-{i+1:02d}", m["text"], m["kind"],
                     _code(m["cond"]) if m["cond"] != "-" else "-", src_cell(m["source"])]
                    for i, m in enumerate(msgs)]) if msgs else "(문구 미발견)",
          "", "## 1-F. 상태 관리 사용처", "",
          md_table(["상태 단위", "사용 필드/액션 (← 선택자)", "사용 파일"],
                   [[_code(u["hook"]), u["fields"], src_cell(u["source"])] for u in state])
          if state else "(전역 상태·브라우저 저장소 사용 미발견)",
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
          *(["## 1-K. 진입점에서 도달하지 않는 파일 (미사용 추정)", "",
             ", ".join(_code(f) for f in sorted(dead)), "",
             "> import 그래프 기준. 이 파일들에서 나온 항목은 표에 `(미사용 추정)`으로 표시했다.", ""]
            if dead else []),
          f"<!-- 추출 통계: 라우트 {len(screen_routes)} · 컴포넌트 {len(comps)} · API {len(apis)} · "
          f"상수 {len(consts)} · 규칙 {len(rules)} · 전환 {len(trans)} · 문구 {len(msgs)} · "
          f"상태 {len(state)} · 트래킹 {len(integ['tracking'])} -->"]
    return "\n".join(s) + "\n"


def _match_route(target: str, route_paths: list, fold_case: bool = True):
    """전환 대상 경로를 라우트 경로에 매칭한다. react-router·vue-router처럼 대소문자를
    무시하고(파일 기반 라우팅 제외), 동적·선택 세그먼트와 `/x/*`를 인정한다."""
    norm = (lambda v: v.casefold()) if fold_case else (lambda v: v)
    if target in route_paths:
        return target
    want = norm(target.strip("/"))
    for rp in route_paths:
        if norm(rp.strip("/")) == want:
            return rp
    ts = want.split("/")
    for loose in (False, True):  # 1차: 리터럴 우선, 2차: 대상의 {식}이 어떤 조각이든 허용
        for rp in route_paths:
            if rp in ("/", "*", "/*"):
                continue
            rs = norm(rp.strip("/")).split("/")
            if rs[-1] == "*":
                rs = rs[:-1]
                cand = ts[:len(rs)]
            else:
                cand = ts
            while len(rs) > len(cand) and rs[-1].endswith("?"):
                rs = rs[:-1]
            if len(rs) != len(cand):
                continue
            if all(a == b or a.startswith(":") or (loose and b == ":param") for a, b in zip(rs, cand)):
                return rp
    return None


def _import_closure(start: list, files: dict, stop: set) -> set:
    """start에서 import로 닿는 파일. stop(다른 화면의 컴포넌트)은 넘어가지 않는다."""
    seen, todo = set(), list(start)
    while todo:
        f = todo.pop()
        if f in seen or f not in files:
            continue
        seen.add(f)
        for _, spec in _iter_imports(files[f]):
            t = _resolve_import(f, spec, files)
            if t and t not in stop:
                todo.append(t)
    return seen


def _is_ui_file(fname: str, src: str) -> bool:
    """화면 이동을 화면에 귀속시켜도 되는 파일(UI·훅). API 인터셉터는 제외."""
    return (fname.endswith((".vue", ".html")) or re.search(r"<[A-Za-z][\w.]*[\s/>]", src) is not None
            or posixpath.basename(fname).startswith("use"))


def build_flow_skeleton(routes, trans, comps, files=None) -> dict:
    """flowgen.py 입력 스켈레톤. LLM이 라벨/점선(추정 표시)을 보강해 사용한다.

    화면 노드는 라우트(와일드카드·API 핸들러 제외). 간선은 화면 컴포넌트와 그 화면이
    쓰는 자식 컴포넌트에서 발생한 이동이고, 라우터 바깥(헤더·하단 메뉴)의 이동은
    '공통 메뉴' 노드에서 나간다."""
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
    global_files = set()
    if files:
        screen_files = set(file_paths)
        routers = [r["source"] for r in screens if not r.get("file_defined")]
        owners = {}
        for f, paths in list(file_paths.items()):
            for child in _import_closure([f], files, screen_files - {f}):
                owners.setdefault(child, []).extend(paths)
        global_files = _import_closure(routers, files, screen_files) - screen_files
        file_paths = {f: list(dict.fromkeys(p)) for f, p in owners.items()
                      if f in screen_files or _is_ui_file(f, files[f])}
        global_files = {f for f in global_files if f not in file_paths and _is_ui_file(f, files[f])}
    route_paths = list(path_id)
    fold = not any(r.get("file_defined") for r in screens)
    edges, seen = [], set()
    for t in trans:
        target = t["target"]
        if target.startswith("name:"):
            dst = name_path.get(target[5:])
        elif target.startswith("/"):
            dst = _match_route(target, route_paths, fold)
        else:
            dst = None
        if not dst:
            continue
        if t["source"] in global_files:
            starts = [("_global", None)]
        else:
            starts = [(path_id[p], p) for p in file_paths.get(t["source"], []) if p in path_id]
        for sid, sp in starts:
            if sp == dst or (sid, dst) in seen:
                continue
            seen.add((sid, dst))
            edges.append({"from": sid, "to": path_id[dst], "label": t["via"]})
    entry = [path_id.get("/", nodes[0]["id"] if nodes else "root")]
    if any(e["from"] == "_global" for e in edges):
        nodes.append({"id": "_global", "label": "공통 메뉴", "guard": "public"})
        entry.append("_global")
    return {"nodes": nodes, "edges": edges, "entry": entry}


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
    trans = extract_transitions(files, routes)
    msgs = extract_messages(files, i18n)
    state = extract_state(files)
    integ = extract_integrations(files)
    snap = extract_snapshot(root, files)
    secrets = extract_secret_findings(root)
    base_urls = extract_base_urls(files)

    md = build_facts_md(root, routes, comps, apis, consts, rules, trans, msgs,
                        state, integ, snap, secrets, base_urls, unreachable_files(files),
                        coverage_warnings(root, files))
    literals = _secret_literals(files)
    md = redact(md, literals)
    if args.output:
        # 스킬 Step 1은 `reverse-*-output/_facts.md`처럼 아직 없는 폴더를 지정한다.
        # allowed-tools에 mkdir가 없으므로 출력 폴더는 스크립트가 직접 만든다.
        pathlib.Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.output).write_text(md, encoding="utf-8")
        print(f"✅ 사실 표 생성 완료: {args.output}", file=sys.stderr)
    else:
        print(md)

    if args.emit_flow:
        flow = build_flow_skeleton(routes, trans, comps, files)
        pathlib.Path(args.emit_flow).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.emit_flow).write_text(
            redact(json.dumps(flow, ensure_ascii=False, indent=2), literals), encoding="utf-8")
        print(f"✅ 흐름 스켈레톤 생성 완료: {args.emit_flow}", file=sys.stderr)

    if secrets:
        print(f"⚠️  시크릿 노출 의심 {len(secrets)}건 발견 — facts.md 1-J 참조",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
