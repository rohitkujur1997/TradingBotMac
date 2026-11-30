
import pytest

from binocular.gold_optimization import research_candidates
from binocular.gold_search import SearchOptions, search_candidates, search_plan
from binocular.gold_unified import UnifiedGoldConfig, paper_margin_budget
from binocular.replay import gold_breakdown


def test_grid_validates_and_deduplicates_irrelevant_thresholds():
    config = UnifiedGoldConfig()
    options = SearchOptions(mode="grid", axes={"target_r": [1, 2, 2], "min_reward_risk": [1, 1.5]})
    raw, effective, total, blocks = search_plan(config, options)
    assert raw == 48 and effective == total == 24
    candidates = list(search_candidates(config, options, blocks, effective))
    assert len(candidates) == len({tuple(sorted(settings.items())) for _, settings in candidates}) == 24
    assert all(candidate.min_reward_risk == config.min_reward_risk for candidate, _ in candidates
               if not candidate.enforce_min_net_rr)
    with pytest.raises(ValueError):
        search_plan(config, SearchOptions(mode="grid", axes={"confirmation_minutes": [7]}))


def test_seeded_search_refines_training_leaders_within_budget():
    config = UnifiedGoldConfig()
    options = SearchOptions(mode="advanced", budget=10, seed=7, axes={"target_r": [1, 2, 3, 4, 5]})
    _, effective, total, blocks = search_plan(config, options)

    def generate():
        scores = []
        results = []
        for index, (candidate, settings) in enumerate(research_candidates(config, options, blocks, effective, scores)):
            results.append(settings)
            scores.append((candidate.target_r, index, settings))
        return results

    first = generate()
    assert first == generate()
    assert len({tuple(sorted(item.items())) for item in first}) == total == 10


def test_session_attribution_includes_open_fees_partials_and_funding():
    events = [
        dict(kind="Entry", id="a", time=1, session_name="Sydney", family="breakout", side=1, pnl=-1, fee=1, initial_risk=5),
        dict(kind="Entry", id="b", time=2, session_name="Tokyo", family="reversal", side=-1, pnl=-1, fee=1),
        dict(kind="Funding", time=3, entry_id="a", pnl=-2),
        dict(kind="Partial", time=4, entry_id="a", pnl=3, fee=.5),
        dict(kind="Manual close", time=5, session_name="New York", entry_id="a", pnl=4, trade_pnl=4, fee=.5),
    ]
    groups = {(row["session"], row["family"]): row for row in gold_breakdown(events, UnifiedGoldConfig())}
    sydney = groups["Sydney", "breakout"]
    assert sydney["net"] == sydney["long_net"] == 4
    assert sydney["closed"] == sydney["wins"] == 1
    assert sydney["funding"] == -2 and sydney["fees"] == 2 and sydney["realized_r"] == .8
    assert groups["Tokyo", "reversal"]["short_net"] == -1
    assert sum(group["net"] for group in groups.values()) == sum(event["pnl"] for event in events)


def test_sizing_modes_keep_absolute_and_fractional_caps():
    assert paper_margin_budget(UnifiedGoldConfig(), 1000) == 250
    assert paper_margin_budget(UnifiedGoldConfig(sizing_mode="fixed_margin", fixed_margin_usdt=100), 1000) == 100
    assert paper_margin_budget(UnifiedGoldConfig(sizing_mode="equity_fraction", margin_fraction=.1,
                                                 max_margin_usdt=70), 1000) == 70


def test_untouched_period_has_separate_boundaries():
    from binocular.gold_optimization import period_bounds

    manifest = dict(start=0, split=60, test_start=80, end=100)
    assert [period_bounds(manifest, period) for period in ("train", "validation", "test")] == [
        (0, 60), (60, 80), (80, 100),
    ]
    assert period_bounds(dict(start=0, split=70, end=100), "validation") == (70, 100)
