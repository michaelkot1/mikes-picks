from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fake_supabase import FakeSupabaseClient

from backtest.harness import FoldConfig, run_backtest
from backtest.repository import BacktestRepository
from features.builder import MatchRecord

UTC = timezone.utc


def seed_match_row(index: int, *, status: str = "FT") -> dict[str, object]:
    kickoff = datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index)
    return {
        "id": f"m{index:03d}",
        "season": 2025,
        "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
        "home_team_id": "A" if index % 2 == 0 else "B",
        "away_team_id": "B" if index % 2 == 0 else "A",
        "status": status,
        "home_score": 1 if status == "FT" else None,
        "away_score": 0 if status == "FT" else None,
    }


def test_load_finished_matches_paginates_past_the_page_size() -> None:
    client = FakeSupabaseClient()
    # Insert out of order to prove ordering comes from the query, not seeding.
    for index in reversed(range(25)):
        client.tables["matches"].append(seed_match_row(index))
    client.tables["matches"].append(seed_match_row(25, status="NS"))

    matches = BacktestRepository(client, page_size=10).load_finished_matches()

    assert len(matches) == 25  # three pages (10 + 10 + 6), unfinished dropped
    assert [m.id for m in matches] == [f"m{i:03d}" for i in range(25)]
    assert all(m.is_finished for m in matches)


def test_load_all_matches_includes_unfinished() -> None:
    client = FakeSupabaseClient()
    for index in range(5):
        client.tables["matches"].append(seed_match_row(index))
    client.tables["matches"].append(seed_match_row(5, status="NS"))

    matches = BacktestRepository(client, page_size=3).load_all_matches()
    assert len(matches) == 6
    assert matches[-1].id == "m005"
    assert not matches[-1].is_finished


def match_record(index: int, score: tuple[int, int]) -> MatchRecord:
    return MatchRecord(
        id=f"m{index}",
        season=2025,
        kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index),
        home_team_id="A" if index % 2 == 0 else "B",
        away_team_id="B" if index % 2 == 0 else "A",
        status="FT",
        home_score=score[0],
        away_score=score[1],
    )


def test_backtest_run_persists_traceable_metrics_row() -> None:
    from models.naive import NaiveFrequencyModel

    client = FakeSupabaseClient()
    matches = [
        match_record(index, (1, 0) if index % 3 else (1, 1))
        for index in range(12)
    ]
    run = run_backtest(
        NaiveFrequencyModel,
        matches,
        run_key="trace-me",
        config=FoldConfig(n_folds=2, min_train_matches=4),
        created_at=datetime(2026, 7, 17, tzinfo=UTC),
    )

    BacktestRepository(client).insert_run(run.to_record())

    rows = client.tables["backtest_runs"]
    assert len(rows) == 1
    row = rows[0]
    assert row["run_key"] == "trace-me"
    assert row["model_version"] == "naive-frequency-v1"
    assert row["fold_config"]["scheme"] == "within-season-expanding"
    assert row["metrics"]["aggregate"]["matches"] == run.aggregate.matches
    assert row["metrics"]["per_fold"].keys() == run.per_fold.keys()
    assert row["predictions_summary"]["skipped_matches"] == 0
    assert row["created_at"] == "2026-07-17T00:00:00Z"
