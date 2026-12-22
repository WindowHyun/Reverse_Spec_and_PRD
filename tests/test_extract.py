#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract.py / render.py 회귀 테스트 (stdlib unittest만 사용).

실행:  python3 -m unittest discover -s tests -v
각 테스트는 '실전 코드에서 놓쳤던 패턴'을 고정한다 — 해당 패턴이 다시 깨지면
실패해야 한다. fixtures/ 는 현업에서 흔한 React/Vue/Next.js 스타일로 작성한 소형 앱이다.
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "reverse-prd" / "scripts"
FIX = pathlib.Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))
import extract as x  # noqa: E402
import render  # noqa: E402


def facts(name):
    files = x.read_sources(FIX / name)
    routes = x.extract_routes(files)
    return {
        "files": files,
        "routes": routes,
        "comps": x.extract_components(files, routes),
        "apis": x.extract_api_calls(files),
        "consts": x.extract_constants(files),
        "rules": x.extract_rules(files),
        "trans": x.extract_transitions(files),
        "msgs": x.extract_messages(files),
        "state": x.extract_state(files),
        "integ": x.extract_integrations(files),
    }


def route_map(f):
    return {r["path"]: (r["component"], r["guard"]) for r in f["routes"]}


class ReactGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = facts("react-shop")

    def test_private_route_wrapper_is_a_guard(self):
        rm = route_map(self.f)
        # 회귀: PrivateRoute 래퍼를 가드로 인식 못해 전부 '공개'로 보고했었다
        self.assertEqual(rm["/orders"], ("OrderList", "login"))
        self.assertEqual(rm["/checkout"], ("Checkout", "login"))

    def test_role_guard_from_roles_prop(self):
        self.assertEqual(route_map(self.f)["/admin/users"], ("AdminUsers", "role:ADMIN"))

    def test_index_route_and_public_routes(self):
        rm = route_map(self.f)
        self.assertEqual(rm["/"], ("Home", "public"))
        self.assertEqual(rm["/login"], ("Login", "public"))

    def test_wildcard_redirect_is_not_a_component(self):
        rm = route_map(self.f)
        self.assertIn("*", rm)
        self.assertTrue(rm["*"][0].startswith("(리다이렉트"))

    def test_constants_are_not_components(self):
        names = {c["name"] for c in self.f["comps"]}
        self.assertNotIn("MIN_ORDER_AMOUNT", names)
        self.assertNotIn("BASE_SHIPPING", names)


class ReactMessages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = facts("react-shop")
        cls.texts = {m["text"]: m for m in cls.f["msgs"]}

    def test_toast_and_modal_messages_captured(self):
        # 회귀: antd message.*/Modal.* 문구가 하나도 수집되지 않았었다
        for t in ("이메일 또는 비밀번호를 확인해주세요.", "주문이 취소되었습니다.",
                  "결제하시겠습니까?", "회원을 삭제하시겠습니까?",
                  "주문 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."):
            self.assertIn(t, self.texts)

    def test_template_literal_message_keeps_placeholder(self):
        self.assertIn("최소 주문금액은 {MIN_ORDER_AMOUNT.toLocaleString()}원입니다.", self.texts)

    def test_zod_messages_with_field_and_rule(self):
        m = self.texts["비밀번호는 8자 이상이어야 합니다."]
        self.assertEqual(m["kind"], "에러(검증)")
        self.assertIn(".min(8)", m["cond"])

    def test_message_condition_comes_from_enclosing_if(self):
        self.assertEqual(self.texts["최소 주문금액은 {MIN_ORDER_AMOUNT.toLocaleString()}원입니다."]["cond"],
                         "subtotal < MIN_ORDER_AMOUNT")

    def test_ternary_text_gets_condition(self):
        self.assertEqual(self.texts["무료"]["cond"], "shipping === 0")

    def test_no_code_fragments_as_ui_text(self):
        # 회귀: 제네릭/화살표/return ( 같은 코드 조각이 문구로 섞였었다
        for t in self.texts:
            self.assertNotIn(";", t)
            self.assertNotIn("http.get", t)
            self.assertNotIn("return", t)

    def test_commented_out_jsx_is_ignored(self):
        self.assertNotIn("구버전 삭제", self.texts)


class ReactLogicAndApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = facts("react-shop")

    def test_generic_typed_axios_calls(self):
        got = {(a["method"], a["endpoint"]) for a in self.f["apis"]}
        # 회귀: http.get<Order[]>("/v1/orders") 제네릭 호출을 놓쳤었다
        self.assertIn(("GET", "/v1/orders"), got)
        self.assertIn(("POST", "/v1/orders"), got)
        self.assertIn(("POST", "/v1/orders/{id}/cancel"), got)
        self.assertIn(("DELETE", "/v1/admin/users/{id}"), got)

    def test_commented_out_api_is_not_reported(self):
        self.assertNotIn("/api/old/legacy", {a["endpoint"] for a in self.f["apis"]})

    def test_business_rules_present(self):
        rules = {(r["kind"], r["condition"]) for r in self.f["rules"]}
        self.assertIn(("조건 계산", "total >= FREE_SHIPPING_OVER"), rules)
        self.assertIn(("값 매핑", "switch (grade)"), rules)
        self.assertIn(("입력 검증", "subtotal < MIN_ORDER_AMOUNT"), rules)
        self.assertIn(("접근 제어/이동", "!user"), rules)

    def test_switch_mapping_values(self):
        r = next(r for r in self.f["rules"] if r["kind"] == "값 매핑")
        self.assertIn('"VIP" → 0.1', r["effect"])

    def test_array_and_object_constants(self):
        c = {c["name"]: c["value"] for c in self.f["consts"]}
        self.assertEqual(c["CANCELABLE"], '["PAID", "PREPARING"]')
        self.assertIn("PAID", c["STATUS_LABEL"])
        self.assertEqual(c["MIN_ORDER_AMOUNT"], "10000")

    def test_transitions_template_ternary_and_links(self):
        t = {(x_["source"].split("/")[-1], x_["target"]) for x_ in self.f["trans"]}
        self.assertIn(("Login.tsx", "/admin/users"), t)      # 삼항
        self.assertIn(("Login.tsx", "/"), t)
        self.assertIn(("Checkout.tsx", "/orders"), t)        # 템플릿 리터럴 + 쿼리
        self.assertIn(("OrderList.tsx", "/products/:param"), t)  # <Link to=`…`>

    def test_flow_edges_are_attributed_to_real_screens(self):
        fl = x.build_flow_skeleton(self.f["routes"], self.f["trans"], self.f["comps"])
        edges = {(e["from"], e["to"]) for e in fl["edges"]}
        self.assertIn(("login", "admin_users"), edges)
        self.assertIn(("checkout", "orders"), edges)
        self.assertIn(("orders", "products_productId"), edges)
        ids = {n["id"] for n in fl["nodes"]}
        self.assertTrue({a for a, _ in edges} <= ids and {b for _, b in edges} <= ids)

    def test_state_shows_selector_and_excludes_router_hooks(self):
        hooks = {u["hook"] for u in self.f["state"]}
        self.assertNotIn("useNavigate", hooks)
        sel = [u["fields"] for u in self.f["state"] if u["hook"] == "useSelector"]
        self.assertTrue(any("s.cart.items" in s for s in sel))

    def test_integrations_scoped_package_and_tracking(self):
        svc = self.f["integ"]["service_deps"]
        self.assertIn("@sentry/react", svc)  # 회귀: 스코프 패키지가 'react'로 오인돼 누락
        self.assertIn("@tosspayments/payment-sdk", svc)
        self.assertNotIn("antd", svc)
        ev = {(t["event"], t["tool"]) for t in self.f["integ"]["tracking"]}
        self.assertIn(("purchase", "react-ga"), ev)


class VueRouterAndScriptSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = facts("vue-shop")

    def test_meta_guards(self):
        rm = route_map(self.f)
        # 회귀: meta.requiresAuth / meta.role 을 못 읽어 전부 '공개'였다
        self.assertEqual(rm["/mypage"][1], "login")
        self.assertEqual(rm["/admin"][1], "role:admin")
        self.assertEqual(rm["/login"][1], "public")

    def test_vue_files_are_components(self):
        c = {c["name"]: c["analyzed"] for c in self.f["comps"]}
        self.assertTrue(c["LoginView"])

    def test_script_setup_validation_messages(self):
        t = {m["text"]: m for m in self.f["msgs"]}
        self.assertEqual(t["아이디를 입력하세요"]["cond"], "!id.value")
        self.assertEqual(t["비밀번호는 6자 이상"]["cond"], "pw.value.length < 6")

    def test_vue_disabled_and_redirect_rules(self):
        kinds = {(r["kind"], r["condition"]) for r in self.f["rules"]}
        self.assertIn(("동작 차단", "!id || !pw"), kinds)
        self.assertTrue(any(k == "접근 제어/이동" for k, _ in kinds))


class NextFileRouting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = facts("next-shop")

    def test_app_router_pages(self):
        rm = route_map(self.f)
        # 회귀: app/ 파일 기반 라우팅이 라우트 0개로 나왔다
        self.assertIn("/", rm)
        self.assertIn("/cart", rm)
        self.assertIn("/products/:id", rm)

    def test_middleware_matcher_marks_guard_for_manual_check(self):
        self.assertEqual(route_map(self.f)["/cart"][1], "custom")
        self.assertEqual(route_map(self.f)["/products/:id"][1], "public")

    def test_push_with_custom_variable_name(self):
        self.assertIn(("app/cart/page.tsx", "/checkout"),
                      {(t["source"], t["target"]) for t in self.f["trans"]})


class CommentStripper(unittest.TestCase):
    def test_glob_and_url_inside_strings_survive(self):
        out = x._strip_comments('const m = ["/admin/*"]; const u = "https://a.com/x";\nfetch("/api/ok")')
        self.assertIn('"/admin/*"', out)
        self.assertIn("https://a.com/x", out)
        self.assertIn('fetch("/api/ok")', out)

    def test_block_and_jsx_comments_removed_line_count_kept(self):
        src = '/* a\nfetch("/api/dead")\n*/\n<div>{/* <b>죽은</b> */}<p>산</p></div>'
        out = x._strip_comments(src)
        self.assertNotIn("dead", out)
        self.assertNotIn("죽은", out)
        self.assertIn("산", out)
        self.assertEqual(out.count("\n"), src.count("\n"))

    def test_api_annotation_comment_preserved(self):
        self.assertIn("// POST /api/x", x._strip_comments("await f(); // POST /api/x"))

    def test_apostrophe_in_text_does_not_swallow_following_lines(self):
        out = x._strip_comments("<p>Don't</p>\n// dead\nfetch('/api/a')")
        self.assertNotIn("dead", out)
        self.assertIn("/api/a", out)

    def test_multiline_html_comment_in_vue(self):
        out = x._strip_comments("<!--\n<button>죽은</button>\n-->\n<p>산</p>", markup=True)
        self.assertNotIn("죽은", out)
        self.assertIn("산", out)


