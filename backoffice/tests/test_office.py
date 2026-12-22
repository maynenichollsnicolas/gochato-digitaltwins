import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from backoffice.app import create_app
from backoffice.files import RecordTable
from backoffice.readmodels import markdown, parse_document, Reader, review_deadline, Unavailable
from backoffice.tests.fixtures import make_fixture, page, put


def fingerprint(root):
    return {str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


class OfficeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.root = make_fixture(Path(self.temp.name))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.root)), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_roles_show_only_their_view_and_queue_uses_job_caro(self):
        control = await self.client.get("/office?role=nicolas")
        self.assertEqual(control.status_code, 200)
        self.assertIn("ADMIN_PRIVATE", control.text)
        self.assertIn("MAIL_PRIVATE", control.text)
        self.assertNotIn("legacy-private", control.text)
        queue = await self.client.get("/office?role=caro")
        self.assertIn("Tienda Nueva", queue.text)
        self.assertIn("2026-11-30 10:00 ET", queue.text)
        self.assertNotIn("ADMIN_PRIVATE", queue.text)
        self.assertNotIn("MAIL_PRIVATE", queue.text)
        self.assertNotIn("Entrega aprobada de prueba", queue.text)
        owner = await self.client.get("/office?role=owner&store=tienda-nueva")
        self.assertIn("Confirmado por ti", owner.text)
        self.assertNotIn("PLAN_PRIVATE_DRAFT", owner.text)
        self.assertNotIn("STRUCTURE_PRIVATE_UNTIL_APPROVED", owner.text)
        self.assertNotIn("CARO_PRIVATE_BRIEF", owner.text)
        self.assertNotIn("ADMIN_PRIVATE", owner.text)

    async def test_owner_page_is_rendered_as_html_with_status_and_source(self):
        r = await self.client.get("/office?role=owner&store=tienda-nueva&page=store-profile")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<table>", r.text)
        self.assertIn("stores/tienda-nueva/knowledge/store-profile.md", r.text)
        self.assertIn("Pendiente de la revisión de Caro", r.text)
        for name in ("caro-brief", "structure", "objectives", "required-roas", "plan", "../sources/form"):
            denied = await self.client.get("/office", params={"role":"owner","store":"tienda-nueva","page":name})
            self.assertEqual(denied.status_code, 404, name)

    async def test_approved_delivery_is_native_with_workbook_and_disabled_checklist(self):
        r = await self.client.get("/office?role=owner&store=tienda-lista")
        self.assertEqual(r.status_code, 200)
        self.assertIn("PLAN_APPROVED_CONTENT", r.text)
        self.assertIn('data-artifact="plan"', r.text)
        self.assertNotIn("<iframe", r.text)
        self.assertIn("Descargar Excel", r.text)
        self.assertIn('type="checkbox" disabled', r.text)
        self.assertIn('type="checkbox" disabled checked', r.text)
        self.assertNotIn("CARO_PRIVATE_BRIEF", r.text)
        plan = await self.client.get("/office/plan/tienda-lista")
        self.assertIn("HTML_PUBLICADO_LISTA", plan.text)
        self.assertIn("sandbox", plan.headers["content-security-policy"])
        self.assertIn("form-action 'none'", plan.headers["content-security-policy"])
        download = await self.client.get("/office/download/tienda-lista/worksheets-2026-11-25.xlsx")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, (self.root / "stores/tienda-lista/deliverables/worksheets-2026-11-25.xlsx").read_bytes())
        self.assertIn("attachment", download.headers["content-disposition"])

    async def test_new_plan_html_is_built_from_approved_content_without_saving(self):
        (self.root / "stores/tienda-lista/deliverables/plan-2026-11-25.html").unlink()
        before = fingerprint(self.root)
        r = await self.client.get("/office/plan/tienda-lista")
        self.assertEqual(r.status_code, 200)
        self.assertIn("PLAN_APPROVED_CONTENT", r.text)
        self.assertIn("<html", r.text)
        self.assertIn("/static/brand.css", r.text)
        self.assertNotIn("<script", r.text)
        self.assertEqual(before, fingerprint(self.root))

    async def test_approval_revocation_and_version_change_block_all_delivery_urls(self):
        current = self.root / "stores/tienda-lista/knowledge/plan.md"
        original = current.read_text()
        for text in (original.replace("status: approved", "status: draft"), original.replace("version: 1", "version: 2"), original.replace("activity: 2026-11-25-caro-review-1", "activity: 2026-11-25-caro-review-2")):
            current.write_text(text)
            for url in ("/office/plan/tienda-lista", "/office/download/tienda-lista/worksheets-2026-11-25.xlsx", "/office/download/tienda-lista/structure-2026-11-25.csv"):
                self.assertEqual((await self.client.get(url)).status_code, 404)

    async def test_missing_approval_cannot_be_bypassed_with_direct_urls(self):
        for url in ("/office/plan/tienda-nueva", "/office/download/tienda-nueva/plan-2026-11-25.html", "/office/download/tienda-lista/caro-brief.md", "/stores/tienda-nueva/sources/form-2026-11-25-onboarding.md", "/data/runs/run-fixture.jsonl"):
            self.assertEqual((await self.client.get(url)).status_code, 404, url)

    async def test_unknown_store_and_path_traversal_fail_without_traceback(self):
        for slug in ("../records", "/etc", "missing", "tienda-nueva/../../records"):
            r = await self.client.get("/office", params={"role":"owner","store":slug})
            self.assertEqual(r.status_code, 404)
        for url in ("/office/plan/not-a-store", "/office/download/tienda-lista/%2E%2E%2Findex.md", "/office?role=admin", "/office?lang=xx"):
            self.assertIn((await self.client.get(url)).status_code, (404,422))

    async def test_symlinked_sources_and_artifacts_are_not_served(self):
        target = self.root / "stores/tienda-lista/deliverables/worksheets-2026-11-25.xlsx"
        target.unlink()
        target.symlink_to(self.root / "records/state.md")
        self.assertEqual((await self.client.get("/office/download/tienda-lista/worksheets-2026-11-25.xlsx")).status_code, 404)
        put(self.root, "outside.md", "PRIVATE_OUTSIDE")
        (self.root / "stores/linked-store").symlink_to(self.root / "stores/tienda-nueva", target_is_directory=True)
        self.assertEqual((await self.client.get("/office?role=owner&store=linked-store")).status_code, 404)

    async def test_malformed_and_missing_records_render_honest_empty_states(self):
        (self.root / "records/state.md").write_text("bad table")
        r = await self.client.get("/office?role=nicolas")
        self.assertEqual(r.status_code, 200)
        self.assertIn("registros que no se pudieron leer", r.text)
        self.assertNotIn("ADMIN_PRIVATE", r.text)
        (self.root / "records/outbox.md").unlink()
        self.assertEqual((await self.client.get("/office?role=caro")).status_code, 200)

    async def test_new_store_without_pages_has_no_fabricated_progress(self):
        put(self.root, "stores/vacia/index.md", "---\ntitle: Tienda Vacía\nstore: vacia\nsimulated: yes\n---\n")
        r = await self.client.get("/office?role=owner&store=vacia")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('bo-stage--approved', r.text)
        self.assertIn("Tus páginas aparecerán al confirmarlas", r.text)
        self.assertIn("después de la aprobación de Caro", r.text)

    async def test_run_events_are_escaped_and_truncated_json_is_reported(self):
        put(self.root, "backoffice/data/runs/unsafe.jsonl", '{"type":"error","message":"<script>EVIL()</script>"}\nbroken\n')
        r = await self.client.get("/office?role=nicolas")
        self.assertIn("&lt;script&gt;EVIL()&lt;/script&gt;", r.text)
        self.assertNotIn("<script>EVIL()", r.text)
        self.assertIn("línea incompleta", r.text)

    async def test_completed_retry_is_not_reported_as_the_previous_failure(self):
        put(self.root, "backoffice/data/runs/retried.jsonl", '{"type":"turn.failed"}\n{"type":"turn.started"}\n{"type":"turn.completed"}\n')
        result = next(run for run in Reader(self.root).runs() if run["id"] == "retried")
        self.assertEqual(result["status"], "done")

    async def test_every_view_is_byte_preserving_and_mutations_are_rejected(self):
        before = fingerprint(self.root)
        with patch.object(RecordTable, "write", side_effect=AssertionError("No writes")), patch("subprocess.run", side_effect=AssertionError("No agent runs")), patch("smtplib.SMTP", side_effect=AssertionError("No email")):
            for role in ("owner","caro","nicolas"):
                for lang in ("es","en"):
                    r = await self.client.get("/office", params={"role":role,"lang":lang,"store":"tienda-lista"})
                    self.assertEqual(r.status_code, 200)
                    self.assertIn(f'<html lang="{lang}">', r.text)
                    self.assertEqual(r.headers["cache-control"], "no-store")
            for method in ("POST","PUT","PATCH","DELETE"):
                self.assertEqual((await self.client.request(method,"/office")).status_code,405)
            self.assertEqual((await self.client.get("/office/plan/tienda-lista")).status_code,200)
            self.assertEqual((await self.client.get("/office/download/tienda-lista/required-roas-2026-11-25.csv")).status_code,200)
        self.assertEqual(before, fingerprint(self.root))


class ProjectionTests(unittest.TestCase):
    def test_flat_header_retains_colons_and_rejects_duplicate_status(self):
        doc = parse_document("---\ntitle: Tienda: ejemplo\nstatus: approved\n---\nBody", "example", "fixture")
        self.assertEqual(doc.meta["title"], "Tienda: ejemplo")
        with self.assertRaises(Unavailable):
            parse_document("---\nstatus: approved\nstatus: draft\n---\nBody", "example", "fixture")

    def test_markdown_has_no_active_html_images_or_local_file_links(self):
        rendered = str(markdown('<script>alert(1)</script>\n\n![photo](https://example.invalid/private) [source](../../secret) [bad](javascript:alert(1))'))
        self.assertNotIn("<script",rendered)
        self.assertNotIn("<img",rendered)
        self.assertNotIn('href="../../secret"',rendered)
        self.assertNotIn('href="javascript:',rendered)

    def test_deadline_matches_three_weekdays_and_unknown_is_not_invented(self):
        self.assertEqual(review_deadline("2026-11-25 10:00 ET"),"2026-11-30 10:00 ET")
        self.assertEqual(review_deadline("no date"),"")


if __name__ == "__main__":
    unittest.main()
