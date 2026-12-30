"""Host-side UART 8N1 decoder for ESP32 Logic Analyzer CSV captures.

Reads a saved capture exported via the ESP32 `c` command, reconstructs the wire
level at each 8N1 bit center from actual captured edge timestamps, and reports
decoded bytes, ASCII preview, framing errors, and truncated frames.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from capture_csv import Capture, load_capture


@dataclass(frozen=True)
class UartFrame:
    """One decoded UART 8N1 frame (value is None only when truncated)."""

    value: int | None
    start_time_us: int
    framing_error: bool
    truncated: bool


def level_at(target_us: float, capture: Capture) -> int:
    """Return the wire logic level (0 or 1) held at relative time target_us."""
    level = capture.initial_level
    for edge in capture.edges:
        if edge.time_us <= target_us:
            level = edge.level
        else:
            break
    return level


def decode_uart(capture: Capture, baud: int) -> list[UartFrame]:
    """Decode UART 8N1 (idle HIGH, LSB first) frames from a validated Capture."""
    if baud <= 0:
        raise ValueError(f"Baud rate must be positive, got {baud}")
    if not capture.edges:
        return []

    bit_us = 1_000_000.0 / baud
    frames: list[UartFrame] = []
    prev_level = capture.initial_level
    next_allowed_start = -1.0

    for edge in capture.edges:
        is_falling = prev_level == 1 and edge.level == 0
        prev_level = edge.level

        if not is_falling or edge.time_us < next_allowed_start:
            continue

        # Verify the start bit is still LOW at its midpoint (+0.5 bit) so a
        # brief LOW glitch is ignored instead of corrupting the frame stream.
        if level_at(edge.time_us + 0.5 * bit_us, capture) != 0:
            continue

        # If the stop-bit sample falls after the capture ended, this frame is
        # truncated (never invent a byte from post-capture wire levels).
        stop_sample_us = edge.time_us + 9.5 * bit_us
        if stop_sample_us > capture.duration_us:
            frames.append(
                UartFrame(
                    value=None,
                    start_time_us=edge.time_us,
                    framing_error=False,
                    truncated=True,
                )
            )
            break

        # Sample 8 data bits at bit centers: +1.5, +2.5, ..., +8.5 bit periods.
        byte_val = 0
        for bit_idx in range(8):
            sample_us = edge.time_us + (1.5 + bit_idx) * bit_us
            bit_val = level_at(sample_us, capture)
            byte_val |= bit_val << bit_idx

        # Sample the stop bit at +9.5 bit periods (must be HIGH = 1 for 8N1).
        stop_bit = level_at(stop_sample_us, capture)
        frames.append(
            UartFrame(
                value=byte_val,
                start_time_us=edge.time_us,
                framing_error=(stop_bit != 1),
                truncated=False,
            )
        )

        # Skip internal data edges; allow the next start bit from stop center.
        next_allowed_start = stop_sample_us

    return frames


def format_hex(frames: list[UartFrame]) -> str:
    """Render decoded frames in hex, marking truncated frames as '--'."""
    return " ".join(
        "--" if frame.value is None else f"{frame.value:02X}"
        for frame in frames
    )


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

    capture = load_capture(args.csv_path)
    frames = decode_uart(capture, args.baud)
    complete_bytes = [f.value for f in frames if f.value is not None]
    framing_errors = sum(1 for f in frames if f.framing_error)
    truncated_frames = sum(1 for f in frames if f.truncated)

    print(f"File: {args.csv_path}")
    print(f"Baud: {args.baud} (8N1, idle HIGH)")
    print(
        f"Capture: initial_level={capture.initial_level} | "
        f"edges={len(capture.edges)} | "
        f"duration_us={capture.duration_us} | "
        f"stop_reason={capture.stop_reason}"
    )
    print(
        f"Decoded frames: {len(frames)} ({len(complete_bytes)} complete) | "
        f"Framing errors: {framing_errors} | "
        f"Truncated frames: {truncated_frames}"
    )
    print("HEX:   " + format_hex(frames))
    print("ASCII: " + format_ascii(complete_bytes))

    if args.expected_hex is not None:
        expected = [int(tok, 16) for tok in args.expected_hex.split()]
        exact_match = (
            complete_bytes == expected
            and framing_errors == 0
            and truncated_frames == 0
        )
        print(
            f"Expected match ({len(expected)} bytes): "
            f"{'PASS' if exact_match else 'FAIL'}"
        )
        if not exact_match:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
