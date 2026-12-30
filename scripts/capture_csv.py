"""Shared CSV loader and data types for ESP32 Logic Analyzer captures.

Kept free of pyserial and hardware dependencies so the decoder, unit tests,
validation runners, and waveform plotter can all share one strict parser.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

UINT32_MASK = 0xFFFFFFFF
REQUIRED_META_KEYS = (
    "initial_level",
    "initial_time_us",
    "end_time_us",
    "transitions",
    "stop_reason",
)


class Edge(NamedTuple):
    """One logic-level transition measured in microseconds since capture start."""

    level: int
    time_us: int


@dataclass(frozen=True)
class Capture:
    """One validated single-channel capture with relative microsecond timestamps."""

    initial_level: int
    duration_us: int
    stop_reason: str
    edges: list[Edge]


def load_capture(path: str | Path) -> Capture:
    """Load and validate an ESP32 CSV capture, unwrapping 32-bit micros()."""
    meta: dict[str, str] = {}
    raw_rows: list[tuple[int, int, int]] = []
    saw_header = False
    saw_end_marker = False

    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            if line == "# END_CSV":
                saw_end_marker = True
                break
            if line.startswith("#"):
                body = line[1:].strip()
                if "," not in body:
                    raise ValueError(f"Malformed metadata line: {line!r}")
                key, val = body.split(",", 1)
                meta[key.strip()] = val.strip()
                continue
            if line == "index,level,time_us":
                saw_header = True
                continue
            if not saw_header:
                raise ValueError(f"Unexpected row before CSV header: {line!r}")

            parts = line.split(",")
            if len(parts) != 3:
                raise ValueError(f"Malformed CSV row: {line!r}")
            raw_rows.append((int(parts[0]), int(parts[1]), int(parts[2])))

    if not saw_header:
        raise ValueError("Missing 'index,level,time_us' header row in CSV.")
    if not saw_end_marker:
        raise ValueError("Truncated CSV: missing '# END_CSV' end marker.")

    missing = [key for key in REQUIRED_META_KEYS if key not in meta]
    if missing:
        raise ValueError(f"Missing required CSV metadata: {', '.join(missing)}")

    initial_level = int(meta["initial_level"])
    if initial_level not in (0, 1):
        raise ValueError(f"Invalid initial_level {initial_level}; expected 0 or 1.")

    initial_time_us = int(meta["initial_time_us"])
    end_time_us = int(meta["end_time_us"])
    expected_count = int(meta["transitions"])
    stop_reason = meta["stop_reason"]

    # Captures are bounded to <= 1 hour (< 71.58 min 32-bit micros() rollover),
    # so unsigned 32-bit subtraction yields exact monotonic offsets from start.
    duration_us = (end_time_us - initial_time_us) & UINT32_MASK

    if len(raw_rows) != expected_count:
        raise ValueError(
            f"Transition count mismatch: header says {expected_count}, "
            f"got {len(raw_rows)} rows."
        )

    edges: list[Edge] = []
    prev_level = initial_level
    prev_time_us = 0

    for expected_idx, (row_idx, level, raw_time_us) in enumerate(raw_rows):
        if row_idx != expected_idx:
            raise ValueError(
                f"Non-sequential row index {row_idx} (expected {expected_idx})."
            )
        if level not in (0, 1):
            raise ValueError(f"Invalid logic level {level} at row {row_idx}.")
        if level == prev_level:
            raise ValueError(
                f"Non-alternating level {level} at row {row_idx} "
                f"(previous level was also {prev_level})."
            )

        rel_time_us = (raw_time_us - initial_time_us) & UINT32_MASK
        if rel_time_us < prev_time_us:
            raise ValueError(
                f"Timestamp went backwards at row {row_idx}: "
                f"{rel_time_us} < {prev_time_us}."
            )
        if rel_time_us > duration_us:
            raise ValueError(
                f"Timestamp {rel_time_us} exceeds capture duration "
                f"{duration_us} at row {row_idx}."
            )

        edges.append(Edge(level=level, time_us=rel_time_us))
        prev_level = level
        prev_time_us = rel_time_us

    return Capture(
        initial_level=initial_level,
        duration_us=duration_us,
        stop_reason=stop_reason,
        edges=edges,
    )
