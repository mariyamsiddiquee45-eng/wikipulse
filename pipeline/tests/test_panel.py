from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest

from wikipulse import panel


def _prefix(views: int) -> bytes:
    return b",".join([str(views).encode()] * panel.PREFIX_DAYS)


def _line(index: int, views: int, later: bytes = b"0") -> bytes:
    suffix = b",".join([later] * (panel.DAYS - panel.PREFIX_DAYS))
    return b"T%d:2015-07-01 00-00-00:" % index + _prefix(views) + b"," + suffix + b"\r\n"


def test_only_complete_all_access_english_articles_can_supply_names() -> None:
    pages = [
        "A_film:_Part_II_en.wikipedia.org_all-access_all-agents",
        "A_film:_Part_II_en.wikipedia.org_desktop_all-agents",
        "A_film:_Part_II_en.wikipedia.org_mobile-web_all-agents",
        "A_film:_Part_II_en.wikipedia.org_all-access_spider",
        "Main_Page_en.wikipedia.org_all-access_all-agents",
        "Special:Search_en.wikipedia.org_all-access_all-agents",
        "Another_de.wikipedia.org_all-access_all-agents",
        "Incomplete_en.wikipedia.org_all-access_all-agents",
    ]
    frame = pd.DataFrame([[i] * panel.PREFIX_DAYS for i in range(len(pages))], index=pages)
    frame.iloc[-1, 0] = float("nan")
    assert panel._titles(frame) == {_prefix(0): "A_film:_Part_II"}


def test_ambiguous_or_unmatched_prefix_is_not_attributed() -> None:
    pages = [f"{name}_en.wikipedia.org_all-access_all-agents" for name in ("A", "B", "C")]
    frame = pd.DataFrame([[i] * panel.PREFIX_DAYS for i in [4, 4, 5]], index=pages)
    assert panel._titles(frame) == {_prefix(5): "C"}
    lines = [_line(1, 5, b"9"), _line(2, 5), _line(3, 5, b"1")]
    assert not panel._match(lines, {_prefix(5): "C", _prefix(7): "D"})


def test_future_growth_missingness_and_source_order_do_not_change_selection() -> None:
    names = {_prefix(10): "Winner", _prefix(9): "Late"}
    lines = [_line(1, 9, b"100000"), _line(2, 10, b"?")]
    matched = panel._match(lines, names)
    assert list(panel._cohort(matched, 1)) == ["Winner"]
    swapped = panel._match([_line(1, 10), _line(2, 9, b"?")], names)
    assert list(panel._cohort(swapped, 1)) == ["Winner"]
    with pytest.raises(ValueError, match="cohort"):
        panel._cohort(matched, 3)


def test_scientific_notation_does_not_mask_duplicate_matches() -> None:
    names = {_prefix(100000): "Example"}
    encoded = _line(1, 100000, b"1e+05").replace(b"100000", b"1e+05")
    assert panel._match([encoded], names)["Example"].endswith(b",100000")
    assert not panel._match([encoded, _line(2, 100000)], names)
    with pytest.raises(ValueError, match="fractional"):
        panel._match([_line(1, 100000, b"3e-1")], names)


def test_wrong_start_or_truncated_series_cannot_shift_calendar() -> None:
    names = {_prefix(5): "Example"}
    with pytest.raises(ValueError, match="timestamp"):
        panel._match([_line(1, 5).replace(b"07-01", b"07-02")], names)
    with pytest.raises(ValueError, match="length"):
        panel._match([_line(1, 5).rstrip().rsplit(b",", 1)[0]], names)


def test_missing_cells_are_gaps_and_recorded_zero_is_a_row(tmp_path: Path) -> None:
    path = tmp_path / "panel.parquet"
    rows = {"Example": b",".join([b"?", b"0", b"42"] + [b"?"] * (panel.DAYS - 3))}
    stats = panel._write_panel(path, rows)
    frame = pd.read_parquet(path)
    assert frame.to_dict("records") == [
        {"article": "Example", "day": panel.START + timedelta(days=1), "views": 0},
        {"article": "Example", "day": panel.START + timedelta(days=2), "views": 42},
    ]
    assert stats["missing"] == panel.DAYS - 2
    assert stats["zeros"] == 1


def test_negative_counts_cannot_be_treated_as_missing(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="negative"):
        panel._write_panel(tmp_path / "panel.parquet", {"Example": b",".join([b"-1"] * panel.DAYS)})
