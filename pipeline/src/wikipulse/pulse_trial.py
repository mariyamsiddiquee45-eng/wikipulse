"""Compare direct +1 forecasts on one fixed historical block, without network access."""

import json
import logging
import sys
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path

import duckdb
import numpy as np

from wikipulse import panel, pulse_model, tournament
from wikipulse.config import Settings
from wikipulse.pulse import _write
from wikipulse.pulse_model import Float, Report

_END = date(2017, 8, 27)
_BLOCK = 14
_SIZE = 640
_PREFIX_END = panel.START + timedelta(days=99)


def _sample(path: Path) -> pulse_model._Panel:
    with duckdb.connect(config={"threads": 2, "memory_limit": "384MB"}) as db:
        db.read_parquet(str(path)).create_view("history")
        db.execute(
            """
            CREATE TEMP TABLE sample AS
            SELECT article FROM history
            WHERE day BETWEEN ? AND ? AND views IS NOT NULL
            GROUP BY article ORDER BY sha256(article), article LIMIT ?
            """,
            [panel.START, _PREFIX_END, _SIZE],
        )
        titles = [row[0] for row in db.sql("SELECT article FROM sample").fetchall()]
        if len(titles) != _SIZE:
            raise ValueError("Insufficient distinct titles in the selection window")
        history = db.execute(
            """
            SELECT article, day, views FROM history JOIN sample USING (article)
            WHERE day BETWEEN ? AND ? AND views IS NOT NULL
            """,
            [panel.START, _END],
        ).df(date_as_object=True)
    return pulse_model._panel(history, titles, _END)


def _counts(base: Float, correction: Float) -> Float:
    return np.rint(np.maximum(0, np.expm1(base + correction)))


def _evaluate(data: pulse_model._Panel) -> Report:
    x, actual = pulse_model._design(data, 1)
    start = len(data.dates) - _BLOCK - 2
    test = (data.day >= start) & (data.day < start + _BLOCK)
    proposed, lower, upper, _ = pulse_model._forecast_block(data, x, actual, 1, start, test)

    mature = data.day + 2
    cal_start = start - 1 - 14
    fit = np.isfinite(actual) & (mature <= cal_start) & (mature > cal_start - pulse_model._TRAIN)
    residual = np.log1p(actual) - data.base
    base = data.base[test]
    predictions = {
        "proposed": proposed,
        "copy_last": data.last[test],
        "weekday_median": data.seasonal[1][test],
        "previous_lightgbm": _counts(base, pulse_model._learn(x, residual, fit, test)),
    }
    train_x, train_y, test_x = x[fit], residual[fit], x[test]
    params = tournament._GRID[0]
    for name in ("XGBoost", "CatBoost"):
        model = tournament._tree(name, params)
        model.fit(train_x, train_y)
        options = {"thread_count": 2} if name == "CatBoost" else {}
        predictions[name] = _counts(base, model.predict(test_x, **options))

    targets = actual[test]
    known = np.isfinite(targets)
    truth = targets[known]
    covered = (lower[known] <= truth) & (truth <= upper[known])
    dates = data.dates.date
    return {
        "protocol": "Fixed fit, daily features through t, direct target t+2. One historical block.",
        "history_rows": int(np.isfinite(data.views).sum()),
        "fit_targets": [str(dates[mature[fit].min()]), str(dates[mature[fit].max()])],
        "fit_by_quarter": np.bincount(data.dates.quarter.to_numpy()[mature[fit]], minlength=5)[
            1:
        ].tolist(),
        "fit_by_traffic": np.bincount(data.traffic[fit], minlength=3).tolist(),
        "fit_rows": int(fit.sum()),
        "fit_titles": int(np.unique(data.page[fit]).size),
        "calibration_targets": [str(dates[cal_start + 2]), str(dates[start])],
        "test_origins": [str(dates[start]), str(dates[start + _BLOCK - 1])],
        "test_targets": [str(dates[start + 2]), str(_END)],
        "forecast_rows": len(targets),
        "scored_rows": len(truth),
        "scored_titles": int(np.unique(data.page[test][known]).size),
        "external_trees": {**params, "loss": "MAE on log residual", "threads": 2},
        "mae_views": {
            name: pulse_model._mae(truth, prediction[known])
            for name, prediction in predictions.items()
        },
        "proposed_interval": {"nominal": 0.8, "coverage": float(covered.mean())},
    }


def main() -> None:
    """Save the matched trial atomically and emit its JSON report to stdout."""
    settings = Settings()
    path = settings.data_dir / "lab" / "panel.parquet"
    data = _sample(path)
    report = {
        "source": "Monash Wikipedia, English all-access, all agents (not live user-only traffic)",
        "panel_sha256": panel._sha256(path),
        "code_sha256": {
            Path(file).name: panel._sha256(Path(file))
            for file in (__file__, pulse_model.__file__, tournament.__file__)
        },
        "libraries": {name: version(name) for name in ("lightgbm", "xgboost-cpu", "catboost")},
        "selection": (
            f"From the high-traffic panel, first {len(data.titles)} distinct titles ordered by "
            f"SHA-256(title), then title, with counts between {panel.START} and {_PREFIX_END}."
        ),
        "selected_titles": len(data.titles),
        **_evaluate(data),
    }
    _write(settings.reports_dir / "pulse-trial.json", report)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    logging.getLogger(__name__).info("%s", json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
