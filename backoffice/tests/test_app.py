from pathlib import Path
import unittest

import httpx

from backoffice.app import app


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_styleguide_both_languages_and_local_assets(self):
        for lang, heading in (("es", "Una base clara."), ("en", "A clear foundation.")):
            with self.subTest(lang=lang):
                response = await self.client.get(f"/styleguide?lang={lang}")
                self.assertEqual(response.status_code, 200)
                self.assertIn(f'<html lang="{lang}">', response.text)
                self.assertIn(heading, response.text)
                for asset in ("/design-system/index.css", "/static/brand.css", "/static/app.css", "/design-system/assets/gochato-logo.svg", "/static/vendor/htmx.min.js", "/static/images/tienda-en-marcha.png", "/static/images/preparar-productos.png"):
                    self.assertIn(asset, response.text)
                    self.assertEqual((await self.client.get(asset)).status_code, 200)

    async def test_role_switch_returns_only_fragment_and_works_without_js(self):
        fragment = await self.client.get("/styleguide/role?role=caro&lang=en")
        self.assertEqual(fragment.status_code, 200)
        self.assertIn('value="caro" aria-pressed="true"', fragment.text)
        self.assertNotIn("<!doctype", fragment.text)
        self.assertEqual(fragment.headers["hx-push-url"], "/styleguide?lang=en&role=caro#roles")
        self.assertIn('href="/styleguide?lang=es&amp;role=caro"', fragment.text)
        self.assertIn('hx-swap-oob="true"', fragment.text)
        full = await self.client.get("/styleguide?role=nicolas&lang=es")
        self.assertIn('value="nicolas" aria-pressed="true"', full.text)

    async def test_phase_four_health_landing_and_private_routes(self):
        self.assertEqual((await self.client.get("/health")).json(), {"status": "ok", "phase": 4, "read_only": False})
        self.assertIn("Inicia sesión", (await self.client.get("/")).text)
        self.assertEqual((await self.client.get("/signup")).status_code, 200)
        for url in ("/stores", "/records/state.md", "/data/users.json", "/chat", "/static/../app.py"):
            # Signed out: never served, either missing or sent to the login.
            self.assertIn((await self.client.get(url)).status_code, (303, 404))
        self.assertEqual((await self.client.post("/styleguide")).status_code, 405)

    async def test_language_and_role_inputs_are_validated(self):
        for query in ("lang=xx", "role=admin", "role=%3Cscript%3E"):
            self.assertEqual((await self.client.get("/styleguide?" + query)).status_code, 422)

    def test_extension_css_uses_only_existing_tokens_and_no_raw_dimensions(self):
        root = Path(__file__).resolve().parents[1]
        css = (root / "static/app.css").read_text()
        tokens = (root / "design-system/tokens.css").read_text()
        import re
        css_without_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertNotRegex(css_without_comments, r"#[0-9a-fA-F]{3,8}\b|\b\d+(?:\.\d+)?(?:px|rem|em|ms|s)\b")
        self.assertNotRegex(css_without_comments, r"(?:^|[;{])\s*--[\w-]+\s*:")
        for token in set(re.findall(r"var\((--gc-[\w-]+)\)", css)):
            self.assertIn(token + ":", tokens)


if __name__ == "__main__":
    unittest.main()
