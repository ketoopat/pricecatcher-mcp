"""Malaysian national and state holidays, used only to label gaps in the data.

Never used to calculate a number (contract C6). Source: the `holidays` library
(pinned in pyproject.toml), corrected by config/holiday_overrides.csv.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import holidays

# State names as they appear in lookup_premise, mapped to the library's codes.
STATE_CODES = {
    "Johor": "01", "Kedah": "02", "Kelantan": "03", "Melaka": "04",
    "Negeri Sembilan": "05", "Pahang": "06", "Pulau Pinang": "07", "Perak": "08",
    "Perlis": "09", "Selangor": "10", "Terengganu": "11", "Sabah": "12",
    "Sarawak": "13", "W.P. Kuala Lumpur": "14", "W.P. Labuan": "15", "W.P. Putrajaya": "16",
}

DEFAULT_OVERRIDES = Path(__file__).resolve().parents[2] / "config" / "holiday_overrides.csv"


def holiday_calendar(years: list[int], overrides: Path | None = DEFAULT_OVERRIDES) -> dict[tuple[str, date], str]:
    """{(state, day): holiday name} for every state and year given."""
    cal: dict[tuple[str, date], str] = {}
    for state, code in STATE_CODES.items():
        for day, name in holidays.country_holidays("MY", subdiv=code, years=years).items():
            cal[(state, day)] = name
    if overrides and overrides.exists():
        with overrides.open(newline="") as f:
            for row in csv.DictReader(f):
                day = date.fromisoformat(row["date"].strip())
                if day.year not in years:
                    continue
                states = list(STATE_CODES) if row["state"].strip() == "ALL" else [row["state"].strip()]
                for state in states:
                    if row["action"].strip() == "remove":
                        cal.pop((state, day), None)
                    else:
                        cal[(state, day)] = row["name"].strip()
    return cal
