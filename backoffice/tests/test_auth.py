"""Login and lane boundaries: owner (/app), expert (/expert), admin (/admin)."""
from pathlib import Path
import re
import tempfile
import unittest

import httpx

from backoffice.app import create_app
from backoffice.runtime import Repository
from backoffice.tests.fixtures import make_fixture


class Quiet:
    def start(self): pass
    def close(self): pass
    def dispatch(self, *a, **k): pass
    def info(self): return {}
    def enable(self, *a, **k): pass


class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.root = make_fixture(Path(self.temp.name))
        (self.root / "backoffice/data/locks").mkdir(parents=True, exist_ok=True)
        repo = Repository(self.root)
        self.mine = repo.register({"name": "Ana", "email": "ana@example.test", "company": "Tienda Ana", "site": "@ana", "offering": "Velas", "language": "es", "simulated": "yes"})["slug"]
        self.other = repo.register({"name": "Bea", "email": "bea@example.test", "company": "Tienda Bea", "site": "@bea", "offering": "Tazas", "language": "es", "simulated": "yes"})["slug"]
        self.app = create_app(self.root, mailer=Quiet(), notifier=Quiet(), auth=True)
        self.password = re.search(r"Contraseña demo: `([^`]+)`", (self.root / "backoffice/data/demo-accounts.md").read_text())[1]
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.addCleanup(self.app.state.chat.close)

    async def login(self, email, password=None):
        return await self.client.post("/login", data={"email": email, "password": password or self.password})

    async def test_signed_out_requests_go_to_login(self):
        r = await self.client.get("/expert")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/?next="))
        self.assertEqual((await self.client.get(f"/api/chat/{self.mine}")).status_code, 401)
        self.assertIn("Inicia sesión", (await self.client.get("/")).text)

    async def test_wrong_password_is_rejected(self):
        r = await self.login("ana@example.test", "not-the-password")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Correo o contraseña incorrectos", r.text)
        self.assertNotIn("gochato-session", r.headers.get("set-cookie", ""))

    async def test_each_role_lands_in_its_lane(self):
        for email, home in (("ana@example.test", "/app"), ("expert@example.test", "/expert"), ("admin@example.test", "/admin")):
            with self.subTest(email=email):
                self.client.cookies.clear()
                r = await self.login(email)
                self.assertEqual(r.status_code, 303)
                self.assertEqual(r.headers["location"], home)

    async def test_owner_sees_only_own_stores(self):
        await self.login("ana@example.test")
        home = await self.client.get("/app")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Tienda Ana", home.text)
        self.assertNotIn("Tienda Bea", home.text)
        self.assertEqual((await self.client.get(f"/api/chat/{self.other}")).status_code, 403)
        self.assertEqual((await self.client.get(f"/api/chat/{self.mine}")).status_code, 200)
        self.assertEqual((await self.client.get("/expert")).headers["location"], "/app")
        self.assertEqual((await self.client.get("/office?role=nicolas")).headers["location"], "/app")
        self.assertEqual((await self.client.get(f"/office?role=owner&store={self.mine}")).headers["location"], f"/app/w/{self.mine}")

    async def test_expert_back_office_and_legacy_email_links(self):
        await self.login("expert@example.test")
        overview = await self.client.get("/expert")
        self.assertEqual(overview.status_code, 200)
        self.assertIn("Necesita tu atención", overview.text)
        reviews = await self.client.get("/expert/reviews")
        self.assertIn("Tienda Ana", reviews.text)
        self.assertIn("Tienda Bea", reviews.text)
        waiting = await self.client.get(f"/expert/reviews/{self.mine}")
        self.assertIn("Aún no hay un plan para revisar", waiting.text)
        self.assertEqual((await self.client.get(f"/office?role=caro&store={self.mine}")).headers["location"], f"/expert/reviews/{self.mine}")
        self.assertEqual((await self.client.get(f"/app/w/{self.mine}")).headers["location"], "/expert")
        self.assertEqual((await self.client.get(f"/api/chat/{self.mine}")).status_code, 403)

    async def test_signup_creates_an_owner_account(self):
        page = await self.client.get("/signup")
        csrf = re.search(r'name="_csrf" value="([^"]+)"', page.text)[1]
        short = await self.client.post("/signup", data={"_csrf": csrf, "name": "Cata", "email": "cata@example.test", "password": "short", "password2": "short", "company": "Tienda Cata", "site": "@cata", "offering": "Jabones", "language": "es"})
        self.assertEqual(short.status_code, 422)
        self.assertFalse((self.root / "stores/tienda-cata").exists())
        r = await self.client.post("/signup", data={"_csrf": csrf, "name": "Cata", "email": "cata@example.test", "password": "una-clave-larga", "password2": "una-clave-larga", "company": "Tienda Cata", "site": "@cata", "offering": "Jabones", "language": "es"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/app/twins?store=tienda-cata")
        twins = await self.client.get(r.headers["location"])
        self.assertIn("Tienda Cata", twins.text)
        self.client.cookies.clear()
        self.assertEqual((await self.login("cata@example.test", "una-clave-larga")).headers["location"], "/app")
        stored = (self.root / "backoffice/data/accounts.json").read_text()
        self.assertNotIn("una-clave-larga", stored)


if __name__ == "__main__":
    unittest.main()
