"""Recreate the frozen forward forecasts; attach no later observation to earlier predictions."""

import hashlib
import json
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np

from wikipulse import tournament as t


def publish(root: Path) -> None:
    """Use earlier validation settings, not test metrics, to reconstruct both trees."""
    data = root / "data"
    panel = data / "lab/forward.parquet"
    reports = data / "reports/lab/forward"
    spec = json.loads((reports / "forecast.json").read_text())
    with panel.open("rb") as stream:
        if spec["panel"]["sha256"] != hashlib.file_digest(stream, "sha256").hexdigest():
            raise ValueError("The panel changed. Re-run the forward comparison first.")
    validation = spec["validation"]
    weights = validation["weights"]
    if validation["selected"] != "Ensemble" or set(weights) != {"LightGBM", "XGBoost"}:
        raise ValueError("The validated two-tree ensemble was not selected for this sample.")
    source = t._read(panel)
    n = len(source.dates)
    history = t._history(source)
    train, rows, scope = t._range(history, n - t._CAL - t._TEST, n)
    mask = rows.day >= n - t._TEST
    change = (np.log1p(train.actual) - np.log1p(train.baselines["Yesterday"])).astype(np.float32)
    previous = np.log1p(rows.baselines["Yesterday"])
    predicted = np.zeros_like(previous)
    models = data / "models/lab"
    models.mkdir(exist_ok=True, parents=True)
    start = perf_counter()
    for name, weight in weights.items():
        params = validation["grid"][validation["chosen_indices"][name]]
        model = t._tree(name, params).fit(train.x, change)
        if name == "LightGBM":
            model.booster_.save_model(str(models / "forward-lightgbm.txt"))
            shift = model.booster_.predict(rows.x, num_threads=2)
        else:
            model.save_model(models / "forward-xgboost.json")
            shift = model.predict(rows.x)
        predicted += weight * np.expm1(np.maximum(0, previous + shift))
    elapsed = perf_counter() - start
    score = t._metrics(rows.actual[mask], predicted[mask])
    expected = spec["test"]["metrics"]["Ensemble"]["mae"]
    if not np.isclose(score["mae"], expected, rtol=1e-7):
        raise ValueError("Replayed estimates differ from the recorded ensemble.")
    peak = rows.actual >= np.maximum(100, 3 * rows.baselines["Seasonal median"])
    radius = t._interval(rows.actual, predicted, mask, peak, 0.8)["log_radius"]
    output: dict[str, list[dict[str, Any]]] = {}
    for k in np.flatnonzero(mask):
        center = np.log1p(predicted[k])
        title = source.titles[rows.page[k]]
        output.setdefault(title, []).append(
            {
                "day": source.dates[rows.day[k]].date().isoformat(),
                "actual": int(rows.actual[k]),
                "expected": round(float(predicted[k])),
                "lower": round(float(np.expm1(max(0, center - radius)))),
                "upper": round(float(np.expm1(center + radius))),
            }
        )
    result = {
        "selection_through": source.dates[-t._TEST - 1].date().isoformat(),
        "fit_through": scope["fit_through"],
        "fit_predict_save_seconds": elapsed,
        "metrics": score,
        "pages": output,
    }
    (reports / "followup.json").write_text(json.dumps(result, allow_nan=False) + "\n")
    print(f"{len(output)} titles, {score['rows']} matched forecasts, MAE {score['mae']:.2f}")


if __name__ == "__main__":
    publish(Path(__file__).resolve().parents[3])
