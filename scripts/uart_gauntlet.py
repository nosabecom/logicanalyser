"""Hardware UART 8N1 validation runner.

Drives the Freenove ESP32-WROVER analyzer (COM10) and ELEGOO Arduino Uno R3
Timer1 UART 8N1 transmitter (COM8) to capture and decode:
  - 9,600 baud:  10 bursts x 100 bytes = 1,000 payload bytes
  - 19,200 baud: 10 bursts x 100 bytes = 1,000 payload bytes

Exports every raw capture as CSV via the ESP32 `c` command, decodes offline
using scripts/decode_uart.py, verifies every byte and framing status against
the Uno's known payload (`k`), writes summary.json, and exits 1 on any failure.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import serial  # type: ignore[import-untyped]

from board_io import (
    DEFAULT_ESP32_PORT,
    DEFAULT_UNO_PORT,
    PROMPT_TOKEN,
    SERIAL_BAUD,
    git_version,
    read_until,
    send_command,
    wait_for_boards,
)
from capture_csv import load_capture
import decode_uart

UART_CONDITIONS = [
    ("uart_9600", 9600),
    ("uart_19200", 19200),
]


def fetch_expected_payload(uno: Any) -> list[int]:
    """Ask the Uno generator (`k`) for its exact 100-byte hex ground truth."""
    uno.reset_input_buffer()
    send_command(uno, "k")
    lines = read_until(uno, (PROMPT_TOKEN,), max_wait=3.0)
    for line in lines:
        if line.startswith("UART_HEX:"):
            hex_part = line.split("UART_HEX:", 1)[1].strip()
            return [int(tok, 16) for tok in hex_part.split()]
    raise RuntimeError(f"Could not read UART_HEX from Uno. Got: {lines}")


def run_trial(
    esp32: Any,
    uno: Any,
    label: str,
    baud_rate: int,
    trial: int,
    expected_bytes: list[int],
    out_dir: Path,
) -> dict[str, Any]:
    """Execute one capture -> CSV export -> offline decode UART trial."""
    esp32.reset_input_buffer()
    uno.reset_input_buffer()

    # 1. Arm ESP32 (samples initial_level = 1 on idle-HIGH line)
    send_command(esp32, "s", pause=0.02)
    read_until(esp32, ("Capturing...",), max_wait=2.0)
    time.sleep(0.05)

    # 2. Fire 100-byte UART 8N1 burst from Uno and wait for completion
    send_command(uno, f"u{baud_rate}", pause=0.02)
    read_until(uno, ("UART Burst Done!",), max_wait=5.0)
    read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)
    time.sleep(0.02)

    # 3. Stop ESP32 cleanly (expected stop_reason == STOPPED)
    send_command(esp32, "x", pause=0.02)
    read_until(esp32, ("Capture stopped:", "Not capturing."), max_wait=2.0)
    read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)

    # 4. Export raw CSV and save BEFORE parsing so failures remain inspectable
    esp32.reset_input_buffer()
    send_command(esp32, "c", pause=0.02)
    csv_lines = read_until(esp32, ("# END_CSV",), max_wait=15.0)
    read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)

    csv_path = out_dir / f"{label}_trial{trial:02d}.csv"
    csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

    # 5. Validate CSV structure and decode offline
    try:
        capture = load_capture(csv_path)
    except ValueError as exc:
        return {
            "trial": trial,
            "passed": False,
            "parse_error": str(exc),
            "csv_file": str(csv_path),
            "init_level": None,
            "transitions": 0,
            "stop_reason": None,
            "decoded_count": 0,
            "expected_count": len(expected_bytes),
            "byte_mismatches": len(expected_bytes),
            "framing_errors": 0,
            "truncated_frames": 0,
        }

    frames = decode_uart.decode_uart(capture, baud=baud_rate)
    complete_bytes = [f.value for f in frames if f.value is not None]
    framing_err = sum(1 for f in frames if f.framing_error)
    trunc_err = sum(1 for f in frames if f.truncated)

    mismatches = sum(
        1 for a, b in zip(complete_bytes, expected_bytes) if a != b
    ) + abs(len(complete_bytes) - len(expected_bytes))

    passed = (
        capture.initial_level == 1
        and capture.stop_reason == "STOPPED"
        and len(capture.edges) < 1024
        and complete_bytes == expected_bytes
        and framing_err == 0
        and trunc_err == 0
    )

    return {
        "trial": trial,
        "passed": passed,
        "parse_error": None,
        "csv_file": str(csv_path),
        "init_level": capture.initial_level,
        "transitions": len(capture.edges),
        "stop_reason": capture.stop_reason,
        "decoded_count": len(complete_bytes),
        "expected_count": len(expected_bytes),
        "byte_mismatches": mismatches,
        "framing_errors": framing_err,
        "truncated_frames": trunc_err,
    }


def run_condition(
    esp32: Any,
    uno: Any,
    label: str,
    baud_rate: int,
    trials: int,
    expected_bytes: list[int],
    out_dir: Path,
) -> dict[str, Any]:
    """Run all trials for one UART baud rate and aggregate totals."""
    print(
        f"\n=== {label.upper()} ({baud_rate} baud 8N1, "
        f"{trials} trials x {len(expected_bytes)} bytes) ==="
    )
    cond_trials: list[dict[str, Any]] = []
    total_bytes_ok = 0
    total_framing_err = 0
    total_truncated = 0

    for trial in range(1, trials + 1):
        res = run_trial(
            esp32, uno, label, baud_rate, trial, expected_bytes, out_dir
        )
        cond_trials.append(res)
        total_bytes_ok += len(expected_bytes) - min(
            res["byte_mismatches"], len(expected_bytes)
        )
        total_framing_err += res["framing_errors"]
        total_truncated += res["truncated_frames"]

        tag = "PASS" if res["passed"] else "FAIL"
        err_note = f" ERR={res['parse_error']}" if res["parse_error"] else ""
        print(
            f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
            f"edges={res['transitions']} stop={res['stop_reason']} | "
            f"bytes={res['decoded_count']}/{res['expected_count']} "
            f"mismatches={res['byte_mismatches']} "
            f"frame_err={res['framing_errors']} "
            f"trunc={res['truncated_frames']}{err_note}"
        )

    return {
        "baud": baud_rate,
        "trials_passed": sum(1 for t in cond_trials if t["passed"]),
        "trials_total": trials,
        "total_payload_bytes": trials * len(expected_bytes),
        "total_bytes_matched": total_bytes_ok,
        "total_framing_errors": total_framing_err,
        "total_truncated_frames": total_truncated,
        "trials": cond_trials,
    }


def run_uart_gauntlet(
    esp_port: str,
    uno_port: str,
    trials: int,
    out_dir: Path,
) -> None:
    """Open both boards, run 9600 & 19200 baud UART validation, and save report."""
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = git_version()

    print(f"Opening ESP32 ({esp_port}) and Uno ({uno_port}) at {SERIAL_BAUD} baud...")
    with (
        serial.Serial(esp_port, SERIAL_BAUD, timeout=0.5) as esp32,
        serial.Serial(uno_port, SERIAL_BAUD, timeout=0.5) as uno,
    ):
        wait_for_boards(esp32, uno)
        expected_bytes = fetch_expected_payload(uno)
        print(
            f"Loaded {len(expected_bytes)}-byte ground truth from Uno "
            f"(ASCII preview: {decode_uart.format_ascii(expected_bytes)!r})"
        )

        # Configure ESP32 for full 1024-transition capacity & 5 s safety timeout
        send_command(esp32, "n1024")
        read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)
        send_command(esp32, "t5")
        read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)

        # Hold Uno D8 cleanly idle HIGH before arming ESP32
        send_command(uno, "1")
        read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

        summary = {
            label: run_condition(
                esp32, uno, label, baud_rate, trials, expected_bytes, out_dir
            )
            for label, baud_rate in UART_CONDITIONS
        }

        # Return Uno to safe resting LOW
        send_command(uno, "0")
        read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

    report = {
        "host_commit": commit,
        "analyzer": "Freenove ESP32-WROVER (GPIO32 INPUT, src/main.cpp CSV export)",
        "source": (
            "ELEGOO Arduino Uno R3 (D8 Timer1 UART 8N1, src/uno_gen.cpp, "
            "1k/2k divider -> 2.935 V)"
        ),
        "expected_payload_hex": " ".join(f"{b:02X}" for b in expected_bytes),
        "expected_payload_ascii": decode_uart.format_ascii(expected_bytes),
        "conditions": summary,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )

    print("\n=== SUMMARY: UART 8N1 VALIDATION ===")
    for label, d in summary.items():
        print(
            f"{label:<12} pass={d['trials_passed']}/{d['trials_total']} | "
            f"bytes={d['total_bytes_matched']}/{d['total_payload_bytes']} | "
            f"framing_err={d['total_framing_errors']} | "
            f"truncated={d['total_truncated_frames']}"
        )
    print(f"\nSaved all CSV captures and summary.json to: {out_dir}")

    all_passed = all(
        d["trials_passed"] == d["trials_total"] for d in summary.values()
    )
    if not all_passed:
        raise SystemExit(1)


def main() -> None:
    """Parse CLI arguments and launch hardware UART 8N1 validation."""
    parser = argparse.ArgumentParser(
        description="Run hardware UART 8N1 validation (9600 & 19200 baud)."
    )
    parser.add_argument(
        "--esp",
        default=DEFAULT_ESP32_PORT,
        help=f"ESP32 COM port (default: {DEFAULT_ESP32_PORT})",
    )
    parser.add_argument(
        "--uno",
        default=DEFAULT_UNO_PORT,
        help=f"Uno COM port (default: {DEFAULT_UNO_PORT})",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=10,
        help="100-byte bursts per baud (default: 10)",
    )
    parser.add_argument(
        "--out",
        default="output/uart_8n1",
        help="Output folder for CSV captures",
    )
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be at least 1.")
    run_uart_gauntlet(args.esp, args.uno, args.trials, Path(args.out))


if __name__ == "__main__":
    main()
