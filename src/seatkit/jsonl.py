"""Append-only JSONL helpers.

Appends are O(1) and whole-line. Anything that rewrites a file does it through
`update`, which holds an advisory lock (`flock`) across the whole read → modify
→ write, so an append landing mid-operation cannot be dropped. Reads are
deliberately lock-free: a reader may miss an entry appended a millisecond ago,
which is cheaper than making every read contend.

The lock is advisory and POSIX-only. It protects seats on one machine, which is
what seatkit is for; two machines writing one store over a network filesystem
is out of scope.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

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


T = TypeVar("T")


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


def _write_atomic(path: Path, records: list[dict[str, Any]]) -> None:
    """Replace a file by rename. The caller must already hold its lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(encode(record))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def update(
    path: Path,
    change: Callable[[list[dict[str, Any]]], tuple[list[dict[str, Any]] | None, T]],
) -> T:
    """Read, modify and write a file while holding its lock.

    `change` receives the current records and returns `(new_records, value)`.
    Returning `None` for `new_records` leaves the file untouched. Everything the
    caller needs to do consistently with the rewrite — writing an archive file,
    for instance — belongs inside `change`, because that is the only window in
    which no append can interleave.
    """
    with _locked(path):
        records = list(read(path))
        new_records, value = change(records)
        if new_records is not None:
            _write_atomic(path, new_records)
    return value


def rewrite(path: Path, records: list[dict[str, Any]]) -> None:
    """Replace a file wholesale, under its lock.

    Only safe when the caller did not base `records` on a read of the same file;
    for read-modify-write use `update`.
    """
    with _locked(path):
        _write_atomic(path, records)


def size_kb(path: Path) -> float:
    return path.stat().st_size / 1024 if path.is_file() else 0.0
