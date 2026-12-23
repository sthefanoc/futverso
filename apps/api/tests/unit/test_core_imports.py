"""``futverso.core`` is shared infrastructure: it never imports a domain module."""

import ast
from pathlib import Path

import futverso.core

CORE_DIR = Path(futverso.core.__file__).parent


def test_core_never_imports_the_modules() -> None:
    offending: set[str] = set()
    for path in sorted(CORE_DIR.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offending.update(
                f"{path.name}: {name}" for name in names if name.startswith("futverso.modules")
            )
    assert offending == set()
