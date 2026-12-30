"""Synthetic unit tests for scripts/capture_csv.py and scripts/decode_uart.py.

These are SOFTWARE tests on synthetic UART traces (NOT hardware evidence).
They verify valid 8N1 decoding at 9600 & 19200 baud, back-to-back frames,
idle gaps, 32-bit micros() rollover via load_capture, framing errors,
LOW and HIGH mid-frame truncations, short LOW glitches, and strict CSV validation.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import board_io  # noqa: E402
from capture_csv import Capture, Edge, load_capture  # noqa: E402
import decode_uart  # noqa: E402
import plot_waveform  # noqa: E402


def synthesize_uart_capture(
    payload: list[int],
    baud: int,
    start_us: int = 500,
    idle_gaps_after: dict[int, int] | None = None,
    bad_stop_indices: set[int] | None = None,
    extra_tail_us: int = 500,
) -> Capture:
    """Build a synthetic Capture (relative timestamps) for a UART 8N1 burst."""
    bit_us = 1_000_000.0 / baud
    gaps = idle_gaps_after or {}
    bad_stops = bad_stop_indices or set()

    edges: list[Edge] = []
    cur_level = 1  # UART idle HIGH
    t = float(start_us)

    def set_level(new_level: int, at_t: float) -> None:
        nonlocal cur_level
        if new_level != cur_level:
            edges.append(Edge(level=new_level, time_us=int(round(at_t))))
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

    if payload and (len(payload) - 1) not in bad_stops:
        set_level(1, t)

    duration_us = int(round(t)) + extra_tail_us
    return Capture(
        initial_level=1,
        duration_us=duration_us,
        stop_reason="STOPPED",
        edges=edges,
    )


def write_capture_csv(
    path: Path,
    capture: Capture,
    initial_time_us: int = 1000,
    include_end_marker: bool = True,
    override_transitions: int | None = None,
) -> None:
    """Serialize a Capture to ESP32 CSV format (supporting 32-bit wraparound)."""
    end_time_us = (initial_time_us + capture.duration_us) & 0xFFFFFFFF
    count = (
        len(capture.edges)
        if override_transitions is None
        else override_transitions
    )
    lines = [
        f"# initial_level,{capture.initial_level}",
        f"# initial_time_us,{initial_time_us}",
        f"# end_time_us,{end_time_us}",
        f"# transitions,{count}",
        f"# stop_reason,{capture.stop_reason}",
        "index,level,time_us",
    ]
    for i, edge in enumerate(capture.edges):
        raw_t = (initial_time_us + edge.time_us) & 0xFFFFFFFF
        lines.append(f"{i},{edge.level},{raw_t}")
    if include_end_marker:
        lines.append("# END_CSV")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestDecodeUart(unittest.TestCase):
    """Focused software tests for CSV loading and UART 8N1 decoding."""

    def test_valid_frames_9600_and_19200_with_gaps_and_stress_bytes(self) -> None:
        payload = [0x00, 0xFF, 0x55, 0xAA, ord("H"), ord("i"), 0x01, 0x80, 0x0A]
        for baud in (9600, 19200):
            cap = synthesize_uart_capture(
                payload, baud=baud, idle_gaps_after={2: 5, 5: 3}
            )
            frames = decode_uart.decode_uart(cap, baud=baud)
            self.assertEqual([f.value for f in frames], payload)
            self.assertTrue(all(not f.framing_error for f in frames))
            self.assertTrue(all(not f.truncated for f in frames))

    def test_32bit_micros_rollover_through_load_capture(self) -> None:
        payload = [0x55, 0xAA, ord("O"), ord("K")]
        cap = synthesize_uart_capture(payload, baud=19200, start_us=200)
        near_wrap = 0xFFFFFFFF - 1200

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "rollover.csv"
            write_capture_csv(csv_path, cap, initial_time_us=near_wrap)
            loaded = load_capture(csv_path)

        frames = decode_uart.decode_uart(loaded, baud=19200)
        self.assertEqual([f.value for f in frames], payload)
        self.assertTrue(all(not f.framing_error and not f.truncated for f in frames))

    def test_framing_error_detected_and_distinct_from_truncation(self) -> None:
        cap = synthesize_uart_capture(
            [0x55, 0x41],
            baud=9600,
            idle_gaps_after={0: 2},
            bad_stop_indices={0},
        )
        frames = decode_uart.decode_uart(cap, baud=9600)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].value, 0x55)
        self.assertTrue(frames[0].framing_error)
        self.assertFalse(frames[0].truncated)
        self.assertEqual(frames[1].value, 0x41)
        self.assertFalse(frames[1].framing_error)
        self.assertFalse(frames[1].truncated)

    def test_truncated_frame_ending_low(self) -> None:
        cap = Capture(
            initial_level=1,
            duration_us=1200,
            stop_reason="STOPPED",
            edges=[Edge(level=0, time_us=1000)],
        )
        frames = decode_uart.decode_uart(cap, baud=9600)
        self.assertEqual(len(frames), 1)
        self.assertIsNone(frames[0].value)
        self.assertTrue(frames[0].truncated)
        self.assertFalse(frames[0].framing_error)
        self.assertEqual(decode_uart.format_hex(frames), "--")

    def test_truncated_frame_ending_high_does_not_invent_byte(self) -> None:
        # 0x55 followed by 0x41 ('A'), cut off mid-second-byte while line is HIGH.
        full = synthesize_uart_capture([0x55, 0x41], baud=19200, start_us=500)
        # Cut right after the rising edge of bit 6 of 0x41 (line ends HIGH, before stop bit)
        cut_edges = full.edges[:14]
        self.assertEqual(cut_edges[-1].level, 1)
        cut_cap = Capture(
            initial_level=1,
            duration_us=cut_edges[-1].time_us,
            stop_reason="DONE",
            edges=cut_edges,
        )
        frames = decode_uart.decode_uart(cut_cap, baud=19200)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].value, 0x55)
        self.assertFalse(frames[0].truncated)
        self.assertIsNone(frames[1].value)
        self.assertTrue(frames[1].truncated)
        self.assertFalse(frames[1].framing_error)

    def test_short_low_glitch_ignored_before_valid_byte(self) -> None:
        # 5 us LOW glitch at t=100..105 before a clean 0x41 ('A') at t=500
        clean = synthesize_uart_capture([0x41], baud=19200, start_us=500)
        glitched = Capture(
            initial_level=1,
            duration_us=clean.duration_us,
            stop_reason="STOPPED",
            edges=[Edge(0, 100), Edge(1, 105)] + clean.edges,
        )
        frames = decode_uart.decode_uart(glitched, baud=19200)
        self.assertEqual([f.value for f in frames], [0x41])
        self.assertFalse(frames[0].framing_error)
        self.assertFalse(frames[0].truncated)

    def test_late_glitch_before_capture_end_is_ignored(self) -> None:
        cap = Capture(
            initial_level=1,
            duration_us=120,
            stop_reason="STOPPED",
            edges=[Edge(0, 100), Edge(1, 105)],
        )
        frames = decode_uart.decode_uart(cap, baud=19200)
        self.assertEqual(frames, [])

    def test_empty_capture_returns_zero_frames(self) -> None:
        cap = Capture(
            initial_level=1,
            duration_us=5000,
            stop_reason="TIMEOUT",
            edges=[],
        )
        self.assertEqual(decode_uart.decode_uart(cap, baud=9600), [])

    def test_csv_strict_validation_catches_corruption(self) -> None:
        cap = synthesize_uart_capture([0x00, 0xFF, 0x55], baud=19200, start_us=200)

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Valid round-trip
            good = Path(tmp) / "good.csv"
            write_capture_csv(good, cap)
            loaded = load_capture(good)
            self.assertEqual(loaded, cap)

            # 2. Cut-off CSV missing '# END_CSV'
            no_end = Path(tmp) / "no_end.csv"
            write_capture_csv(no_end, cap, include_end_marker=False)
            with self.assertRaises(ValueError):
                load_capture(no_end)

            # 3. Header transitions count mismatch
            bad_count = Path(tmp) / "bad_count.csv"
            write_capture_csv(
                bad_count, cap, override_transitions=len(cap.edges) + 1
            )
            with self.assertRaises(ValueError):
                load_capture(bad_count)

            # 4. Non-alternating level
            non_alt = Path(tmp) / "non_alt.csv"
            non_alt.write_text(
                "# initial_level,1\n"
                "# initial_time_us,1000\n"
                "# end_time_us,2000\n"
                "# transitions,1\n"
                "# stop_reason,STOPPED\n"
                "index,level,time_us\n"
                "0,1,1100\n"
                "# END_CSV\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_capture(non_alt)

            # 5. Timestamp exceeds capture duration
            past_end = Path(tmp) / "past_end.csv"
            past_end.write_text(
                "# initial_level,1\n"
                "# initial_time_us,1000\n"
                "# end_time_us,1500\n"
                "# transitions,1\n"
                "# stop_reason,STOPPED\n"
                "index,level,time_us\n"
                "0,0,1600\n"
                "# END_CSV\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_capture(past_end)


class FakeSerialPort:
    """Minimal in-memory serial port stub for testing board_io helpers."""

    def __init__(self, initial_lines: list[bytes] | None = None, on_write=None) -> None:
        self._rx = list(initial_lines or [])
        self._on_write = on_write
        self.written: list[bytes] = []

    def write(self, data: bytes) -> int:
        self.written.append(data)
        if self._on_write is not None:
            self._rx.extend(self._on_write(data))
        return len(data)

    def flush(self) -> None:
        pass

    def readline(self) -> bytes:
        return self._rx.pop(0) if self._rx else b""

    def reset_input_buffer(self) -> None:
        self._rx.clear()


class TestBoardIoAndPlotter(unittest.TestCase):
    """Software tests for serial handshake helpers and waveform window math."""

    def test_read_until_raises_on_board_error_and_timeout(self) -> None:
        err_port = FakeSerialPort([
            b"Error: target transitions must be 1..1024.\n",
            b"Awaiting Command... Type h to get cmd list.\n",
        ])
        with self.assertRaises(RuntimeError):
            board_io.read_until(err_port, (board_io.PROMPT_TOKEN,), max_wait=0.2)

        silent_port = FakeSerialPort([])
        with self.assertRaises(TimeoutError):
            board_io.read_until(silent_port, (board_io.PROMPT_TOKEN,), max_wait=0.05)

    def test_wait_for_boards_works_when_esp32_does_not_reboot(self) -> None:
        uno = FakeSerialPort([
            b"Uno Timer1 Generator Ready!\n",
            b"Awaiting Command... Type h to get cmd list.\n",
        ])
        # ESP32 sends nothing on port open, and only responds when sent 'x\n'
        esp32 = FakeSerialPort(
            [],
            on_write=lambda data: (
                [
                    b"Not capturing.\n",
                    b"Awaiting Command... Type h to get cmd list.\n",
                ]
                if data == b"x\n"
                else []
            ),
        )
        board_io.wait_for_boards(esp32, uno, max_wait=0.5)
        self.assertEqual(esp32.written, [b"x\n"])

    def test_plot_window_clamps_and_keeps_final_done_edge(self) -> None:
        # 1-edge DONE capture: initial=1 for 200 us, drops to 0 at t=200 (duration=200)
        cap = Capture(
            initial_level=1,
            duration_us=200,
            stop_reason="DONE",
            edges=[Edge(level=0, time_us=200)],
        )
        origin_us, start_us, end_us = plot_waveform.resolve_window(cap, None, None)
        self.assertEqual(origin_us, 200)
        self.assertLess(start_us, 0.0)
        self.assertEqual(end_us, 0.0)

        # Requested out-of-range window must clamp to [-200, 0]
        _, clamped_s, clamped_e = plot_waveform.resolve_window(cap, -9999, 9999)
        self.assertEqual(clamped_s, -200.0)
        self.assertEqual(clamped_e, 0.0)

        # draw_waveform must include the final DONE edge at t=200 (rel t=0)
        fig, ax = plot_waveform.plt.subplots()
        times, levels = plot_waveform.draw_waveform(ax, cap, start_us, end_us, origin_us)
        plot_waveform.plt.close(fig)
        self.assertEqual(times[-1], 0.0)
        self.assertEqual(levels[-1], 0)


if __name__ == "__main__":
    unittest.main()
