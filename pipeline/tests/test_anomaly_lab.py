import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from wikipulse import anomaly_lab as lab
from wikipulse.db import init_schema
from wikipulse.features import robust_z, weekday_factor


def _fixture(root: Path) -> Path:
    path = root / "data/wikipulse.duckdb"
    path.parent.mkdir()
    with duckdb.connect(str(path)) as db:
        init_schema(db)
        db.execute(
            """
            INSERT INTO days
            SELECT DATE '2025-01-01' + i::INT, true, i < 53, NULL, now()
            FROM range(84) t(i);
            INSERT INTO article_daily
            SELECT DATE '2025-01-01' + i::INT, 'A' || j, 200 + j*100 + (i+28)%7, now()
            FROM range(-28,84) t(i), range(26) s(j)
            WHERE NOT (j=0 AND i=41);
            INSERT INTO top_daily
            SELECT day, article, views, 1, now() FROM article_daily
            WHERE day >= DATE '2025-01-01' AND (article != 'A25' OR day >= DATE '2025-03-01');
            INSERT INTO edits VALUES (DATE '2025-02-15', 'A1', 20, 1, now());
            INSERT INTO spikes (spike_id, day, article, views, z_score, peak_ratio,
                                edit_surge, score, spike_type, features, created_at)
            VALUES ('id1', DATE '2025-02-15', 'A1', 400, 8, 2, true, 4, 'Flash', '{}', now());
            """
        )
    (root / "labels").mkdir()
    (root / "labels/labels.csv").write_text(
        "spike_id,article,date,label,labeler,labeled_at,note\n"
        "id1,A1,2025-02-15,event,example,2025-04-01T12:00:00,\n"
        "stale,A2,2025-02-15,noise,example,2025-04-01T12:00:00,\n",
        encoding="utf-8",
    )
    return path


def test_prior_cohort_rejects_backfilled_future_titles_and_history_gaps(tmp_path: Path) -> None:
    _fixture(tmp_path)
    rows, views, audit = lab._archive(tmp_path)
    assert rows.loc[rows.article == "A25", "day"].min() == pd.Timestamp("2025-03-01")
    eligible = set(rows.loc[rows.article == "A0", "day"].dt.date)
    missing = date(2025, 2, 11)
    assert not any(missing + timedelta(days=i) in eligible for i in range(29))
    assert missing + timedelta(days=29) in eligible
    assert audit["labels"]["unmatched"] == 1
    assert audit["labels"]["eligible_all_periods_including_first_top"] == {"event": 1}
    feb = rows.loc[rows.day >= pd.Timestamp("2025-02-01")]
    audit_flags = lab._unmodified(feb, feb.article.to_numpy() == "A1")
    assert audit_flags["most_edited"]["covered_dates"] == 22
    assert audit_flags["most_edited"]["matched_alerts"] == 1
    assert audit_flags["most_edited"]["alerts"] == 22
    assert audit_flags["flagged_labels"] == {"event": 1}
    after = rows.loc[rows.day >= pd.Timestamp("2025-03-01")]
    unavailable = lab._unmodified(after, np.ones(len(after), dtype=bool))
    assert unavailable["most_edited"]["proxy_rate_among_alerts"] is None
    with pytest.raises(ValueError, match="four-day run"):
        lab._inject(rows.iloc[:3], views, 11)


def test_predictions_ignore_target_and_future_and_mad_matches_detector() -> None:
    dates = pd.date_range("2025-01-01", periods=31)
    rows = pd.DataFrame({"day": dates[28:]}, index=[28, 29, 30])
    views = np.arange(len(dates), dtype=float) ** 2
    expected = lab._features(rows, views)
    factor = weekday_factor(list(dates[:28].date), views[:28].tolist(), dates[28].date())
    assert expected.z[0] == pytest.approx(robust_z(views[28], views[:28].tolist(), factor))
    views[29:] += 1000
    changed = lab._features(rows, views)
    np.testing.assert_array_equal(expected.predictors[:2], changed.predictors[:2])
    assert changed.z[0] == expected.z[0]
    assert changed.z[1] > expected.z[1]
    assert changed.predictors[2, 0] == pytest.approx(np.log1p(views[29]))
    zeros = lab._features(rows, np.zeros_like(views))
    assert (zeros.z == 0).all()
    assert np.isfinite(zeros.changes).all()


