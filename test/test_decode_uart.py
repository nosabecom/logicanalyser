"""Synthetic unit tests for scripts/decode_uart.py.

These are SOFTWARE tests on synthetic UART traces (NOT hardware evidence).
They verify valid 8N1 decoding at 9600 & 19200 baud, back-to-back frames,
idle gaps, 32-bit micros() wraparound, framing errors, and truncated/malformed input.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import decode_uart  # noqa: E402


def synthesize_uart_events(
    payload: list[int],
    baud: int,
    start_us: int = 1000,
    idle_gaps_after: dict[int, int] | None = None,
    bad_stop_indices: set[int] | None = None,
) -> list[tuple[int, int]]:
    """Build synthetic (level, time_us) edges for a UART 8N1 transmission."""
    bit_us = 1_000_000.0 / baud
    gaps = idle_gaps_after or {}
    bad_stops = bad_stop_indices or set()

    events: list[tuple[int, int]] = []
    cur_level = 1  # UART idle HIGH
    t = float(start_us)

    def set_level(new_level: int, at_t: float) -> None:
        nonlocal cur_level
        if new_level != cur_level:
            events.append((new_level, int(round(at_t)) & 0xFFFFFFFF))
            cur_level = new_level

    for idx, byte_val in enumerate(payload):
        # Start bit (0)
        set_level(0, t)
        t += bit_us

        # 8 data bits, LSB first
        for bit_idx in range(8):
            bit = (byte_val >> bit_idx) & 1
            set_level(bit, t)
            t += bit_us

        # Stop bit (normally 1; forced 0 if testing framing error)
        stop_level = 0 if idx in bad_stops else 1
        set_level(stop_level, t)
        t += bit_us

        # Optional idle-HIGH gap
        gap_bits = gaps.get(idx, 0)
        if gap_bits > 0:
            set_level(1, t)
            t += gap_bits * bit_us

    # Return to idle HIGH after final frame unless final byte intentionally left LOW
    if payload and (len(payload) - 1) not in bad_stops:
        set_level(1, t)

    return events


class TestDecodeUart(unittest.TestCase):
    """Focused software tests for UART 8N1 decoding."""

    def test_valid_frames_9600_and_19200_with_gaps_and_stress_bytes(self) -> None:
        payload = [0x00, 0xFF, 0x55, 0xAA, ord("H"), ord("i"), 0x01, 0x80, 0x0A]
        for baud in (9600, 19200):
            events = synthesize_uart_events(
                payload,
                baud=baud,
                idle_gaps_after={2: 5, 5: 3},
            )
            frames = decode_uart.decode_uart(1, events, baud=baud, init_time_us=500)
            self.assertEqual([f.value for f in frames], payload)
            self.assertTrue(all(not f.framing_error for f in frames))
            self.assertTrue(all(not f.truncated for f in frames))

    def test_32bit_micros_rollover_wraparound(self) -> None:
        payload = [0x55, 0xAA, ord("O"), ord("K")]
        near_wrap = 0xFFFFFFFF - 1500
        events = synthesize_uart_events(payload, baud=19200, start_us=near_wrap)
        frames = decode_uart.decode_uart(
            1, events, baud=19200, init_time_us=near_wrap - 200
        )
        self.assertEqual([f.value for f in frames], payload)
        self.assertTrue(all(not f.framing_error for f in frames))

    def test_framing_error_detected_explicitly(self) -> None:
        # Force stop bit = 0 on byte 0 (0x55), then return HIGH for 2 idle bits,
        # then send a valid byte 1 (0x41 = 'A').
        events = synthesize_uart_events(
            [0x55, 0x41],
            baud=9600,
            idle_gaps_after={0: 2},
            bad_stop_indices={0},
        )
        frames = decode_uart.decode_uart(1, events, baud=9600, init_time_us=500)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].value, 0x55)
        self.assertTrue(frames[0].framing_error)
        self.assertFalse(frames[0].truncated)
        self.assertEqual(frames[1].value, 0x41)
        self.assertFalse(frames[1].framing_error)

    def test_truncated_incomplete_frame_detected(self) -> None:
        # Line drops LOW at t=1000 and capture ends with no rising edge (truncated!)
        events = [(0, 1000)]
        frames = decode_uart.decode_uart(1, events, baud=9600, init_time_us=500)
        self.assertEqual(len(frames), 1)
        self.assertTrue(frames[0].truncated)
        self.assertTrue(frames[0].framing_error)

    def test_empty_capture_returns_zero_frames(self) -> None:
        frames = decode_uart.decode_uart(1, [], baud=9600, init_time_us=500)
        self.assertEqual(frames, [])

    def test_csv_roundtrip_and_malformed_csv_error(self) -> None:
        payload = [0x00, 0xFF, 0x55, 0xAA]
        events = synthesize_uart_events(payload, baud=19200, start_us=2000)

        with tempfile.TemporaryDirectory() as tmp:
            good_csv = Path(tmp) / "good.csv"
            lines = [
                "# init_reading,1",
                "# init_time_us,1000",
                f"# transitions,{len(events)}",
                "# stop_reason,STOPPED",
                "# time_units,micros",
                "index,level,time",
            ]
            for i, (lvl, ts) in enumerate(events):
                lines.append(f"{i},{lvl},{ts}")
            lines.append("#END_CSV")
            good_csv.write_text("\n".join(lines) + "\n", encoding="utf-8")

            meta, frames = decode_uart.decode_csv_file(good_csv, baud=19200)
            self.assertEqual(meta["init_reading"], "1")
            self.assertEqual([f.value for f in frames], payload)

            bad_csv = Path(tmp) / "bad.csv"
            bad_csv.write_text("not a valid csv capture\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                decode_uart.load_csv(bad_csv)


if __name__ == "__main__":
    unittest.main()