class SecretsAndMisc(unittest.TestCase):
    def test_toss_and_jwt_patterns_detected_without_leaking_value(self):
        with tempfile.TemporaryDirectory() as d:
            key = "test_" + "sk_" + "A" * 20  # 소스에 리터럴 키를 남기지 않기 위해 조합
            (pathlib.Path(d) / "pay.ts").write_text(f'const k = "{key}";', encoding="utf-8")
            found = x.extract_secret_findings(pathlib.Path(d))
            self.assertEqual(len(found), 1)
            self.assertIn("토스", found[0]["pattern"])
            self.assertNotIn(key, json.dumps(found, ensure_ascii=False))

    def test_test_and_story_files_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            (p / "A.tsx").write_text('export default function A(){return <p>실제</p>}', encoding="utf-8")
            (p / "A.test.tsx").write_text('<p>테스트전용</p>', encoding="utf-8")
            (p / "A.stories.tsx").write_text('<p>스토리전용</p>', encoding="utf-8")
            self.assertEqual(sorted(x.read_sources(p)), ["A.tsx"])

    def test_deterministic_output(self):
        a = subprocess.run([sys.executable, str(SCRIPTS / "extract.py"), str(FIX / "react-shop")],
                           capture_output=True, text=True).stdout
        b = subprocess.run([sys.executable, str(SCRIPTS / "extract.py"), str(FIX / "react-shop")],
                           capture_output=True, text=True).stdout
        self.assertEqual(a, b)
        self.assertIn("| /orders | OrderList | 🔒 로그인 |", a)

    def test_table_cells_with_newlines_do_not_break_tables(self):
        t = x.md_table(["a"], [["줄1\n줄2"]])
        self.assertEqual(len(t.splitlines()), 3)


class SkillWorkflow(unittest.TestCase):
    """SKILL.md의 명령을 그대로 실행한다 — 출력 폴더가 아직 없는 상태(스킬의 실제 상황)."""

    def test_step1_to_flowgen_into_missing_output_dir(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "reverse-prd-output"  # 존재하지 않음
            r = subprocess.run([sys.executable, str(SCRIPTS / "extract.py"), str(FIX / "react-shop"),
                                "--output", str(out / "_facts.md"),
                                "--emit-flow", str(out / "_flow.json")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, str(SCRIPTS / "flowgen.py"),
                                "--input", str(out / "_flow.json"),
                                "--output", str(out / "sub" / "_flow.svg")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((out / "sub" / "_flow.svg").read_text(encoding="utf-8").startswith("<svg"))

    def test_frontmatter_is_valid_and_matches_dirname(self):
        import re
        for sk in ("reverse-prd", "reverse-spec"):
            t = (ROOT / sk / "SKILL.md").read_text(encoding="utf-8")
            fm = re.match(r"^---\n(.*?)\n---\n", t, re.S)
            self.assertIsNotNone(fm, sk)
            self.assertIn(f"name: {sk}\n", fm.group(1))
            self.assertIn("description:", fm.group(1))
            self.assertIn("scripts/extract.py", fm.group(1))  # allowed-tools 패턴


class Render(unittest.TestCase):
    def test_html_and_pdf_both_generated(self):
        with tempfile.TemporaryDirectory() as d:
            md = pathlib.Path(d) / "b.md"
            md.write_text("# 제목\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPTS / "render.py"), "--input", str(md),
                                "--outdir", d, "--name", "t"], capture_output=True, text=True)
            names = sorted(p.suffix for p in pathlib.Path(d).iterdir() if p.name.startswith("t_"))
            # 회귀: WeasyPrint>=68 에서 PDF가 죽으면서 HTML까지 못 만들었다
            self.assertIn(".html", names, r.stderr)
            try:
                import weasyprint  # noqa: F401
            except ImportError:
                self.skipTest("weasyprint 미설치 — PDF 검증 생략")
            self.assertIn(".pdf", names, r.stderr)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_pdf_failure_does_not_block_html(self):
        with tempfile.TemporaryDirectory() as d:
            md = pathlib.Path(d) / "b.md"
            md.write_text("# t\n", encoding="utf-8")
            code = (
                "import sys; sys.path.insert(0, %r); import render\n"
                "def boom(*a, **k): raise RuntimeError('pango missing')\n"
                "render.render_pdf = boom\n"
                "sys.argv = ['render.py', '--input', %r, '--outdir', %r, '--name', 't']\n"
                "sys.exit(render.main())\n" % (str(SCRIPTS), str(md), d))
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertTrue(any(p.suffix == ".html" for p in pathlib.Path(d).iterdir()))
            self.assertIn("PDF 생성 실패", r.stderr)

    def test_file_scheme_is_blocked(self):
        with self.assertRaises(ValueError):
            render._block_local_files("file:///etc/passwd")
        render._block_local_files("https://example.com/font.css")


if __name__ == "__main__":
    unittest.main()
