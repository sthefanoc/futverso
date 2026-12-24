"""The demo plan is fictional, deterministic and structurally sound (no database)."""

from collections import Counter

import pytest

from futverso.modules.provenance.rules import is_fictional_url
from futverso.seed import plan
from futverso.seed.demo import RULESET_FILES, STEPS, load_rulesets
from futverso.seed.plan import CLUBS, Fixture, build_plan, double_round_robin, ranking


def test_the_plan_is_deterministic() -> None:
    assert build_plan() == build_plan()


@pytest.mark.parametrize(("clubs", "rounds"), [(20, 38), (24, 46)])
def test_double_round_robin(clubs: int, rounds: int) -> None:
    slugs = [spec.slug for spec in CLUBS[:clubs]]
    fixtures = double_round_robin(slugs, plan.date(2031, 4, 6))
    assert len(fixtures) == clubs * (clubs - 1)
    assert {fixture.round for fixture in fixtures} == set(range(1, rounds + 1))
    for number in range(1, rounds + 1):
        played = [club for f in fixtures if f.round == number for club in (f.home, f.away)]
        assert sorted(played) == sorted(slugs)  # everyone plays once per round
    pairs = Counter((f.home, f.away) for f in fixtures)
    assert set(pairs.values()) == {1}  # each ordered pair once: home and away
    assert len({f.slot for f in fixtures}) == len(fixtures)
    homes = Counter(f.home for f in fixtures)
    assert set(homes.values()) == {clubs - 1}


def test_round_robin_needs_an_even_number_of_clubs() -> None:
    with pytest.raises(ValueError, match="even"):
        double_round_robin(["a", "b", "c"], plan.date(2031, 1, 1))


def test_editions_and_playoff() -> None:
    demo = build_plan()
    assert len(demo.first.clubs) == 20
    assert len(demo.second.clubs) == 24
    assert len(demo.first.fixtures) == 380
    assert len(demo.second.fixtures) == 552
    assert set(demo.first.results) == {f.slot for f in demo.first.fixtures}
    # 16 clubs stay, 8 newcomers arrive; every club is known.
    assert len(set(demo.first.clubs) & set(demo.second.clubs)) == 16
    assert set(demo.first.clubs) | set(demo.second.clubs) == {spec.slug for spec in CLUBS}
    # Some fixtures are date-only.
    assert any(f.kickoff.at is None for f in demo.first.fixtures)
    assert all(
        f.kickoff.at is None or f.kickoff.at.date() == f.kickoff.on for f in demo.first.fixtures
    )
    # The playoff pits third against fourth over two legs, level on aggregate.
    third, fourth = ranking(demo.second.fixtures, demo.second.results)[2:4]
    first_leg, second_leg = demo.playoff
    assert (first_leg.home, first_leg.away, first_leg.leg) == (fourth, third, 1)
    assert (second_leg.home, second_leg.away, second_leg.leg) == (third, fourth, 2)
    ida, volta = demo.playoff_results["ida"], demo.playoff_results["volta"]
    assert ida.home + volta.away == ida.away + volta.home
    assert volta.penalties is not None
    assert volta.penalties[0] != volta.penalties[1]
    assert first_leg.kickoff.on > demo.second.end
    assert demo.second.results[plan.AWARDED_2032].awarded
    # 2033 is structure only: 20 clubs, 38 rounds, no fixtures (the feed brings them).
    assert (demo.third.label, len(demo.third.clubs), demo.third.fixtures) == ("2033", 20, ())
    assert demo.third.end > demo.third.start


def test_ranking_orders_by_points_difference_goals_then_slug() -> None:
    on = plan.kickoff(plan.date(2031, 1, 1), 19)
    fixtures = [Fixture("a", 1, "b", "a", on), Fixture("b", 1, "c", "d", on)]
    results = {"a": plan.Result(0, 2), "b": plan.Result(1, 1)}
    assert ranking(fixtures, results) == ["a", "c", "d", "b"]
    assert ranking(fixtures, results, {"a": -4}) == ["c", "d", "b", "a"]
    assert ranking(fixtures, {}) == ["a", "b", "c", "d"]


def test_everything_is_fictional() -> None:
    assert plan.COUNTRY == "ZZ"
    assert {spec.state_code for spec in CLUBS} <= {"AA", "BB", "CC", "DD"}
    assert is_fictional_url(plan.SOURCE_HOMEPAGE)
    assert is_fictional_url(plan.SOURCE_TERMS)
    for rules in load_rulesets():
        assert rules.competition == plan.COMPETITION_SLUG
        assert is_fictional_url(rules.regulation_uri)


def test_homonyms_are_distinct_clubs() -> None:
    names = Counter(spec.name for spec in CLUBS)
    assert names["Esporte Clube Lumiara"] == 2
    assert len({spec.slug for spec in CLUBS}) == len(CLUBS)
    assert len({spec.venue_slug for spec in CLUBS}) == len(CLUBS)


def test_rulesets_and_steps() -> None:
    assert [rules.version for rules in load_rulesets()] == ["2031", "2032", "2032-playoff"]
    assert len(RULESET_FILES) == 3
    assert len(STEPS) == len(set(STEPS)) == 12


async def test_the_seed_refuses_other_environments_before_touching_the_database() -> None:
    from typing import cast

    from sqlalchemy.ext.asyncio import AsyncSession

    from futverso.seed.demo import SeedRefusedError, seed_demo

    with pytest.raises(SeedRefusedError):
        await seed_demo(cast(AsyncSession, object()), app_env="production")
