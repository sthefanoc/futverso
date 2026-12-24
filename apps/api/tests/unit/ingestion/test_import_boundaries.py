"""Module boundaries around ingestion (architecture §3, ADR-022).

- ingestion reads provenance through ``public``, writes through ``service`` and imports
  ``provenance.models`` only in ``models.py`` (foreign-key registration);
- ingestion imports ``matches.models`` only for the status and precision enums;
- ingestion never imports the catalog, and no module imports ingestion.
"""

from tests.unit.provenance.test_import_boundaries import MODULES_DIR, _offending  # pyright: ignore[reportPrivateUsage]


def test_ingestion_uses_the_provenance_facade_and_service() -> None:
    allowed = {
        "*": {
            "futverso.modules.provenance.public",
            "futverso.modules.provenance.service",
            "futverso.modules.provenance.errors",
        },
        "models.py": {"futverso.modules.provenance.models"},
    }
    assert _offending("ingestion", "provenance", allowed) == set()


def test_ingestion_imports_only_match_enums_and_no_catalog() -> None:
    allowed = {
        "contract.py": {"futverso.modules.matches.models"},
        "synthetic_csv.py": {"futverso.modules.matches.models"},
    }
    assert _offending("ingestion", "matches", allowed) == set()
    assert _offending("ingestion", "catalog", {}) == set()


def test_no_module_imports_ingestion() -> None:
    for path in MODULES_DIR.iterdir():
        if path.is_dir() and path.name not in {"ingestion", "__pycache__"}:
            assert _offending(path.name, "ingestion", {}) == set()
