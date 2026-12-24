"""publish_release: revisions, projection, idempotency, knockout rules and as-of reads."""

import uuid
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.matches import repository
from futverso.modules.matches.errors import (
    InvalidLegError,
    InvalidScoreError,
    InvalidStatusTransitionError,
    MatchValidationError,
    MatchVersionConflictError,
    NotStageMemberError,
    SlotConflictError,
    UnknownReferenceError,
)
from futverso.modules.matches.models import (
    DatasetRelease,
    Match,
    MatchRevision,
    MatchStatus,
    ReleaseCause,
    TimePrecision,
)
from futverso.modules.matches.rules import MatchState, Score
from futverso.modules.matches.service import NewMatch, publish_release, revision_state
from tests.integration.matches.builders import (
    OBSERVED,
    POSTPONED,
    create_match,
    finished,
    make_cup_fixtures,
    make_league,
    publish,
    scheduled,
    update,
)

RESCHEDULED = MatchState(
    status=MatchStatus.SCHEDULED,
    time_precision=TimePrecision.DATE_ONLY,
    local_date=date(2031, 9, 3),
)


async def _count(session: AsyncSession, model: type[DatasetRelease] | type[MatchRevision]) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def _match(session: AsyncSession, match_id: uuid.UUID) -> Match:
    session.expire_all()
    match = await session.get(Match, match_id)
    assert match is not None
    return match


def _abandoned(*, counted: bool = False) -> MatchState:
    return MatchState(
        status=MatchStatus.ABANDONED, time_precision=TimePrecision.UNKNOWN,
        regular=Score(1, 1), counted=counted,
    )  # fmt: skip


async def test_postponed_match_keeps_every_revision(session: AsyncSession) -> None:
    league = await make_league(session)
    home, away = league.members[:2]
    match_id = await create_match(session, league.stage_id, home, away)

    for version, state in enumerate([POSTPONED, RESCHEDULED, finished(2, 1)], start=1):
        result = await publish(session, update(match_id, version, state))
        assert result.release is not None
        assert result.release.version == version + 1

    match = await _match(session, match_id)
    assert match.current_version == 4
    assert match.status == MatchStatus.FINISHED
    assert match.local_date == date(2031, 8, 8)
    revisions = (
        await session.scalars(
            select(MatchRevision)
            .where(MatchRevision.match_id == match_id)
            .order_by(MatchRevision.version)
        )
    ).all()
    assert [r.status for r in revisions] == ["scheduled", "postponed", "scheduled", "finished"]
    assert [r.dataset_version for r in revisions] == [1, 2, 3, 4]
    assert revisions[1].local_date is None
    assert revisions[2].time_precision == TimePrecision.DATE_ONLY
    assert revisions[-1].id == match.current_revision_id
    assert revision_state(revisions[-1]) == finished(2, 1)


async def test_republishing_the_same_state_is_a_no_op(session: AsyncSession) -> None:
    league = await make_league(session)
    home, away = league.members[:2]
    match_id = await create_match(session, league.stage_id, home, away, slot="rodada-1-jogo-1")

    same = await publish(session, update(match_id, 1, scheduled()))
    same_fixture = await publish(
        session,
        NewMatch(
            stage_id=league.stage_id, home_participation_id=home, away_participation_id=away,
            state=scheduled(), observed_at=OBSERVED.replace(hour=5), slot="rodada-1-jogo-1",
        ),
    )  # fmt: skip

    assert same.release is None
    assert same_fixture.release is None
    assert await _count(session, DatasetRelease) == 1
    assert await _count(session, MatchRevision) == 1
    with pytest.raises(SlotConflictError):
        await create_match(session, league.stage_id, away, home, slot="rodada-1-jogo-1")


async def test_stale_expected_version_conflicts(session: AsyncSession) -> None:
    league = await make_league(session)
    match_id = await create_match(session, league.stage_id, league.members[0], league.members[1])
    await publish(session, update(match_id, 1, POSTPONED))

    with pytest.raises(MatchVersionConflictError):
        await publish(session, update(match_id, 1, finished(1, 0)))
    assert (await _match(session, match_id)).current_version == 2


