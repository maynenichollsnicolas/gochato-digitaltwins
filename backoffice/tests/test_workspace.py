from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from backoffice.app import create_app
from backoffice.files import RecordTable
from backoffice.tests.fixtures import make_fixture, put
from backoffice.tests.test_office import fingerprint
from backoffice.workspace import sections


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.root = make_fixture(Path(self.temp.name))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.root)), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_demo_is_separate_from_all_store_data_in_both_roles_and_languages(self):
        with patch("backoffice.app.Reader", side_effect=AssertionError("Demo cannot read a store")):
            for role in ("owner", "caro"):
                for lang in ("es", "en"):
                    r = await self.client.get("/workspace", params={"role": role, "lang": lang})
                    self.assertEqual(r.status_code, 200)
                    self.assertIn(f'<html lang="{lang}">', r.text)
                    self.assertIn('data-demo="true"', r.text)
                    self.assertIn("Luma", r.text)
                    for private in ("Tienda Lista", "PLAN_APPROVED_CONTENT", "CARO_PRIVATE_BRIEF", "ADMIN_PRIVATE"):
                        self.assertNotIn(private, r.text)
                    self.assertNotIn("<iframe", r.text)

    async def test_expert_can_read_only_the_case_in_the_review_queue(self):
        r = await self.client.get("/office?role=caro&store=tienda-lista")
        self.assertIn("PLAN_PRIVATE_DRAFT", r.text)
        self.assertIn("CARO_PRIVATE_BRIEF", r.text)
        self.assertNotIn("PLAN_APPROVED_CONTENT", r.text)
        self.assertIn('data-demo="false"', r.text)
        self.assertNotIn('data-action="confirm-approval"', r.text)
        owner = await self.client.get("/office?role=owner&store=tienda-nueva")
        self.assertNotIn("PLAN_PRIVATE_DRAFT", owner.text)
        self.assertNotIn("CARO_PRIVATE_BRIEF", owner.text)

    async def test_artifact_deep_links_cannot_bypass_owner_approval(self):
        for artifact in ("plan", "structure", "caro-brief"):
            r = await self.client.get("/office", params={"role": "owner", "store": "tienda-nueva", "artifact": artifact})
            self.assertEqual(r.status_code, 404)
        approved = await self.client.get("/office?role=owner&store=tienda-lista&artifact=plan")
        self.assertEqual(approved.status_code, 200)
        self.assertIn('data-initial="plan"', approved.text)
        current = self.root / "stores/tienda-lista/knowledge/plan.md"
        current.write_text(current.read_text().replace("status: approved", "status: draft"))
        self.assertEqual((await self.client.get("/office?role=owner&store=tienda-lista&artifact=plan")).status_code, 404)

    async def test_unknown_demo_artifact_and_invalid_roles_fail(self):
        for url, code in (("/workspace?artifact=missing", 404), ("/workspace?artifact=../sources", 404), ("/workspace?role=admin", 422), ("/workspace?lang=xx", 422)):
            self.assertEqual((await self.client.get(url)).status_code, code)

    async def test_reading_or_simulation_cannot_mutate_files_run_agents_or_send_mail(self):
        before = fingerprint(self.root)
        with patch.object(RecordTable, "write", side_effect=AssertionError("No writes")), patch("subprocess.run", side_effect=AssertionError("No agent")), patch("smtplib.SMTP", side_effect=AssertionError("No mail")):
            for role in ("owner", "caro"):
                self.assertEqual((await self.client.get("/workspace", params={"role": role})).status_code, 200)
                for method in ("POST", "PUT", "PATCH", "DELETE"):
                    self.assertEqual((await self.client.request(method, "/workspace", params={"role": role})).status_code, 405)
            self.assertEqual((await self.client.get("/static/workspace.js")).status_code, 200)
        self.assertEqual(before, fingerprint(self.root))

    async def test_store_markdown_is_escaped_in_the_native_artifact_panel(self):
        path = "stores/tienda-lista/deliverables/plan-2026-11-25.md"
        original = (self.root / path).read_text()
        put(self.root, path, original + '\n<script>PRIVATE_EXECUTION()</script>\n\n![bad](https://example.invalid/tracker)\n')
        r = await self.client.get("/office?role=owner&store=tienda-lista&artifact=plan")
        self.assertNotIn("<script>PRIVATE_EXECUTION", r.text)
        self.assertNotIn('src="https://example.invalid', r.text)
        self.assertIn("&lt;script&gt;PRIVATE_EXECUTION", r.text)

    def test_native_section_outline_does_not_split_heading_like_code(self):
        parts = sections("# Plan\n\nIntro\n\n## First\n\n```md\n## Not a heading\n```\n\n## Second\n\nBody")
        self.assertEqual([p["title"] for p in parts], ["", "First", "Second"])
        self.assertIn("## Not a heading", parts[1]["body"])


if __name__ == "__main__":
    unittest.main()
