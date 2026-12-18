"""Unit tests for LightGBM training audit, metrics, grouped splits, and baseline evaluation."""

from __future__ import annotations

import pytest

from app.ml.train import (
    TrainingPipelineError,
    audit_repository_fixtures,
    audit_training_dataset,
    grouped_chronological_split,
    interval_coverage,
    mean_absolute_error,
    pinball_loss,
    train_lightgbm_quantiles,
)


def test_quantile_and_mae_metrics() -> None:
    y_true = [10.0, 20.0, 30.0]
    y_p10 = [8.0, 18.0, 28.0]
    y_p50 = [10.0, 22.0, 28.0]
    y_p90 = [12.0, 24.0, 29.0]  # 30.0 falls outside [28, 29]

    assert mean_absolute_error(y_true, y_p50) == round((0 + 2 + 2) / 3, 4)
    assert pinball_loss(y_true, y_p50, 0.50) == round(0.5 * ((0 + 2 + 2) / 3), 4)
    assert interval_coverage(y_true, y_p10, y_p90) == round(2 / 3, 4)

    with pytest.raises(TrainingPipelineError):
        pinball_loss([], [], 0.5)


def test_dataset_audit_blocks_duplicates_and_small_samples() -> None:
    assert not audit_training_dataset([]).sufficient_for_ml

    dup_rows = [
        {"train_id": "12728", "journey_date": "2026-12-10", "section_id": "S1", "actual_runtime_minutes": 20},
        {"train_id": "12728", "journey_date": "2026-12-10", "section_id": "S1", "actual_runtime_minutes": 20},
    ]
    dup_audit = audit_training_dataset(dup_rows)
    assert not dup_audit.sufficient_for_ml
    assert dup_audit.duplicate_row_count == 1

    small_unique = [
        {"train_id": "12728", "journey_date": f"2026-12-{10 + i:02d}", "section_id": "S1", "actual_runtime_minutes": 20 + i}
        for i in range(5)
    ]
    small_audit = audit_training_dataset(small_unique)
    assert not small_audit.sufficient_for_ml
    assert small_audit.distinct_journey_groups == 5


def test_grouped_chronological_split_has_no_journey_leakage() -> None:
    rows = []
    for d in range(1, 11):
        for sec_idx in range(3):
            rows.append(
                {
                    "train_id": "12728",
                    "journey_date": f"2026-11-{d:02d}",
                    "section_id": f"SEC_{sec_idx}",
                    "actual_runtime_minutes": 20 + sec_idx,
                }
            )
    train_r, val_r, test_r = grouped_chronological_split(rows)
    train_groups = {(r["train_id"], r["journey_date"]) for r in train_r}
    val_groups = {(r["train_id"], r["journey_date"]) for r in val_r}
    test_groups = {(r["train_id"], r["journey_date"]) for r in test_r}

    assert train_groups.isdisjoint(val_groups)
    assert train_groups.isdisjoint(test_groups)
    assert val_groups.isdisjoint(test_groups)
    assert max(g[1] for g in train_groups) < min(g[1] for g in val_groups)
    assert max(g[1] for g in val_groups) < min(g[1] for g in test_groups)


def test_train_pipeline_keeps_baseline_active_when_data_insufficient() -> None:
    report = train_lightgbm_quantiles([])
    assert report["trained"] is False
    assert report["active_predictor"] == "BASELINE"


def test_repository_fixture_audit_runs_cleanly() -> None:
    summary = audit_repository_fixtures()
    assert summary["route_count"] == 6
    assert summary["total_sections"] == 91
    assert summary["baseline_scheduled_consistency"].mae_p50_minutes == 0.0
    assert summary["baseline_scheduled_consistency"].interval_coverage_p10_p90 == 1.0
