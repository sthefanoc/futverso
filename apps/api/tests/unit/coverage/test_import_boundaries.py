"""Module boundaries around coverage (architecture §3, ADR-026).

- coverage reads every other module only through its ``public`` facade;
- no module imports coverage (the admin CLI does).
"""

from tests.unit.provenance.test_import_boundaries import MODULES_DIR, _offending  # pyright: ignore[reportPrivateUsage]

OTHERS = ("catalog", "matches", "provenance", "ingestion")


def test_coverage_reads_other_modules_through_their_facades() -> None:
    for other in OTHERS:
        allowed = {"*": {f"futverso.modules.{other}.public"}}
        assert _offending("coverage", other, allowed) == set()


def test_no_module_imports_coverage() -> None:
    for path in MODULES_DIR.iterdir():
        if path.is_dir() and path.name not in {"coverage", "__pycache__"}:
            assert _offending(path.name, "coverage", {}) == set()
