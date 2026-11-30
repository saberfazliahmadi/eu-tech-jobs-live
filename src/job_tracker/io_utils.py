"""Canonical, atomic, cross-platform file writers (UTF-8, LF, trailing newline)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def write_text(path: Path, text: str) -> None:
    """Atomically write ``text`` as UTF-8 with LF line endings and one trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(normalized.encode("utf-8"))
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def dumps_json(payload: Any, *, sort_keys: bool = False) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=sort_keys) + "\n"


def write_json(path: Path, payload: Any, *, sort_keys: bool = False) -> None:
    """Atomically write canonical JSON: UTF-8, LF, 2-space indent, trailing newline."""
    write_text(path, dumps_json(payload, sort_keys=sort_keys))


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
