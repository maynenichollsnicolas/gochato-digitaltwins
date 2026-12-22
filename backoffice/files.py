"""Lossless, explicit file access for the local back office.

Reading never creates a file. Edits stay in memory until ``table.write()``.
Only the exact header selects a table, so the archived v1 state is untouched.
No caller of this module is wired to a web route in phase 0.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import tempfile

VENTURE_ROOT = Path(__file__).resolve().parent.parent
STATE_COLUMNS = ("item", "job", "status", "since", "result", "decision")
OUTBOX_COLUMNS = ("when", "to", "store", "kind", "subject", "body", "status")


class TableFormatError(ValueError):
    """The file does not contain exactly one unambiguous expected table."""


class ConcurrentEditError(RuntimeError):
    """An agent or person changed the file after this snapshot was read."""


def _line_body(line: bytes) -> bytes:
    return line.removesuffix(b"\n").removesuffix(b"\r")


def _ranges(line: bytes) -> list[tuple[int, int]]:
    """Cell byte spans, excluding optional outside pipes and line endings."""
    body = _line_body(line)
    pipes = []
    escaped = False
    for i, char in enumerate(body):
        if char == ord("|") and not escaped:
            pipes.append(i)
        escaped = not escaped if char == ord("\\") else False
    if not pipes:
        return []
    bounds = [-1, *pipes, len(body)]
    spans = [(a + 1, b) for a, b in zip(bounds, bounds[1:])]
    if not body[:pipes[0]].removeprefix(b"\xef\xbb\xbf").strip():
        spans.pop(0)
    if not body[pipes[-1] + 1:].strip():
        spans.pop()
    return spans


def _decode(raw: bytes) -> str:
    value = raw.decode("utf-8").strip()
    return re.sub(r"\\([\\|])", r"\1", value)


def _encode(value: str) -> bytes:
    if not isinstance(value, str) or any(c in value for c in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029\x00"):
        raise ValueError("Cells must be strings without newlines or NUL bytes.")
    if value != value.strip():
        raise ValueError("Cell values cannot start or end with whitespace.")
    return value.replace("\\", "\\\\").replace("|", "\\|").encode("utf-8")


@dataclass(frozen=True)
class RecordRow(Mapping[str, str]):
    """A row handle from one snapshot, including its exact source bytes."""

    columns: tuple[str, ...]
    cells: tuple[str, ...]
    line_number: int
    raw: bytes

    def __getitem__(self, key: str) -> str:
        try:
            return self.cells[self.columns.index(key)]
        except ValueError:
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        return iter(self.columns)

    def __len__(self) -> int:
        return len(self.columns)


class RecordTable:
    """One v2 state or outbox table; all other file bytes are opaque."""

    def __init__(
        self, path: Path, columns: tuple[str, ...], data: bytes,
        *, original: bytes | None = None,
    ):
        self.path = path
        self.columns = columns
        self._data = data
        self._original = data if original is None else original
        self._lines = data.splitlines(keepends=True)
        candidates = []
        for i, line in enumerate(self._lines[:-1]):
            spans = _ranges(line)
            names = tuple(_decode(line[a:b]).lstrip("\ufeff") for a, b in spans)
            if names != columns:
                continue
            divider = self._lines[i + 1]
            divider_cells = [divider[a:b].strip() for a, b in _ranges(divider)]
            if len(divider_cells) == len(columns) and all(
                re.fullmatch(rb":?-{3,}:?", cell) for cell in divider_cells
            ):
                candidates.append(i)
        if len(candidates) != 1:
            raise TableFormatError(f"Expected one table with columns {columns}; found {len(candidates)}.")
        self._header = candidates[0]
        rows = []
        self._end = self._header + 2
        for i in range(self._end, len(self._lines)):
            line = self._lines[i]
            spans = _ranges(line)
            if not spans:
                break
            if len(spans) != len(columns):
                raise TableFormatError(f"Malformed row at line {i + 1}.")
            rows.append(RecordRow(columns, tuple(_decode(line[a:b]) for a, b in spans), i + 1, line))
            self._end = i + 1
        self.rows = tuple(rows)
        if columns == STATE_COLUMNS:
            items = [row["item"] for row in rows]
            if len(items) != len(set(items)):
                raise TableFormatError("Duplicate store items in the v2 state table.")

    def row_for(self, item: str) -> RecordRow:
        """Select a state row by slug. Outbox rows use their row handles."""
        if self.columns != STATE_COLUMNS:
            raise ValueError("Outbox rows have no unique store key; use table.rows.")
        for row in self.rows:
            if row["item"] == item:
                return row
        raise KeyError(item)

    def update(self, row: RecordRow, changes: Mapping[str, str]) -> RecordTable:
        """Return an edited snapshot, preserving even the target row's padding."""
        if row not in self.rows:
            raise ValueError("The row does not belong to this table snapshot.")
        unknown = set(changes) - set(self.columns)
        if unknown:
            raise KeyError(f"Unknown columns: {sorted(unknown)}")
        edits = []
        for name, value in changes.items():
            encoded = _encode(value)
            if row[name] == value:
                continue
            start, end = _ranges(row.raw)[self.columns.index(name)]
            cell = row.raw[start:end]
            if not cell.strip(b" \t"):
                prefix, suffix = cell[:len(cell) // 2], cell[len(cell) // 2:]
            else:
                prefix = cell[:len(cell) - len(cell.lstrip(b" \t"))]
                suffix = cell[len(cell.rstrip(b" \t")):]
            edits.append((start, end, prefix + encoded + suffix))
        line = row.raw
        for start, end, value in sorted(edits, reverse=True):
            line = line[:start] + value + line[end:]
        lines = self._lines.copy()
        lines[row.line_number - 1] = line
        return RecordTable(self.path, self.columns, b"".join(lines), original=self._original)

    def append(self, values: Mapping[str, str]) -> RecordTable:
        """Append in table order without moving or normalizing surrounding text."""
        if set(values) != set(self.columns):
            raise ValueError("An appended row must supply exactly the table's columns.")
        if not self._lines[self._end - 1].endswith(b"\n"):
            raise TableFormatError("Cannot append without changing the preceding unterminated line.")
        eol = b"\r\n" if self._lines[self._header + 1].endswith(b"\r\n") else b"\n"
        line = b"| " + b" | ".join(_encode(values[c]) for c in self.columns) + b" |" + eol
        lines = self._lines.copy()
        lines.insert(self._end, line)
        return RecordTable(self.path, self.columns, b"".join(lines), original=self._original)

    def to_bytes(self) -> bytes:
        return self._data

    def write(self) -> None:
        """Optimistic conflict check, then same-directory atomic replacement.

        A no-op does not even change mtime. This is not a transaction with
        independent agents; future orchestration must serialize per-store runs.
        """
        if self.path.is_symlink():
            raise ValueError("Refusing to replace a symlink.")
        if self.path.read_bytes() != self._original:
            raise ConcurrentEditError("The file changed; re-read it before writing.")
        if self._data == self._original:
            return
        mode = stat.S_IMODE(self.path.stat().st_mode)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=f".{self.path.name}.", delete=False) as temp:
                temp_path = Path(temp.name)
                os.chmod(temp_path, mode)
                temp.write(self._data)
                temp.flush()
                os.fsync(temp.fileno())
            if self.path.read_bytes() != self._original:
                raise ConcurrentEditError("The file changed during the write; re-read it.")
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        self._original = self._data


