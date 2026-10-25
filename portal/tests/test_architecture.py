"""Executable boundary rules from ADR 0007."""

from __future__ import annotations

import ast
from pathlib import Path

DOMAIN = Path(__file__).parents[1] / "src" / "stafett" / "domain"
API_ADAPTER = Path(__file__).parents[1] / "src" / "stafett" / "adapters" / "api"
FORBIDDEN_DOMAIN_IMPORTS = (
    "stafett.adapters",
    # Installed transitively by pgqueuer; engine-side cron is adapter
    # territory and must not reach the domain (ADR 0007).
    "croniter",
    "fastapi",
    "httpx",
    "httpx2",
    "pgqueuer",
    "polar",
    "polar_sdk",
    "pydantic",
)


def test_domain_does_not_import_adapters_or_frameworks() -> None:
    violations: list[str] = []
    for path in DOMAIN.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                if module.startswith(FORBIDDEN_DOMAIN_IMPORTS):
                    violations.append(f"{path.relative_to(DOMAIN)} imports {module}")

    assert violations == []


def test_api_adapter_uses_input_ports_not_output_ports() -> None:
    violations: list[str] = []
    for path in API_ADAPTER.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if node.module.startswith("stafett.domain.jobs.ports.output"):
                violations.append(
                    f"{path.relative_to(API_ADAPTER)} imports {node.module}"
                )

    assert violations == []
