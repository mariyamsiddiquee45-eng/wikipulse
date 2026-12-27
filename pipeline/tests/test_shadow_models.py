from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from wikipulse import benchmark_weights, challengers, shadow_models

_CUTOFF = date(2026, 6, 30)
_ARTICLES = ["Alpha", "Zeta"]


def _history(series: dict[str, np.ndarray], cutoff: date = _CUTOFF) -> pd.DataFrame:
    length = len(next(iter(series.values())))
    days = pd.date_range(end=cutoff, periods=length)
    frames = [
        pd.DataFrame({"article": title, "day": days.date, "views": values})
        for title, values in series.items()
    ]
    return pd.concat(frames, ignore_index=True)


def _linear() -> pd.DataFrame:
    return _history({"Alpha": 100.0 + np.arange(192, dtype=float)})


def test_classical_forecast_aligns_horizons_and_sorts_titles() -> None:
    alpha = 1000.0 + np.arange(192, dtype=float)
    zeta = 5000.0 + 3.0 * np.arange(192, dtype=float)
    history = _history({"Zeta": zeta, "Alpha": alpha})
    result = shadow_models.forecast(history, ["Zeta", "Alpha"], _CUTOFF, Path("unused"))
    assert set(result) == {"Weekly ETS", "Copy last", "Weekly naive", "Weekday median"}
    for model in result.values():
        assert list(model) == _ARTICLES
        for counts in model.values():
            assert len(counts) == 3
            assert all(isinstance(count, int) and count >= 0 for count in counts)
    for title, values in (("Alpha", alpha), ("Zeta", zeta)):
        assert result["Copy last"][title] == [int(values[-1])] * 3
        # Targets cutoff + 2, + 4, + 8 use the last observed matching weekday.
        assert result["Weekly naive"][title] == [
            int(values[-6]),
            int(values[-4]),
            int(values[-7]),
        ]


def test_only_titles_with_complete_finite_nonnegative_prefix_survive() -> None:
    days = pd.date_range(end=_CUTOFF, periods=192)
    good = 100.0 + np.arange(192, dtype=float)
    negative = good.copy()
    negative[50] = -1.0
    nonfinite = good.copy()
    nonfinite[51] = np.inf
    missing_value = good.copy()
    missing_value[52] = np.nan
    frames = [
        pd.DataFrame({"article": "Good", "day": days.date, "views": good}),
        pd.DataFrame({"article": "Other", "day": days.date, "views": good + 1.0}),
        pd.DataFrame({"article": "Gap", "day": days.date, "views": good}).drop(index=40),
        pd.DataFrame({"article": "Short", "day": days.date[1:], "views": good[1:]}),
        pd.DataFrame({"article": "Negative", "day": days.date, "views": negative}),
        pd.DataFrame({"article": "Nonfinite", "day": days.date, "views": nonfinite}),
        pd.DataFrame({"article": "Missing", "day": days.date, "views": missing_value}),
    ]
    history = pd.concat(frames, ignore_index=True)
    titles = ["Other", "Good", "Gap", "Short", "Negative", "Nonfinite", "Missing", "Absent"]
    result = shadow_models.forecast(history, titles, _CUTOFF, Path("unused"))
    assert set(result) == {"Weekly ETS", "Copy last", "Weekly naive", "Weekday median"}
    for model in result.values():
        assert list(model) == ["Good", "Other"]


def test_future_rows_and_input_order_do_not_change_forecasts() -> None:
    alpha = 100.0 + np.arange(192, dtype=float)
    zeta = 200.0 + 2.0 * np.arange(192, dtype=float)
    history = _history({"Alpha": alpha, "Zeta": zeta})
    baseline = shadow_models.forecast(history, _ARTICLES, _CUTOFF, Path("unused"))
    future_days = pd.date_range(_CUTOFF + timedelta(days=1), periods=20)
    future = pd.concat(
        [
            pd.DataFrame({"article": title, "day": future_days.date, "views": np.full(20, views)})
            for title, views in (("Alpha", 1e9), ("Zeta", -5.0))
        ],
        ignore_index=True,
    )
    future = pd.concat(
        [
            future,
            pd.DataFrame({"article": ["Zeta"], "day": [future_days.date[0]], "views": [np.nan]}),
        ],
        ignore_index=True,
    )
    changed_history = pd.concat([future, history.iloc[::-1]], ignore_index=True)
    changed = shadow_models.forecast(changed_history, ["Zeta", "Alpha"], _CUTOFF, Path("unused"))
    assert changed == baseline