async def test_status_graph_and_corrections(session: AsyncSession) -> None:
    league = await make_league(session)
    match_id = await create_match(
        session, league.stage_id, league.members[0], league.members[1], finished(2, 1)
    )

    with pytest.raises(InvalidStatusTransitionError):
        await publish(session, update(match_id, 1, POSTPONED))
    with pytest.raises(InvalidStatusTransitionError):
        await publish(session, update(match_id, 1, finished(2, 2)))

    result = await publish(
        session, update(match_id, 1, finished(2, 2)), cause=ReleaseCause.CORRECTION
    )
    assert result.release is not None
    assert result.release.cause == ReleaseCause.CORRECTION
    assert (await _match(session, match_id)).current_version == 2


async def test_two_legged_tie_decided_on_penalties(session: AsyncSession) -> None:
    cup = await make_cup_fixtures(session)
    stage = cup.stages["quartas-de-final"].id
    home, away = cup.members["quartas-de-final"][:2]
    round_id = cup.rounds["quartas-de-final"]
    first = await create_match(
        session, stage, home, away, finished(0, 1), round_id=round_id, leg=1, slot="qf1-ida"
    )
    second = await create_match(
        session, stage, away, home, round_id=round_id, leg=2, slot="qf1-volta"
    )

    with pytest.raises(InvalidScoreError):  # only the last leg goes to extra time
        await publish(
            session,
            update(first, 1, finished(0, 1, extra=Score(0, 0), penalties=Score(4, 3))),
            cause=ReleaseCause.CORRECTION,
        )
    result = await publish(
        session, update(second, 1, finished(1, 0, extra=Score(0, 0), penalties=Score(4, 3)))
    )

    assert result.release is not None
    match = await _match(session, second)
    revision = await session.get(MatchRevision, match.current_revision_id)
    assert revision is not None
    assert (revision.home_goals, revision.away_goals) == (1, 0)
    assert (revision.home_extra_time_goals, revision.away_extra_time_goals) == (0, 0)
    assert (revision.home_penalties, revision.away_penalties) == (4, 3)


async def test_one_leg_final_and_its_rules(session: AsyncSession) -> None:
    cup = await make_cup_fixtures(session)
    stage = cup.stages["final"].id
    home, away = cup.members["final"]
    outsider = cup.members["quartas-de-final"][1]

    with pytest.raises(NotStageMemberError):
        await create_match(session, stage, home, outsider)
    with pytest.raises(InvalidLegError):
        await create_match(session, stage, home, away, leg=2)
    with pytest.raises(InvalidScoreError):  # extra time needs a level score
        await create_match(session, stage, home, away, finished(2, 1, extra=Score(0, 0)))
    with pytest.raises(MatchValidationError):  # a finished shoot-out has a winner (CHECK)
        await create_match(
            session, stage, home, away, finished(1, 1, extra=Score(0, 0), penalties=Score(4, 4))
        )

    match_id = await create_match(
        session, stage, home, away, finished(1, 1, extra=Score(0, 0), penalties=Score(5, 4)),
        round_id=cup.rounds["final"], slot="final",
    )  # fmt: skip
    assert (await _match(session, match_id)).status == MatchStatus.FINISHED
    assert await _count(session, DatasetRelease) == 1  # rejected releases left nothing behind


