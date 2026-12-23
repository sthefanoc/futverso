from sqlalchemy import DateTime

import futverso.modules.catalog.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base

CATALOG_TABLES = {"competition", "ruleset", "season", "club", "club_alias"}
POSTGRES_MAX_IDENTIFIER = 63


def test_catalog_models_register_the_catalog_tables() -> None:
    assert set(Base.metadata.tables) == CATALOG_TABLES


def test_constraint_and_index_names_are_unique_and_short() -> None:
    names: list[str] = []
    for table in Base.metadata.tables.values():
        names.extend(str(constraint.name) for constraint in table.constraints)
        names.extend(str(index.name) for index in table.indexes)
    assert all(name and name != "None" for name in names)
    assert len(names) == len(set(names))
    assert max(len(name) for name in names) <= POSTGRES_MAX_IDENTIFIER


def test_every_datetime_column_is_timezone_aware() -> None:
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, DateTime):
                assert column.type.timezone, f"{table.name}.{column.name}"


def test_timestamps_except_on_immutable_ruleset() -> None:
    for name, table in Base.metadata.tables.items():
        assert "created_at" in table.columns, name
        assert ("updated_at" in table.columns) == (name != "ruleset"), name