def test_empty_or_incomplete_history_returns_empty_mapping() -> None:
    empty = pd.DataFrame(columns=["article", "day", "views"])
    assert shadow_models.forecast(empty, ["Alpha"], _CUTOFF, Path("missing")) == {}
    assert shadow_models.forecast(empty, [], _CUTOFF, Path("missing")) == {}
    days = pd.date_range(end=_CUTOFF, periods=191)
    short = pd.DataFrame({"article": "Alpha", "day": days.date, "views": np.arange(191.0)})
    assert shadow_models.forecast(short, ["Alpha"], _CUTOFF, Path("missing")) == {}
    assert shadow_models.forecast(short, ["Alpha"], _CUTOFF, Path("missing"), heavy=True) == {}


def test_negative_forecast_is_clamped_and_rounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        challengers,
        "_classical",
        lambda fold: {"Only": np.array([[-1.2, 2.6, 0.0]], dtype=float)},
    )
    result = shadow_models.forecast(_linear(), ["Alpha"], _CUTOFF, Path("unused"))
    assert result == {"Only": {"Alpha": [0, 3, 0]}}


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (np.array([[1.0, np.nan, 2.0]]), "Nonfinite forecast from Only"),
        (np.array([[1.0, 2.0]]), "Invalid forecast shape from Only"),
        (np.array([[1.0, 2.0, 1e30]]), "Out-of-range forecast from Only"),
        (np.array([[1.0, 2.0, 2.0**53]]), "Out-of-range forecast from Only"),
        (np.array([[1.0, 2.0, 2.0**63]]), "Out-of-range forecast from Only"),
    ],
)
def test_invalid_model_output_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
    values: np.ndarray,
    message: str,
) -> None:
    monkeypatch.setattr(challengers, "_classical", lambda fold: {"Only": values})
    with pytest.raises(ValueError, match=message):
        shadow_models.forecast(_linear(), ["Alpha"], _CUTOFF, Path("unused"))


def test_heavy_never_prepares_uncached_weights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def prepare(root: Path) -> None:
        raise AssertionError(f"prepare called for {root}")

    def pretrained(root: Path, windows: np.ndarray) -> dict[str, np.ndarray]:
        raise AssertionError(f"pretrained called for {root}")

    monkeypatch.setattr(benchmark_weights, "prepare", prepare)
    monkeypatch.setattr(challengers, "_pretrained", pretrained)
    monkeypatch.setattr(
        challengers, "_nhits", lambda fold: np.zeros((len(fold.titles), 3), dtype=float)
    )
    monkeypatch.setattr(
        shadow_models,
        "_direct_trees",
        lambda history, titles, cutoff: {
            "XGBoost": np.zeros((len(titles), 3), dtype=float),
            "CatBoost": np.zeros((len(titles), 3), dtype=float),
        },
    )
    result = shadow_models.forecast(_linear(), ["Alpha"], _CUTOFF, tmp_path / "missing", heavy=True)
    assert "Chronos-Bolt tiny" not in result
    assert "TimesFM 2.5 200M" not in result
    assert {"N-HiTS", "XGBoost", "CatBoost"} <= set(result)


def test_heavy_prepares_and_runs_pretrained_weights_only_when_all_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "weights"
    for model in benchmark_weights.WEIGHTS:
        directory = root / model
        directory.mkdir(parents=True)
        for filename in ("config.json", "model.safetensors"):
            (directory / filename).write_bytes(b"cached")
    order: list[str] = []

    def prepare(path: Path) -> None:
        order.append(f"prepare:{path.name}")

    def pretrained(path: Path, windows: np.ndarray) -> dict[str, np.ndarray]:
        order.append(f"pretrained:{path.name}")
        return {
            "Chronos-Bolt tiny": np.ones((windows.shape[0], 3), dtype=float),
            "TimesFM 2.5 200M": np.full((windows.shape[0], 3), 2.0, dtype=float),
        }

    monkeypatch.setattr(benchmark_weights, "prepare", prepare)
    monkeypatch.setattr(challengers, "_pretrained", pretrained)
    monkeypatch.setattr(
        challengers, "_nhits", lambda fold: np.zeros((len(fold.titles), 3), dtype=float)
    )
    monkeypatch.setattr(
        shadow_models,
        "_direct_trees",
        lambda history, titles, cutoff: {
            "XGBoost": np.zeros((len(titles), 3), dtype=float),
            "CatBoost": np.zeros((len(titles), 3), dtype=float),
        },
    )
    result = shadow_models.forecast(_linear(), ["Alpha"], _CUTOFF, root, heavy=True)
    assert order == ["prepare:weights", "pretrained:weights"]
    assert result["Chronos-Bolt tiny"]["Alpha"] == [1, 1, 1]
    assert result["TimesFM 2.5 200M"]["Alpha"] == [2, 2, 2]
    assert {"N-HiTS", "XGBoost", "CatBoost"} <= set(result)
