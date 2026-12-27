"""Shadow forecasts from complete 192-day prefixes without changing production picks."""

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from wikipulse import benchmark_weights, challengers, pulse_model, tournament
from wikipulse.pulse_model import Float

_CONTEXT = 192
_DAYS = challengers._DAYS
_TREES = ("XGBoost", "CatBoost")
_WEIGHT_FILES = ("config.json", "model.safetensors")


def _prefix(history: pd.DataFrame, titles: list[str], cutoff: date) -> tuple[list[str], Float]:
    """Return sorted eligible titles and their complete 192-day view matrix."""
    if history.empty or not titles:
        return [], np.empty((0, _CONTEXT), dtype=float)
    requested = set(titles)
    source = history.loc[history["article"].isin(requested), ["article", "day", "views"]].copy()
    if source.empty:
        return [], np.empty((0, _CONTEXT), dtype=float)
    window = pd.date_range(end=pd.Timestamp(cutoff), periods=_CONTEXT)
    source["day"] = pd.to_datetime(source["day"]).dt.normalize()
    source = source.loc[source["day"].between(window[0], window[-1])]
    if source.empty:
        return [], np.empty((0, _CONTEXT), dtype=float)
    if source.duplicated(["article", "day"]).any():
        raise ValueError("History has duplicate article/day rows in the forecast prefix")
    wide = source.pivot(index="day", columns="article", values="views").reindex(window)
    try:
        values = wide.to_numpy(dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError("History views must be numeric") from exc
    good = np.isfinite(values).all(axis=0) & (values >= 0).all(axis=0)
    positions: dict[str, int] = {}
    for column, name in enumerate(wide.columns):
        if isinstance(name, str):
            positions[name] = column
    chosen = sorted(title for title in requested if title in positions and good[positions[title]])
    matrix = np.asarray(values[:, [positions[title] for title in chosen]].T, dtype=float)
    return chosen, matrix


def _direct_trees(
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
) -> dict[str, Float]:
    panel = pulse_model._panel(history, titles, cutoff)
    last = len(panel.dates) - 1
    rows = np.flatnonzero(panel.day == last)
    by_title: dict[str, int] = {}
    for row in rows:
        by_title[panel.titles[int(panel.page[row])]] = int(row)
    if len(rows) != len(titles) or any(title not in by_title for title in titles):
        raise ValueError("Direct tree panel is missing a selected title at cutoff")
    infer = np.asarray([by_title[title] for title in titles], dtype=np.int64)
    base = panel.base[infer]
    params = tournament._GRID[0]
    output: dict[str, Float] = {
        name: np.empty((len(titles), len(_DAYS)), dtype=float) for name in _TREES
    }
    for horizon, days in enumerate(_DAYS):
        x, actual = pulse_model._design(panel, days)
        mature = panel.day + days + 1 < len(panel.dates)
        fit = mature & np.isfinite(actual)
        if not fit.any():
            raise ValueError(f"No mature labels for direct horizon {days}")
        train_x = x[fit]
        train_y = np.log1p(actual[fit]) - panel.base[fit]
        test_x = x[infer]
        for name in _TREES:
            model = tournament._tree(name, params)
            model.fit(train_x, train_y)
            options = {"thread_count": 2} if name == "CatBoost" else {}
            correction = np.asarray(model.predict(test_x, **options), dtype=float)
            if correction.shape != (len(titles),):
                raise ValueError(f"Invalid {name} prediction shape at horizon {days}")
            output[name][:, horizon] = np.expm1(base + correction)
    return output


def _through_cutoff(history: pd.DataFrame, titles: list[str], cutoff: date) -> pd.DataFrame:
    days = pd.to_datetime(history["day"])
    keep = history["article"].isin(set(titles)) & (days <= pd.Timestamp(cutoff))
    return history.loc[keep]


def _weights_cached(root: Path) -> bool:
    return all(
        (root / model / filename).is_file()
        for model in benchmark_weights.WEIGHTS
        for filename in _WEIGHT_FILES
    )


def _result(
    predictions: dict[str, Float],
    titles: list[str],
) -> dict[str, dict[str, list[int]]]:
    result: dict[str, dict[str, list[int]]] = {}
    # JSON counts must remain exact in the browser as well as in DuckDB.
    limit = 2**53 - 1
    expected = (len(titles), len(_DAYS))
    for name, raw in predictions.items():
        values = np.asarray(raw, dtype=float)
        if values.shape != expected:
            raise ValueError(
                f"Invalid forecast shape from {name}: {values.shape}, expected {expected}"
            )
        if not np.isfinite(values).all():
            raise ValueError(f"Nonfinite forecast from {name}")
        rounded = np.rint(np.maximum(0.0, values))
        if rounded.size and float(rounded.max()) > limit:
            raise ValueError(f"Out-of-range forecast from {name}")
        counts = rounded.astype(np.int64)
        result[name] = {
            title: [int(counts[i, j]) for j in range(len(_DAYS))] for i, title in enumerate(titles)
        }
    return result


def forecast(
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
    weights: Path,
    *,
    heavy: bool = False,
) -> dict[str, dict[str, list[int]]]:
    """Forecast shadow models at cutoff + 2, + 4 and + 8 from complete 192-day prefixes."""
    selected, matrix = _prefix(history, titles, cutoff)
    if not selected:
        return {}
    fold = challengers._Fold(
        origin=cutoff,
        titles=selected,
        history=matrix,
        targets=np.full((len(selected), len(_DAYS)), np.nan, dtype=float),
    )
    predictions: dict[str, Float] = dict(challengers._classical(fold))
    if heavy:
        if _weights_cached(weights):
            benchmark_weights.prepare(weights)
            predictions.update(challengers._pretrained(weights, fold.history))
        predictions["N-HiTS"] = challengers._nhits(fold)
        through = _through_cutoff(history, selected, cutoff)
        predictions.update(_direct_trees(through, selected, cutoff))
    return _result(predictions, selected)