async def test_awarded_and_abandoned_matches(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    awarded = await create_match(session, league.stage_id, a, b)
    abandoned = await create_match(session, league.stage_id, c, d)
    walkover = MatchState(
        status=MatchStatus.AWARDED, time_precision=TimePrecision.UNKNOWN,
        regular=Score(3, 0), counted=True, note="W.O. fictício",
    )  # fmt: skip

    await publish(session, update(awarded, 1, walkover), update(abandoned, 1, _abandoned()))

    assert (await _match(session, awarded)).status == MatchStatus.AWARDED
    assert (await _match(session, abandoned)).status == MatchStatus.ABANDONED
    assert await _count(session, DatasetRelease) == 3  # two creations, one shared release
    with pytest.raises(MatchValidationError):  # an abandoned match never counts (CHECK)
        await publish(session, update(abandoned, 2, _abandoned(counted=True)))
    unscored = MatchState(
        status=MatchStatus.AWARDED, time_precision=TimePrecision.UNKNOWN, counted=True
    )
    with pytest.raises(MatchValidationError):  # awarded counts only with a score (CHECK)
        await create_match(session, league.stage_id, b, a, unscored)


async def test_a_release_is_all_or_nothing(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    first = await create_match(session, league.stage_id, a, b)
    second = await create_match(session, league.stage_id, c, d)

    with pytest.raises(MatchVersionConflictError):
        await publish(session, update(first, 1, POSTPONED), update(second, 7, POSTPONED))
    with pytest.raises(MatchValidationError):
        await publish(session, update(first, 1, POSTPONED), update(first, 1, RESCHEDULED))

    assert await _count(session, DatasetRelease) == 2
    assert (await _match(session, first)).current_version == 1


async def test_unknown_references(session: AsyncSession) -> None:
    league = await make_league(session)
    with pytest.raises(UnknownReferenceError):
        await create_match(session, uuid.uuid4(), league.members[0], league.members[1])
    with pytest.raises(UnknownReferenceError):
        await publish(session, update(uuid.uuid4(), 1, POSTPONED))
    cup = await make_cup_fixtures(session)
    with pytest.raises(UnknownReferenceError):  # a round of another stage
        await create_match(
            session,
            league.stage_id,
            league.members[0],
            league.members[1],
            round_id=cup.rounds["final"],
        )


async def test_stage_revisions_as_of(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    first = await create_match(session, league.stage_id, a, b)  # release 1
    await publish(session, update(first, 1, finished(1, 0)))  # release 2
    second = await create_match(session, league.stage_id, c, d)  # release 3
    await publish(session, update(first, 2, finished(1, 1)), cause=ReleaseCause.CORRECTION)  # 4

    snapshots: dict[int, dict[uuid.UUID, tuple[str, int | None]]] = {}
    for version in range(5):
        rows = await repository.stage_revisions_as_of(session, league.stage_id, version)
        snapshots[version] = {row.match_id: (row.status, row.away_goals) for row in rows}

    assert snapshots[0] == {}
    assert snapshots[1] == {first: ("scheduled", None)}
    assert snapshots[2] == {first: ("finished", 0)}
    assert snapshots[3] == {first: ("finished", 0), second: ("scheduled", None)}
    assert snapshots[4] == {first: ("finished", 1), second: ("scheduled", None)}


async def test_release_metadata_is_validated(session: AsyncSession) -> None:
    league = await make_league(session)
    match_id = await create_match(session, league.stage_id, league.members[0], league.members[1])
    change = update(match_id, 1, POSTPONED)

    with pytest.raises(MatchValidationError):  # created_by format (CHECK)
        await publish_release(
            session, cause=ReleaseCause.MANUAL, created_by="Not A Slug", changes=[change]
        )
    with pytest.raises(MatchValidationError):  # over 500 characters (DataError)
        await publish_release(
            session, cause=ReleaseCause.MANUAL, created_by="test:matches", changes=[change],
            note="x" * 501,
        )  # fmt: skip
    assert await _count(session, DatasetRelease) == 1


async def test_ingestion_slots_are_reserved_for_ingestion(session: AsyncSession) -> None:
    """ADR-024: an ``ing-`` slot is created only by an ingestion release."""
    league = await make_league(session)
    with pytest.raises(MatchValidationError, match="reserved"):
        await create_match(
            session, league.stage_id, league.members[0], league.members[1], slot="ing-manual"
        )
    assert await _count(session, DatasetRelease) == 0