def read_state(path: Path | str = VENTURE_ROOT / "records/state.md") -> RecordTable:
    path = Path(path)
    return RecordTable(path, STATE_COLUMNS, path.read_bytes())


def read_outbox(path: Path | str = VENTURE_ROOT / "records/outbox.md") -> RecordTable:
    path = Path(path)
    return RecordTable(path, OUTBOX_COLUMNS, path.read_bytes())


@dataclass(frozen=True)
class StoreEntry:
    relative_path: str
    is_dir: bool
    size_bytes: int | None


def list_store(slug: str, stores_root: Path | str = VENTURE_ROOT / "stores") -> tuple[StoreEntry, ...]:
    """List a store recursively as metadata only, never following symlinks."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError("Invalid store slug.")
    root = Path(stores_root).resolve()
    folder = root / slug
    if folder.is_symlink() or not folder.resolve().is_relative_to(root):
        raise ValueError("Store folders cannot be symlinks or leave stores_root.")
    if not folder.is_dir():
        raise FileNotFoundError(folder)
    entries = []
    for base, dirs, files in os.walk(folder, followlinks=False):
        for name in sorted(dirs + files):
            path = Path(base) / name
            if path.is_symlink():
                raise ValueError("Store contents cannot include symlinks.")
            is_dir = path.is_dir()
            entries.append(StoreEntry(path.relative_to(folder).as_posix(), is_dir, None if is_dir else path.stat().st_size))
    return tuple(sorted(entries, key=lambda entry: entry.relative_path))