def test_injections_replay_all_profiles_with_no_mutation_or_boundary_crossing() -> None:
    dates = pd.date_range("2025-01-01", periods=78)
    rows = pd.DataFrame(
        {"day": np.tile(dates, 30), "article": np.repeat(np.arange(30), len(dates))}
    )
    rows = rows.loc[rows.day >= dates[28]]
    views = np.full(30 * len(dates), 100.0)
    plant, changed = lab._inject(rows, views, 1)
    assert (views == 100).all()
    assert len(set(rows.article.to_numpy()[plant.starts])) == len(plant.starts)
    assert set(plant.shape) == {0, 1, 2}
    assert set(plant.strength) == set(lab.STRENGTH)
    idx = rows.index.to_numpy()
    np.testing.assert_array_equal(np.flatnonzero(changed != views), np.sort(idx[plant.positions]))
    assert (rows.day.to_numpy()[plant.starts] <= dates[-4]).all()
    first = idx[plant.starts[0]]
    shape = list(lab.PROFILES.values())[plant.shape[0]]
    np.testing.assert_array_equal(
        changed[first : first + 4], 100 + np.rint(np.array(shape) * plant.strength[0] * 100)
    )


def test_event_matching_penalizes_fragmentation_and_excludes_preexisting_alerts() -> None:
    rows = pd.DataFrame(
        {"article": ["A"] * 4 + ["B"] * 4, "day": list(pd.date_range("2025-01-01", periods=4)) * 2}
    )
    plant = lab._Plant(
        np.array([0, 4]),
        np.array([2, 2]),
        np.ones(2),
        np.repeat([0, 1], 4),
        np.tile(np.arange(4), 2),
    )
    alerts = np.array([[0, 1, 0, 1, 1, 1, 0, 0]], dtype=float)
    baseline = np.arange(8) == 4
    result, _ = lab._evaluate(rows, [plant], alerts, 0.5, baseline)
    assert result["event"]["predicted"] == 3
    assert result["event"]["precision"] == pytest.approx(2 / 3)
    assert result["event"]["new_recall"] == 0.5
    assert result["event"]["mean_delay_days"] == 0.5
    assert result["point"]["new_hits"] == 3
    assert result["point"]["recall"] == 0.5
    silent, _ = lab._evaluate(rows, [plant], alerts, 2.0, baseline)
    assert silent["event"]["precision"] is None
    assert silent["event"]["mean_delay_days"] is None
    assert silent["event"]["recall"] == 0


def test_holdout_change_cannot_tune_models_or_thresholds(tmp_path: Path) -> None:
    path = _fixture(tmp_path)
    output = tmp_path / "reports/lab"
    before = lab.run(tmp_path, output)
    assert json.loads((output / "anomalies.json").read_text()) == before
    assert before["archive"]["labels"]["test_prior_top"] == {"event": 1}
    assert before["test"]["start"] == "2025-02-12"
    with duckdb.connect(str(path)) as db:
        db.execute("UPDATE article_daily SET views = 100000 WHERE day = DATE '2025-02-15'")
    after = lab.run(tmp_path, output)
    assert before["fusion_weights"] == after["fusion_weights"]
    assert before["selected_on_calibration"] == after["selected_on_calibration"]
    for a, b in zip(before["detectors"], after["detectors"], strict=True):
        assert a["threshold"] == b["threshold"]
        assert a["calibration_utility"] == b["calibration_utility"]
        assert a["calibration_alert_rate"] <= lab.BUDGET
    assert (
        before["detectors"][0]["unmodified"]["alerts"]
        < after["detectors"][0]["unmodified"]["alerts"]
    )
