"""Module boundaries around ingestion (architecture §3, ADR-022).

- ingestion reads provenance through ``public``, writes through ``service`` and imports
  ``provenance.models`` only in ``models.py`` (foreign-key registration);
- ingestion reads matches through ``public`` (reconciliation, ADR-023) and imports
  ``matches.models`` only for its enums and, in ``models.py``, foreign-key registration;
  only ``publish.py`` writes, through ``matches.service.publish_release`` (ADR-008, ADR-024);
- ingestion reads the catalog only through ``public``;
- no module imports ingestion but coverage, through ``ingestion.public`` (ADR-026).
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


def test_ingestion_uses_the_matches_and_catalog_facades() -> None:
    enums = {"futverso.modules.matches.models"}
    allowed = {
        "*": {"futverso.modules.matches.public"},
        "contract.py": enums,
        "synthetic_csv.py": enums,
        "models.py": enums,
        "reconciliation.py": enums,
        "publish.py": {*enums, "futverso.modules.matches.service"},
    }
    assert _offending("ingestion", "matches", allowed) == set()
    assert _offending("ingestion", "catalog", {"*": {"futverso.modules.catalog.public"}}) == set()


def test_no_module_imports_ingestion_but_coverage_through_its_facade() -> None:
    facade = {"*": {"futverso.modules.ingestion.public"}}
    for path in MODULES_DIR.iterdir():
        if path.is_dir() and path.name not in {"ingestion", "__pycache__"}:
            allowed = facade if path.name == "coverage" else {}
            assert _offending(path.name, "ingestion", allowed) == set()
