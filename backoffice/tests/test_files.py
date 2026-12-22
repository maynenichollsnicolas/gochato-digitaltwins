from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backoffice.files import (
    ConcurrentEditError, OUTBOX_COLUMNS, STATE_COLUMNS, TableFormatError,
    list_store, read_outbox, read_state,
)


STATE = """# Estado de prueba · Nicolás

El archivo viejo se conserva, incluso con sus espacios.\x20\x20

| item | job | status | result | decision |
|---|---|---|---|---|
| tienda-antigua | me | done | archivo v1 | yes |

## v2 (from 2026-11-25)

| item | job | status | since | result | decision |
| :--- | --- | ---: | --- | --- | --- |
| prueba-uno | meta-setup | waiting | 2026-11-25 10:00 ET | fuente: a\\|b; una ñ |  |
| prueba-dos  |  caro\t| waiting | 2026-11-25 11:00 ET | review/plan.md: con acento | yes |
| prueba-tres | me | failed | 2026-11-25 12:00 ET | fallo de ejemplo | no |

## Notas posteriores

No normalizar estos espacios.\x20\x20
| otra | tabla |
|---|---|
| sin | tocar |
""".encode("utf-8")

OUTBOX = """# Cola de prueba

Texto inicial intacto.\x20\x20

| when | to | store | kind | subject | body | status |
|---|---|---|---|---|---|---|
| 2026-11-25 10:00 ET | owner | prueba-uno | plan-ready | Tu plan | Hola, aquí va un \\| literal. | queued |
| 2026-11-25 10:00 ET | owner | prueba-uno | plan-ready | Tu plan | Duplicado intencional: fila distinta. | queued |
| 2026-11-25 11:00 ET | caro | prueba-dos | caro-new-plan | Revisión | Un texto con ñ y \\`marca\\`. | sent |

## Después de la tabla
Esta línea no cambia.\x20\x20
""".encode("utf-8")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fixture(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def assert_other_lines_identical(self, before, after, line_number):
        left, right = before.splitlines(keepends=True), after.splitlines(keepends=True)
        self.assertEqual(len(left), len(right))
        for index, (old, new) in enumerate(zip(left, right), start=1):
            if index != line_number:
                self.assertEqual(old, new, f"Unrelated line {index} changed")

    def test_unedited_round_trip_is_byte_identical_and_preserves_mtime(self):
        for reader, data in ((read_state, STATE), (read_outbox, OUTBOX)):
            for eol in (b"\n", b"\r\n"):
                with self.subTest(reader=reader.__name__, eol=eol):
                    original = data.replace(b"\n", eol)
                    path = self.fixture("records.md", original)
                    timestamp = path.stat().st_mtime_ns
                    table = reader(path)
                    self.assertEqual(table.to_bytes(), original)
                    table.write()
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(path.stat().st_mtime_ns, timestamp)

    def test_state_forward_and_reverse_change_preserves_every_other_byte(self):
        for eol in (b"\n", b"\r\n"):
            with self.subTest(eol=eol):
                original = STATE.replace(b"\n", eol)
                path = self.fixture("state.md", original)
                state = read_state(path)
                self.assertEqual(len(state.rows), 3)  # v1 is not a fourth row
                row = state.row_for("prueba-dos")
                state.update(row, {"status": "running", "decision": "no"}).write()
                self.assert_other_lines_identical(original, path.read_bytes(), row.line_number)
                self.assertEqual(path.read_bytes(), original.replace(row.raw, row.raw.replace(b"waiting", b"running").replace(b"yes", b"no"), 1))
                reread = read_state(path)
                reread.update(reread.row_for("prueba-dos"), {"status": "waiting", "decision": "yes"}).write()
                self.assertEqual(path.read_bytes(), original)

    def test_outbox_duplicate_rows_are_selected_by_row_handle_not_store(self):
        path = self.fixture("outbox.md", OUTBOX)
        outbox = read_outbox(path)
        row = outbox.rows[1]
        outbox.update(row, {"status": "sent"}).write()
        self.assert_other_lines_identical(OUTBOX, path.read_bytes(), row.line_number)
        self.assertEqual(path.read_bytes(), OUTBOX.replace(row.raw, row.raw.replace(b"queued", b"sent"), 1))
        current = read_outbox(path)
        current.update(current.rows[1], {"status": "queued"}).write()
        self.assertEqual(path.read_bytes(), OUTBOX)

    def test_mixed_endings_bom_and_missing_final_newline_survive(self):
        original = b"\xef\xbb\xbf" + STATE.replace(b"\n", b"\r\n", 4).rstrip(b"\n")
        path = self.fixture("state.md", original)
        table = read_state(path)
        row = table.row_for("prueba-uno")
        table.update(row, {"status": "running"}).write()
        self.assert_other_lines_identical(original, path.read_bytes(), row.line_number)
        table = read_state(path)
        table.update(table.row_for("prueba-uno"), {"status": "waiting"}).write()
        self.assertEqual(path.read_bytes(), original)

    def test_changed_last_row_keeps_no_final_newline(self):
        original = STATE[:STATE.index(b"\n\n## Notas")].rstrip(b"\n")
        path = self.fixture("state.md", original)
        table = read_state(path)
        table.update(table.rows[-1], {"status": "done"}).write()
        self.assertFalse(path.read_bytes().endswith(b"\n"))
        self.assert_other_lines_identical(original, path.read_bytes(), table.rows[-1].line_number)

    def test_header_at_start_accepts_utf8_bom(self):
        data = b"\xef\xbb\xbf" + STATE[STATE.index(b"| item | job | status | since"):]
        path = self.fixture("state.md", data)
        self.assertEqual(len(read_state(path).rows), 3)

    def test_escaped_pipes_backslashes_and_unicode_round_trip(self):
        path = self.fixture("state.md", STATE)
        table = read_state(path)
        row = table.rows[0]
        self.assertIn("a|b", row["result"])
        value = r"Fuente Ñ | ruta C:\archivos\plan.md | dos barras \\"
        table.update(row, {"result": value}).write()
        reread = read_state(path)
        self.assertEqual(reread.rows[0]["result"], value)
        self.assert_other_lines_identical(STATE, path.read_bytes(), row.line_number)

    def test_noop_update_does_not_normalize_cell_escaping_or_padding(self):
        path = self.fixture("state.md", STATE)
        table = read_state(path)
        table.update(table.rows[0], dict(table.rows[0])).write()
        self.assertEqual(path.read_bytes(), STATE)

    def test_append_preserves_all_prior_rows_and_trailing_notes(self):
        for reader, data in ((read_state, STATE), (read_outbox, OUTBOX)):
            with self.subTest(reader=reader.__name__):
                path = self.fixture("table.md", data.replace(b"\n", b"\r\n"))
                original = path.read_bytes()
                table = reader(path)
                values = dict(table.rows[-1])
                values["item" if reader == read_state else "store"] = "prueba-nueva"
                table.append(values).write()
                current = reader(path)
                self.assertEqual(len(current.rows), len(table.rows) + 1)
                new_row = current.rows[-1]
                lines = path.read_bytes().splitlines(keepends=True)
                self.assertEqual(b"".join(lines[:new_row.line_number - 1] + lines[new_row.line_number:]), original)

    def test_empty_table_and_optional_outside_pipes(self):
        data = b"item | job | status | since | result | decision\n---|---|---|---|---|---\n\nTail\n"
        path = self.fixture("empty.md", data)
        table = read_state(path)
        self.assertEqual(table.rows, ())
        table.append(dict(zip(STATE_COLUMNS, ("prueba", "me", "waiting", "now", "", "")))).write()
        self.assertEqual(read_state(path).rows[0]["item"], "prueba")
        self.assertTrue(path.read_bytes().endswith(b"\n\nTail\n"))

    def test_invalid_edits_are_rejected_before_write(self):
        path = self.fixture("state.md", STATE)
        table = read_state(path)
        for value in ("a\nb", "a\rb", "a\x00b", "a\vb", " space", 42):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                table.update(table.rows[0], {"result": value})
        with self.assertRaises(KeyError):
            table.update(table.rows[0], {"unknown": "value"})
        with self.assertRaises(ValueError):
            table.append({"item": "incomplete"})
        with self.assertRaises(TableFormatError):
            table.append(dict(table.rows[0]))  # duplicate item
        self.assertEqual(path.read_bytes(), STATE)

    def test_missing_ambiguous_and_malformed_tables_are_rejected(self):
        v2_only = STATE[STATE.index(b"| item | job | status | since"):]
        for data in (b"nothing here", STATE + b"\n" + v2_only, STATE.replace(b"| prueba-tres |", b"| extra | prueba-tres |")):
            path = self.fixture("bad.md", data)
            with self.assertRaises(TableFormatError):
                read_state(path)

    def test_stale_snapshots_cannot_overwrite_external_changes(self):
        path = self.fixture("state.md", STATE)
        table = read_state(path)
        edited = table.update(table.rows[0], {"status": "running"})
        external = STATE + b"\nExternal note\n"
        path.write_bytes(external)
        with self.assertRaises(ConcurrentEditError):
            edited.write()
        self.assertEqual(path.read_bytes(), external)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_interrupted_atomic_replace_keeps_original_and_cleans_temp(self):
        path = self.fixture("state.md", STATE)
        table = read_state(path)
        edited = table.update(table.rows[0], {"status": "running"})
        with patch("backoffice.files.os.replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                edited.write()
        self.assertEqual(path.read_bytes(), STATE)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_permissions_survive_atomic_replace(self):
        path = self.fixture("state.md", STATE)
        path.chmod(0o640)
        table = read_state(path)
        table.update(table.rows[0], {"status": "running"}).write()
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_unterminated_table_can_be_updated_but_not_appended(self):
        data = STATE[:STATE.index(b"\n\n## Notas")].rstrip(b"\n")
        path = self.fixture("state.md", data)
        table = read_state(path)
        values = dict(table.rows[0], item="prueba-nueva")
        with self.assertRaises(TableFormatError):
            table.append(values)

    def test_symlink_record_write_is_refused(self):
        path = self.fixture("state.md", STATE)
        link = self.root / "link.md"
        link.symlink_to(path)
        table = read_state(link)
        with self.assertRaises(ValueError):
            table.update(table.rows[0], {"status": "running"}).write()
        self.assertEqual(path.read_bytes(), STATE)

    def test_store_listing_is_recursive_sorted_and_does_not_read_contents(self):
        folder = self.root / "stores/prueba"
        (folder / "sources").mkdir(parents=True)
        (folder / "index.md").write_text("Simulated", encoding="utf-8")
        (folder / "sources/form.md").write_text("Fixture", encoding="utf-8")
        with patch.object(Path, "read_bytes", side_effect=AssertionError("No content reads")):
            entries = list_store("prueba", self.root / "stores")
        self.assertEqual([e.relative_path for e in entries], ["index.md", "sources", "sources/form.md"])
        self.assertEqual([e.size_bytes for e in entries], [9, None, 7])

    def test_store_listing_rejects_traversal_missing_store_and_symlinks(self):
        stores = self.root / "stores"
        stores.mkdir()
        for slug in ("../outside", "/absolute", "with/slash", "_archive-a4", "", "a..b"):
            with self.subTest(slug=slug), self.assertRaises(ValueError):
                list_store(slug, stores)
        with self.assertRaises(FileNotFoundError):
            list_store("missing", stores)
        (stores / "linked").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            list_store("linked", stores)
        (stores / "prueba").mkdir()
        (stores / "prueba/source.md").symlink_to(self.fixture("outside.md", b"fixture"))
        with self.assertRaises(ValueError):
            list_store("prueba", stores)


if __name__ == "__main__":
    unittest.main()
