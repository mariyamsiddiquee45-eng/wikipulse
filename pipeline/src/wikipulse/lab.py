"""Run one isolated offline comparison per process; never replace the daily models."""

import argparse
import json
import logging
import resource
from pathlib import Path
from time import perf_counter


def experiment(root: Path, name: str) -> None:
    """Record end-to-end resource use separately from per-model fit timings."""
    started = perf_counter()
    output = root / "data/reports/lab"
    output.mkdir(parents=True, exist_ok=True)
    if name in ("panel", "forward"):
        from wikipulse.tournament import run

        result = run(root / "data/lab" / f"{name}.parquet", output / name)
        logging.info("Selected on validation: %s", result["validation"]["selected"])
    elif name == "classification":
        from wikipulse import label_lab

        label_lab.run(root, output)
    elif name == "anomalies":
        from wikipulse import anomaly_lab

        anomaly_lab.run(root, output)
    elif name == "semantics":
        from wikipulse import semantics

        semantics.run(root, output)
    else:
        raise ValueError(name)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    stats = {
        "seconds": round(perf_counter() - started, 3),
        "max_rss_mib": round(usage.ru_maxrss / 1024, 1),
        "user_cpu_seconds": round(usage.ru_utime, 3),
        "system_cpu_seconds": round(usage.ru_stime, 3),
    }
    (output / f"{name}-cost.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    logging.info("%s: %s", name, stats)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "task", choices=["forward", "panel", "classification", "anomalies", "semantics"]
    )
    experiment(Path(__file__).resolve().parents[3], parser.parse_args().task)
