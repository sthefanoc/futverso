"""Catalog write services: the entry points for the future admin CLI and ingestion.

None of them is exposed over HTTP (the public API is read-only). Each function commits
its own transaction and rolls back on failure (a rollback expires every object loaded in
the session, as usual in SQLAlchemy). Database constraint violations become
domain errors with fixed details, raised ``from None`` so no PostgreSQL message (which
may quote input) reaches logs or clients.
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from typing import Any

from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import AppError
from futverso.modules.catalog import repository
from futverso.modules.catalog.errors import (
    AliasConflictError,
    CatalogValidationError,
    RulesetCompetitionMismatchError,
    SeasonLabelConflictError,
    SlugConflictError,
    UnknownReferenceError,
    VersionConflictError,
)
from futverso.modules.catalog.models import (
    Club,
    ClubAlias,
    Competition,
    CompetitionCategory,
    Ruleset,
    Season,
    SeasonStatus,
)
from futverso.modules.catalog.normalization import normalize_name
from futverso.modules.catalog.rules import parse_ruleset_config, ruleset_checksum

_INVALID = "The catalog data does not satisfy the catalog rules."

_CONSTRAINT_ERRORS: dict[str, AppError] = {
    "uq_competition_slug": SlugConflictError("A competition with this slug already exists."),
    "uq_club_slug": SlugConflictError("A club with this slug already exists."),
    "uq_ruleset_competition_id_version": VersionConflictError(
        "This ruleset version already exists with a different configuration."
    ),
    "uq_season_competition_id_label": SeasonLabelConflictError(
        "The competition already has a season with this label."
    ),
    "uq_club_alias_club_id_normalized_name_valid_from": AliasConflictError(
        "The club already has this alias with the same start date."
    ),
    "fk_season_ruleset_id_competition_id_ruleset": RulesetCompetitionMismatchError(
        "The ruleset does not exist for this competition."
    ),
    "fk_ruleset_competition_id_competition": UnknownReferenceError(
        "The competition does not exist."
    ),
    "fk_season_competition_id_competition": UnknownReferenceError(
        "The competition does not exist."
    ),
    "fk_club_alias_club_id_club": UnknownReferenceError("The club does not exist."),
}


def _domain_error(exc: IntegrityError) -> AppError | None:
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint in _CONSTRAINT_ERRORS:
        known = _CONSTRAINT_ERRORS[constraint]
        return type(known)(known.detail)
    if isinstance(constraint, str) and constraint.startswith("ck_"):
        return CatalogValidationError(_INVALID)
    return None


async def _commit[T](session: AsyncSession, row: T) -> T:
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        error = _domain_error(exc)
        if error is None:
            raise
        raise error from None
    except DataError:
        # For example a value longer than its column; the message may quote the input.
        await session.rollback()
        raise CatalogValidationError(_INVALID) from None
    return row


def _require(condition: bool) -> None:
    if not condition:
        raise CatalogValidationError(_INVALID)


async def create_competition(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
    country_code: str,
    category: CompetitionCategory,
    level: int | None = None,
) -> Competition:
    return await _commit(
        session,
        Competition(
            slug=slug, name=name, country_code=country_code, category=category, level=level
        ),
    )


async def register_ruleset(
    session: AsyncSession,
    *,
    competition_id: uuid.UUID,
    version: str,
    config: Mapping[str, Any],
    regulation_uri: str,
    effective_from: date,
) -> Ruleset:
    """Validate and store a ruleset.

    Idempotent: the same version with the same configuration, regulation URI and
    effective date returns the existing row.

    Raises:
        InvalidRulesetError: the configuration does not match ``RulesetConfigV1``.
        VersionConflictError: the version exists with a different configuration,
            regulation URI or effective date.
    """
    parsed = parse_ruleset_config(config)
    checksum = ruleset_checksum(parsed)

    async def existing() -> Ruleset | None:
        found = await repository.get_ruleset_by_version(session, competition_id, version)
        if found is not None and (
            found.checksum != checksum
            or found.regulation_uri != regulation_uri
            or found.effective_from != effective_from
        ):
            raise VersionConflictError(
                "This ruleset version already exists with a different configuration."
            )
        return found

    if (found := await existing()) is not None:
        return found
    row = Ruleset(
        competition_id=competition_id,
        version=version,
        config=parsed.model_dump(mode="json"),
        regulation_uri=regulation_uri,
        checksum=checksum,
        effective_from=effective_from,
    )
    return await _retry_on_version_race(session, row, existing)


async def _retry_on_version_race(
    session: AsyncSession, row: Ruleset, existing: Callable[[], Awaitable[Ruleset | None]]
) -> Ruleset:
    """A concurrent insert of the same version wins; return it if it is identical."""
    try:
        return await _commit(session, row)
    except VersionConflictError:
        if (found := await existing()) is not None:
            return found
        raise


async def create_season(
    session: AsyncSession,
    *,
    competition_id: uuid.UUID,
    label: str,
    ruleset_id: uuid.UUID,
    status: SeasonStatus,
    start_date: date | None = None,
    end_date: date | None = None,
) -> Season:
    _require(start_date is None or end_date is None or start_date <= end_date)
    return await _commit(
        session,
        Season(
            competition_id=competition_id,
            label=label,
            ruleset_id=ruleset_id,
            status=status,
            start_date=start_date,
            end_date=end_date,
        ),
    )


async def create_club(
    session: AsyncSession,
    *,
    slug: str,
    canonical_name: str,
    country_code: str,
    state_code: str | None = None,
    founded_date: date | None = None,
    active: bool = True,
) -> Club:
    return await _commit(
        session,
        Club(
            slug=slug,
            canonical_name=canonical_name,
            country_code=country_code,
            state_code=state_code,
            founded_date=founded_date,
            active=active,
        ),
    )


async def add_club_alias(
    session: AsyncSession,
    *,
    club_id: uuid.UUID,
    name: str,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> ClubAlias:
    _require(valid_from is None or valid_to is None or valid_from <= valid_to)
    try:
        normalized = normalize_name(name)
    except ValueError:
        raise CatalogValidationError(_INVALID) from None
    return await _commit(
        session,
        ClubAlias(
            club_id=club_id,
            name=name,
            normalized_name=normalized,
            valid_from=valid_from,
            valid_to=valid_to,
        ),
    )
