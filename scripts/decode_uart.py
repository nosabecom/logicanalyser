"""Host-side UART 8N1 decoder for ESP32 Logic Analyzer CSV exports.

Reads a CSV capture produced by the ESP32 firmware (`c` command), reconstructs
the wire level at each 8N1 bit center from actual captured edges/timestamps,
and reports decoded bytes, ASCII preview, framing errors, and truncated frames.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UartFrame:
    """One decoded UART 8N1 frame."""

    value: int
    start_time_us: int
    stop_bit: int
    framing_error: bool
    truncated: bool


def load_csv(path: str | Path) -> tuple[dict[str, str], list[tuple[int, int]]]:
    """Load metadata and (level, time_us) events from an ESP32 CSV capture."""
    meta: dict[str, str] = {}
    events: list[tuple[int, int]] = []
    saw_header = False

    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            if line in ("#END_CSV", "# END_CSV"):
                break
            if line.startswith("#"):
                body = line[1:].strip()
                if "," in body:
                    key, val = body.split(",", 1)
                    meta[key.strip()] = val.strip()
                continue
            if line.startswith("index,"):
                saw_header = True
                continue

            parts = line.split(",")
            if len(parts) != 3:
                raise ValueError(f"Malformed CSV row: {line!r}")
            level = int(parts[1])
            time_us = int(parts[2])
            if level not in (0, 1):
                raise ValueError(f"Invalid logic level {level} in row: {line!r}")
            events.append((level, time_us))

    if "init_reading" not in meta and "initial_level" not in meta:
        raise ValueError("Missing '# init_reading,<0|1>' metadata in CSV.")
    if not saw_header:
        raise ValueError("Missing 'index,level,time' header row in CSV.")

    return meta, events


def unwrap_timestamps(
    init_time_us: int,
    events: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Unwrap 32-bit unsigned micros() timestamps into monotonic integers."""
    unwrapped: list[tuple[int, int]] = []
    prev_raw = init_time_us & 0xFFFFFFFF
    accum = init_time_us

    for level, raw_t in events:
        delta = (raw_t - prev_raw) & 0xFFFFFFFF
        accum += delta
        unwrapped.append((level, accum))
        prev_raw = raw_t & 0xFFFFFFFF

    return unwrapped


def level_at(
    target_t: float,
    init_level: int,
    events: list[tuple[int, int]],
) -> int:
    """Return the wire logic level (0 or 1) held at timestamp target_t."""
    level = init_level
    for ev_level, ev_time in events:
        if ev_time <= target_t:
            level = ev_level
        else:
            break
    return level


def decode_uart(
    init_level: int,
    events: list[tuple[int, int]],
    baud: int,
    init_time_us: int = 0,
) -> list[UartFrame]:
    """Decode UART 8N1 (idle HIGH, LSB first) frames from edge timestamps."""
    if baud <= 0:
        raise ValueError(f"Baud rate must be positive, got {baud}")
    if not events:
        return []

    unwrapped = unwrap_timestamps(init_time_us, events)
    bit_us = 1_000_000.0 / baud
    last_event_t = unwrapped[-1][1]

    frames: list[UartFrame] = []
    prev_level = init_level
    next_allowed_start = -1.0

    for idx, (level, t_edge) in enumerate(unwrapped):
        is_falling = prev_level == 1 and level == 0
        prev_level = level

        if not is_falling or t_edge < next_allowed_start:
            continue

        # Found a Start bit falling edge at t_edge.
        # Sample 8 data bits at bit centers: +1.5, +2.5, ..., +8.5 bit periods.
        byte_val = 0
        for bit_idx in range(8):
            sample_t = t_edge + (1.5 + bit_idx) * bit_us
            bit_val = level_at(sample_t, init_level, unwrapped)
            byte_val |= bit_val << bit_idx

        # Sample Stop bit at +9.5 bit periods (must be HIGH = 1 for valid 8N1).
        stop_sample_t = t_edge + 9.5 * bit_us
        stop_bit = level_at(stop_sample_t, init_level, unwrapped)

        # If the stop bit reads LOW:
        # - If no further transitions exist after stop_sample_t, the capture
        #   ended mid-frame while the line was still LOW -> truncated frame.
        # - Otherwise the line truly stayed LOW through the stop bit -> framing error.
        has_later_edge = stop_sample_t <= last_event_t
        truncated = (stop_bit == 0) and (not has_later_edge)
        framing_error = stop_bit != 1

        frames.append(
            UartFrame(
                value=byte_val,
                start_time_us=events[idx][1],
                stop_bit=stop_bit,
                framing_error=framing_error,
                truncated=truncated,
            )
        )

        # Ignore internal data edges; allow next Start bit from stop-bit center.
        next_allowed_start = stop_sample_t

    return frames


def decode_csv_file(
    path: str | Path,
    baud: int,
) -> tuple[dict[str, str], list[UartFrame]]:
    """Load an ESP32 CSV file and decode its UART 8N1 frames."""
    meta, events = load_csv(path)
    init_key = "init_reading" if "init_reading" in meta else "initial_level"
    init_level = int(meta[init_key])
    init_time_us = int(meta.get("init_time_us", meta.get("initial_time_us", "0")))
    frames = decode_uart(init_level, events, baud, init_time_us=init_time_us)
    return meta, frames


def format_ascii(byte_vals: list[int]) -> str:
    """Render printable ASCII bytes cleanly and replace non-printable with '.'."""
    return "".join(chr(b) if 32 <= b <= 126 else "." for b in byte_vals)


def main() -> None:
    """CLI entrypoint for offline UART 8N1 decoding of a saved CSV capture."""
    parser = argparse.ArgumentParser(
        description="Decode UART 8N1 bytes from an ESP32 Logic Analyzer CSV file."
    )
    parser.add_argument("csv_path", help="Path to saved ESP32 CSV capture file")
    parser.add_argument(
        "--baud",
        type=int,
        required=True,
        help="Known UART baud rate (e.g. 9600 or 19200)",
    )
    parser.add_argument(
        "--expected-hex",
        default=None,
        help="Optional space-separated expected hex bytes for exact comparison",
    )
    args = parser.parse_args()

    meta, frames = decode_csv_file(args.csv_path, args.baud)
    byte_vals = [f.value for f in frames]
    framing_errors = sum(1 for f in frames if f.framing_error and not f.truncated)
    truncated_frames = sum(1 for f in frames if f.truncated)

    print(f"File: {args.csv_path}")
    print(f"Baud: {args.baud} (8N1, idle HIGH)")
    print(f"Metadata: {meta}")
    print(
        f"Decoded bytes: {len(frames)} | "
        f"Framing errors: {framing_errors} | "
        f"Truncated frames: {truncated_frames}"
    )
    print("HEX:   " + " ".join(f"{b:02X}" for b in byte_vals))
    print("ASCII: " + format_ascii(byte_vals))

    if args.expected_hex is not None:
        expected = [int(tok, 16) for tok in args.expected_hex.split()]
        exact_match = (
            byte_vals == expected
            and framing_errors == 0
            and truncated_frames == 0
        )
        print(f"Expected match ({len(expected)} bytes): {'PASS' if exact_match else 'FAIL'}")
        if not exact_match:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
