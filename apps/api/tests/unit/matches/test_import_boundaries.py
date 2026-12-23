"""The matches module reads the catalog only through ``catalog.public`` (architecture §3).

``catalog.models`` is allowed for table registration (foreign keys reference catalog
tables by name) and for the shared ``StageType`` enum.
"""

import ast
from pathlib import Path

import futverso.modules.matches

ALLOWED = {"futverso.modules.catalog.public", "futverso.modules.catalog.models"}
MATCHES_DIR = Path(futverso.modules.matches.__file__).parent


def _catalog_imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {name for name in found if name.startswith("futverso.modules.catalog")}


def test_matches_imports_only_the_catalog_facade_and_models() -> None:
    files = sorted(MATCHES_DIR.glob("*.py"))
    assert files
    offending = {
        f"{path.name}: {name}"
        for path in files
        for name in _catalog_imports(path)
        if not any(name == allowed or name.startswith(f"{allowed}.") for allowed in ALLOWED)
        and name != "futverso.modules.catalog"
    }
    assert offending == set()
