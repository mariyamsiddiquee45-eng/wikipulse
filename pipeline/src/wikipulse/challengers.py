"""Compare frozen CPU challengers on identical article windows. Not an advance score."""

import gc
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from wikipulse import benchmark_weights, panel, pulse_model, tournament
from wikipulse.config import Settings
from wikipulse.pulse import _write
from wikipulse.pulse_model import Float, Report

_CONTEXT = 192
_DAYS = (1, 3, 7)
_PER_TIER = 12
_STEPS = 100
_SEED = 1729


@dataclass(frozen=True)
class _Fold:
    origin: date
    titles: list[str]
    history: Float
    targets: Float


def _fold(data: tournament._Panel, origin: date, selection: date) -> _Fold:
    # Choose inside each prefix only. Neither missing targets nor later popularity
    # can add a replacement page. The first 90 counts defined the Monash cohort.
    t = int(data.dates.get_indexer(pd.DatetimeIndex([origin]))[0])
    if origin < selection or t < _CONTEXT - 1 or t + 8 >= len(data.dates):
        raise ValueError(f"Invalid forecast origin: {origin}")
    history = data.views[t + 1 - _CONTEXT : t + 1].T
    eligible = np.flatnonzero(np.isfinite(history).all(axis=1))
    if len(eligible) < 3 * _PER_TIER:
        raise ValueError(f"Not enough complete series at {origin}")
    order = np.argsort(np.median(history[eligible, -28:], axis=1), kind="stable")
    chosen = []
    for tier in np.array_split(eligible[order], 3):

        def key(i: int) -> bytes:
            return hashlib.sha256(data.titles[i].encode()).digest()

        chosen.extend(sorted(tier.tolist(), key=key)[:_PER_TIER])
    return _Fold(
        origin,
        [data.titles[i] for i in chosen],
        history[chosen],
        data.views[t + 1 + np.asarray(_DAYS)][:, chosen].T,
    )


def _frame(fold: _Fold) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "article": np.repeat(fold.titles, _CONTEXT),
            "day": np.tile(pd.date_range(end=fold.origin, periods=_CONTEXT).date, len(fold.titles)),
            "views": fold.history.ravel(),
        }
    )


def _classical(fold: _Fold) -> dict[str, Float]:
    values = fold.history
    # Fixed smoothing parameters, no per-test-series search. Log space keeps
    # multiplicative seasonal effects meaningful on small or zero counts.
    ets = [
        ExponentialSmoothing(
            np.log1p(row), seasonal="add", seasonal_periods=7, initialization_method="heuristic"
        )
        .fit(smoothing_level=0.25, smoothing_seasonal=0.15, optimized=False)
        .forecast(8)
        for row in values
    ]
    return {
        "Copy last": np.repeat(values[:, -1:], 3, axis=1),
        "Weekly naive": values[:, [d % 7 - 7 for d in _DAYS]],
        "Weekday median": np.column_stack(
            [np.median(values[:, d % 7 - 7 :: -7][:, :4], axis=1) for d in _DAYS]
        ),
        "Weekly ETS": np.expm1(np.asarray(ets)[:, _DAYS]),
    }


def _pulse(fold: _Fold) -> Float:
    pages = pulse_model.predict(
        _frame(fold), fold.titles, fold.origin, pd.DataFrame(), roster_since=fold.origin
    )["pages"]
    return np.array(
        [[p["expected"] for p in pages[name]["outlook"]] for name in fold.titles], dtype=float
    )


def _nhits(fold: _Fold) -> Float:
    from neuralforecast import NeuralForecast
    from neuralforecast.models import NHITS

    train = _frame(fold).rename(columns={"article": "unique_id", "day": "ds", "views": "y"})
    train["ds"] = pd.to_datetime(train.ds)
    net = NHITS(
        h=8,
        input_size=56,
        scaler_type="robust",
        max_steps=_STEPS,
        mlp_units=[[64, 64] for _ in range(3)],
        windows_batch_size=256,
        random_seed=_SEED,
        accelerator="cpu",
        devices=1,
        enable_progress_bar=False,
        enable_checkpointing=False,
        enable_model_summary=False,
        logger=False,
    )
    nf = NeuralForecast(models=[net], freq="D")
    nf.fit(df=train)
    future = nf.predict().pivot(index="unique_id", columns="ds", values="NHITS")
    dates = [pd.Timestamp(fold.origin + timedelta(days=d + 1)) for d in _DAYS]
    return np.asarray(future.loc[fold.titles, dates], dtype=float)


