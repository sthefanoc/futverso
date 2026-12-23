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
    InvalidGroupAssignmentError,
    MembershipConflictError,
    ParticipationConflictError,
    RoundNumberConflictError,
    RulesetCompetitionMismatchError,
    SeasonLabelConflictError,
    SeasonMismatchError,
    SequenceConflictError,
    SlugConflictError,
    UnknownReferenceError,
    VersionConflictError,
)
from futverso.modules.catalog.models import (
    Club,
    ClubAlias,
    Competition,
    CompetitionCategory,
    Participation,
    ParticipationStatus,
    Round,
    Ruleset,
    Season,
    SeasonStatus,
    Stage,
    StageMembership,
    StageType,
    Venue,
)
from futverso.modules.catalog.normalization import normalize_name
from futverso.modules.catalog.rules import parse_ruleset_config, ruleset_checksum
from futverso.modules.catalog.structure import StageInput, StructureIssue, check_structure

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
    "fk_club_alias_source_id_source": UnknownReferenceError("The source does not exist."),
    # Competition structure (02.2a).
    "uq_venue_slug": SlugConflictError("A venue with this slug already exists."),
    "uq_stage_season_id_slug": SlugConflictError("The season already has a stage with this slug."),
    "uq_stage_season_id_sequence": SequenceConflictError(
        "The season already has a stage with this sequence."
    ),
    "uq_round_stage_id_sequence": SequenceConflictError(
        "The stage already has a round with this sequence."
    ),
    "uq_round_stage_id_number": RoundNumberConflictError(
        "The stage already has a round with this number."
    ),
    "uq_participation_season_id_club_id": ParticipationConflictError(
        "The club is already registered in this season."
    ),
    "uq_stage_membership_stage_id_participation_id": MembershipConflictError(
        "The participation is already a member of this stage."
    ),
    "fk_stage_ruleset_id_competition_id_ruleset": RulesetCompetitionMismatchError(
        "The ruleset does not exist for this competition."
    ),
    "fk_stage_membership_participation_id_season_id_participation": SeasonMismatchError(
        "The participation does not belong to the season of the stage."
    ),
    "fk_participation_season_id_season": UnknownReferenceError("The season does not exist."),
    "fk_participation_club_id_club": UnknownReferenceError("The club does not exist."),
    "fk_stage_season_id_competition_id_season": UnknownReferenceError("The season does not exist."),
    "fk_stage_membership_stage_id_season_id_stage": UnknownReferenceError(
        "The stage does not exist."
    ),
    "fk_round_stage_id_stage": UnknownReferenceError("The stage does not exist."),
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
    source_id: uuid.UUID | None = None,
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
            source_id=source_id,
        ),
    )


# Competition structure (task 02.2a, ADR-017).


async def create_venue(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
    country_code: str,
    city: str | None = None,
    state_code: str | None = None,
) -> Venue:
    return await _commit(
        session,
        Venue(slug=slug, name=name, country_code=country_code, city=city, state_code=state_code),
    )


async def create_participation(
    session: AsyncSession,
    *,
    season_id: uuid.UUID,
    club_id: uuid.UUID,
    status: ParticipationStatus = ParticipationStatus.ACTIVE,
    left_on: date | None = None,
) -> Participation:
    _require(status != ParticipationStatus.ACTIVE or left_on is None)
    return await _commit(
        session,
        Participation(season_id=season_id, club_id=club_id, status=status, left_on=left_on),
    )


async def set_participation_status(
    session: AsyncSession,
    *,
    participation_id: uuid.UUID,
    status: ParticipationStatus,
    left_on: date | None = None,
) -> Participation:
    """Record that a club withdrew, was excluded or is active again.

    The only update path of the structure. Participations are never deleted: their
    memberships (and later their matches) stay.
    """
    _require(status != ParticipationStatus.ACTIVE or left_on is None)
    participation = await repository.get_participation(session, participation_id)
    if participation is None:
        raise UnknownReferenceError("The participation does not exist.")
    participation.status = status
    participation.left_on = left_on
    return await _commit(session, participation)


async def create_stage(
    session: AsyncSession,
    *,
    season_id: uuid.UUID,
    slug: str,
    name: str,
    type: StageType,
    sequence: int,
    ruleset_id: uuid.UUID | None = None,
) -> Stage:
    """Create a stage. ``ruleset_id=None`` inherits the season's ruleset.

    Raises:
        UnknownReferenceError: the season does not exist.
        RulesetCompetitionMismatchError: the override belongs to another competition.
    """
    season = await session.get(Season, season_id)
    if season is None:
        raise UnknownReferenceError("The season does not exist.")
    return await _commit(
        session,
        Stage(
            season_id=season_id,
            competition_id=season.competition_id,
            slug=slug,
            name=name,
            type=type,
            sequence=sequence,
            ruleset_id=ruleset_id,
        ),
    )


async def add_stage_member(
    session: AsyncSession,
    *,
    stage_id: uuid.UUID,
    participation_id: uuid.UUID,
    group_code: str | None = None,
) -> StageMembership:
    """Add a participation to a stage (in a group for group stages).

    Withdrawn or excluded participations may be members: history keeps clubs that played
    and then left.

    Raises:
        UnknownReferenceError: the stage or the participation does not exist.
        InvalidGroupAssignmentError: ``group_code`` missing on a group stage, or present on
            any other stage type.
        SeasonMismatchError: the participation belongs to another season (also enforced
            by a composite foreign key).
    """
    stage = await repository.get_stage(session, stage_id)
    if stage is None:
        raise UnknownReferenceError("The stage does not exist.")
    if (stage.type == StageType.GROUP) != (group_code is not None):
        raise InvalidGroupAssignmentError(
            "Group stage members need a group code; other stages take none."
        )
    if await repository.get_participation(session, participation_id) is None:
        raise UnknownReferenceError("The participation does not exist.")
    return await _commit(
        session,
        StageMembership(
            stage_id=stage_id,
            season_id=stage.season_id,
            participation_id=participation_id,
            group_code=group_code,
        ),
    )


async def create_round(
    session: AsyncSession,
    *,
    stage_id: uuid.UUID,
    sequence: int,
    label: str,
    number: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> Round:
    _require(start_date is None or end_date is None or start_date <= end_date)
    return await _commit(
        session,
        Round(
            stage_id=stage_id,
            sequence=sequence,
            label=label,
            number=number,
            start_date=start_date,
            end_date=end_date,
        ),
    )


async def check_season_structure(
    session: AsyncSession, season_id: uuid.UUID
) -> list[StructureIssue]:
    """Check a season's stages against their effective rulesets. Read-only; never commits.

    Raises:
        UnknownReferenceError: the season does not exist.
    """
    season = await repository.get_season(session, season_id)
    if season is None:
        raise UnknownReferenceError("The season does not exist.")
    stages = await repository.list_season_stages(session, season_id)
    members: dict[uuid.UUID, dict[str | None, int]] = {}
    for stage_id, group_code, count in await repository.count_stage_members(session, season_id):
        members.setdefault(stage_id, {})[group_code] = count
    season_config = parse_ruleset_config(season.ruleset.config)
    return check_structure(
        [
            StageInput(
                slug=stage.slug,
                type=StageType(stage.type),
                sequence=stage.sequence,
                config=(
                    season_config
                    if stage.ruleset_override is None
                    else parse_ruleset_config(stage.ruleset_override.config)
                ),
                members=members.get(stage.id, {}),
            )
            for stage in stages
        ]
    )
