"""The README cost table comes from scripts/cost_estimate.py and has to match it."""

import pytest

from scripts.cost_estimate import (
    END,
    README,
    START,
    WORST_CASE_SCAN_MB,
    Prices,
    Usage,
    athena_cost,
    per_question,
    render_table,
    replace_block,
)


def test_readme_table_matches_the_script():
    text = README.read_text()
    block = text.split(START, 1)[1].split(END, 1)[0].strip()
    assert block == render_table(), "run: python scripts/cost_estimate.py --write"


def test_athena_bills_at_least_10_mb():
    assert athena_cost(0.5) == athena_cost(10)
    assert athena_cost(10) == pytest.approx(10 / 1024**2 * 5)


def test_5_gb_scan_costs_about_two_and_a_half_cents():
    # The old README said ~$0.005 per 5 GB. At $5 per TB it is about $0.024.
    assert athena_cost(WORST_CASE_SCAN_MB) == pytest.approx(0.0244, abs=0.0001)


def test_model_tokens_dominate_a_typical_question():
    lines = per_question()
    model = lines["model input"] + lines["model output"]
    assert model / lines["total"] > 0.9


def test_total_is_the_sum_of_the_lines():
    lines = per_question(Usage(model_calls=2, scanned_mb=50), Prices(input_per_m=1.0))
    parts = [v for k, v in lines.items() if k != "total"]
    assert lines["total"] == pytest.approx(sum(parts))


def test_replace_block_refuses_a_readme_without_markers():
    with pytest.raises(SystemExit):
        replace_block("no markers here", "table")
