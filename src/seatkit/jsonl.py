"""Append-only JSONL helpers.

Appends are O(1) and whole-line. Writers take an advisory lock (`flock`) so a
concurrent append cannot be lost by an `archive` that rewrites the same file.
The lock is advisory and POSIX-only: it protects seats on one machine, which is
where seatkit runs, not two machines sharing a network filesystem.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterator

try:  # POSIX only; on other platforms the lock degrades to a no-op.
    import fcntl
except ImportError:  # pragma: no cover - not exercised on Linux CI
    fcntl = None  # type: ignore[assignment]


def encode(record: dict[str, Any]) -> str:
    """The exact line this record occupies on disk, newline included."""
    return json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"


def record_bytes(record: dict[str, Any]) -> int:
    """On-disk size of one record in bytes, not characters.

    Measuring characters undercounts every non-ASCII entry, which would let a
    ledger stay over its byte budget right after archiving and archive again on
    the next append.
    """
    return len(encode(record).encode("utf-8"))


@contextlib.contextmanager
def _locked(path: Path):
    """Hold an exclusive advisory lock on a sidecar file for `path`."""
    if fcntl is None:  # pragma: no cover
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # One open/append/close per entry, under the file's lock, so appends
    # interleave as whole lines and never race a rewrite.
    with _locked(path):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(encode(record))


def read(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: not valid JSON ({exc})") from exc
            if isinstance(record, dict):
                yield record


def rewrite(path: Path, records: list[dict[str, Any]]) -> None:
    """Replace a file atomically, under its lock. Used by archive, never by an agent."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                for record in records:
                    handle.write(encode(record))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def size_kb(path: Path) -> float:
    return path.stat().st_size / 1024 if path.is_file() else 0.0
