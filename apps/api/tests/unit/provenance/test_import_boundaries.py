"""Module boundaries around provenance (architecture §3, ADR-018).

- ``provenance.models`` is a leaf: it imports nothing from Futverso but ``core.db``;
- provenance reads the catalog and matches only through their ``public`` facades;
- matches reads provenance only through ``provenance.public`` (the licence gate and the
  ``source_refs`` of the match API; ``matches.models`` imports
  ``provenance.models`` to register the referenced table);
- the catalog imports provenance only in ``catalog.models``, for the same reason.
"""

import ast
from pathlib import Path

import futverso.modules
import futverso.modules.provenance.models as provenance_models

MODULES_DIR = Path(futverso.modules.__file__).parent


def _futverso_imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.count(".") == 2 and node.module.startswith("futverso.modules."):
                # ``from futverso.modules.x import public``: record the submodule
                found.update(f"{node.module}.{alias.name}" for alias in node.names)
            else:
                found.add(node.module)
    return {name for name in found if name.startswith("futverso.")}


def _offending(module: str, other: str, allowed: dict[str, set[str]]) -> set[str]:
    """Imports of ``futverso.modules.<other>`` from ``<module>`` outside ``allowed``."""
    prefix = f"futverso.modules.{other}"
    offending: set[str] = set()
    for path in sorted((MODULES_DIR / module).glob("*.py")):
        for name in _futverso_imports(path):
            if not name.startswith(f"{prefix}."):
                continue
            if name not in allowed.get(path.name, set()) | allowed.get("*", set()):
                offending.add(f"{module}/{path.name}: {name}")
    return offending


def test_provenance_models_are_a_leaf() -> None:
    assert _futverso_imports(Path(provenance_models.__file__)) == {"futverso.core.db"}


def test_provenance_reads_other_modules_through_their_facades() -> None:
    catalog = {"*": {"futverso.modules.catalog.public"}}
    assert _offending("provenance", "catalog", catalog) == set()
    assert _offending("provenance", "matches", {"*": {"futverso.modules.matches.public"}}) == set()


def test_matches_reads_provenance_through_its_facade() -> None:
    allowed = {
        "models.py": {"futverso.modules.provenance.models"},
        "service.py": {"futverso.modules.provenance.public"},
        "queries.py": {"futverso.modules.provenance.public"},  # source_refs (ADR-025)
    }
    assert _offending("matches", "provenance", allowed) == set()


def test_catalog_imports_provenance_models_only_for_registration() -> None:
    allowed = {"models.py": {"futverso.modules.provenance.models"}}
    assert _offending("catalog", "provenance", allowed) == set()
