"""Import rules that a reader of one diff would miss (ADR 0007)."""

from __future__ import annotations

import ast
from pathlib import Path

import stafett_worker.policy

IO_LIBRARIES = {"asyncpg", "fastapi", "httpx2", "pgqueuer", "pydantic", "uvicorn"}


def imported_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            roots.add(node.module.split(".")[0])
    return roots


def test_the_delivery_policy_imports_no_io_library() -> None:
    assert stafett_worker.policy.__file__ is not None
    path = Path(stafett_worker.policy.__file__)

    assert imported_roots(path) & IO_LIBRARIES == set()
    # Nor anything of ours that does I/O: the policy is the leaf.
    assert {"stafett_worker"} & imported_roots(path) == set()