def _pretrained(root: Path, windows: Float) -> dict[str, Float]:
    import torch
    from chronos import BaseChronosPipeline

    torch.set_num_threads(2)
    model = BaseChronosPipeline.from_pretrained(
        str(root / "chronos"), device_map="cpu", dtype=torch.float32, local_files_only=True
    )
    with torch.inference_mode():
        _, median = model.predict_quantiles(
            inputs=torch.tensor(windows, dtype=torch.float32),
            prediction_length=8,
            quantile_levels=[0.5],
        )
        chronos = median.cpu().numpy()[:, _DAYS]
    del model
    gc.collect()
    import timesfm

    fm = timesfm.TimesFM_2p5_200M_torch(torch_compile=False)
    fm.load_checkpoint(str(root / "timesfm/model.safetensors"))
    fm.compile(
        timesfm.ForecastConfig(
            max_context=_CONTEXT,
            max_horizon=128,
            per_core_batch_size=4,
            normalize_inputs=True,
            infer_is_positive=True,
        )
    )
    with torch.inference_mode():
        point, _ = fm.forecast(horizon=8, inputs=list(windows))
    return {"Chronos-Bolt tiny": chronos, "TimesFM 2.5 200M": np.asarray(point)[:, _DAYS]}


def _score(actual: Float, forecasts: dict[str, Float]) -> Report:
    known = np.isfinite(actual)
    if not known.any():
        raise ValueError("No observed targets")
    total = float(actual[known].sum())
    errors = {}
    for name, values in forecasts.items():
        if values.shape != actual.shape or not np.isfinite(values).all():
            raise ValueError(f"Unmatched forecast from {name}")
        absolute = np.abs(np.maximum(0, np.rint(values[known])) - actual[known])
        errors[name] = {
            "mae": float(absolute.mean()),
            "wape": float(absolute.sum() / total) if total else None,
        }
    return {"rows": int(known.sum()), "missing": int((~known).sum()), "models": errors}


def _summarize(folds: list[_Fold], forecasts: dict[str, Float]) -> Report:
    actual = np.vstack([f.targets for f in folds])
    tier = np.tile(np.repeat(np.arange(3), _PER_TIER), len(folds))

    def subset(rows: Any, cols: Any) -> Report:
        return _score(actual[rows, cols], {key: v[rows, cols] for key, v in forecasts.items()})

    return {
        **_score(actual, forecasts),
        "horizons": {str(day): subset(slice(None), i) for i, day in enumerate(_DAYS)},
        "volume": {
            label: subset(tier == i, slice(None))
            for i, label in enumerate(("lower", "middle", "upper"))
        },
        "origins": {
            str(f.origin): subset(slice(i * len(f.titles), (i + 1) * len(f.titles)), slice(None))
            for i, f in enumerate(folds)
        },
        "rosters": {str(f.origin): f.titles for f in folds},
    }


def main() -> None:
    """Run both panels separately, failing closed if any challenger drops a case."""
    import torch

    torch.set_num_threads(2)
    settings = Settings()
    lab = settings.data_dir / "lab"
    weights = lab / "weights"
    benchmark_weights.prepare(weights)
    groups: dict[str, list[_Fold]] = {}
    hashes = {}
    for name, origins in {
        "panel": [date(2016, m, 15) for m in (2, 5, 8, 11)] + [date(2017, m, 15) for m in (2, 5)],
        "forward": [date(2026, 11, 27), date(2026, 12, 3)],
    }.items():
        meta = json.loads((lab / f"{name}.json").read_text())
        selection = date.fromisoformat(
            meta["selection_end" if name == "panel" else "selection_through"]
        )
        path = lab / f"{name}.parquet"
        hashes[name] = panel._sha256(path)
        data = tournament._read(path)
        groups[name] = [_fold(data, origin, selection) for origin in origins]
        del data
    folds = [f for group in groups.values() for f in group]
    predictions = _pretrained(weights, np.vstack([f.history for f in folds]))
    gc.collect()
    for fn, label in ((_pulse, "WikiPulse"), (_nhits, "N-HiTS")):
        predictions[label] = np.vstack([fn(f) for f in folds])
    baselines = [_classical(f) for f in folds]
    for name in baselines[0]:
        predictions[name] = np.vstack([b[name] for b in baselines])
    report: Report = {
        "context": _CONTEXT,
        "nhitsSteps": _STEPS,
        "seed": _SEED,
        "selection": "12 titles by hash per trailing 28-day median tertile; complete histories.",
        "panels": hashes,
        "weights": {key: desc[1] for key, desc in benchmark_weights.WEIGHTS.items()},
        "libraries": {
            key: version(key)
            for key in (
                "torch",
                "neuralforecast",
                "chronos-forecasting",
                "timesfm",
                "lightgbm",
                "statsmodels",
            )
        },
        "code": {
            Path(src).name: panel._sha256(Path(src))
            for src in (__file__, pulse_model.__file__, tournament.__file__)
        },
    }
    offset = 0
    for name, group in groups.items():
        end = offset + sum(len(f.titles) for f in group)
        report[name] = _summarize(group, {key: v[offset:end] for key, v in predictions.items()})
        offset = end
        logging.getLogger(__name__).info("%s: %s", name, report[name]["models"])
    _write(settings.reports_dir / "challengers.json", report)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
