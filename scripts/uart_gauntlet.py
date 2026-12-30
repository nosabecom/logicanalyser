"""Hardware UART 8N1 validation runner.

Drives the Freenove ESP32-WROVER analyzer (COM10) and ELEGOO Arduino Uno R3
Timer1 UART 8N1 transmitter (COM8) to capture and decode:
  - 9,600 baud (checkpoint): 10 bursts x 100 bytes = 1,000 payload bytes
  - 19,200 baud (target):    10 bursts x 100 bytes = 1,000 payload bytes

Exports every raw capture as CSV via the ESP32 `c` command, decodes offline
using scripts/decode_uart.py, verifies every byte and framing status against
the Uno's known payload (`k`), and writes summary.json to the output folder.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import decode_uart  # noqa: E402

ESP32_PORT = "COM10"
UNO_PORT = "COM8"
BAUD = 115200

# (label, baud_rate, uno_fire_cmd)
UART_CONDITIONS = [
    ("uart_9600", 9600, "u"),
    ("uart_19200", 19200, "w"),
]


def send_cmd(port: Any, cmd: str, pause: float = 0.12) -> None:
    """Send one newline-terminated command to a board."""
    port.write((cmd + "\n").encode("ascii"))
    port.flush()
    time.sleep(pause)


def read_until(
    port: Any,
    stop_tokens: tuple[str, ...],
    max_wait: float = 15.0,
) -> list[str]:
    """Read lines from serial until a stop token appears or deadline hits."""
    lines: list[str] = []
    deadline = time.time() + max_wait
    while time.time() < deadline:
        raw = port.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        lines.append(line)
        if any(token in line for token in stop_tokens):
            break
    return lines


def git_head_short() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def fetch_expected_payload(uno: Any) -> list[int]:
    """Ask the Uno generator (`k`) for its exact 100-byte hex ground truth."""
    uno.reset_input_buffer()
    send_cmd(uno, "k", pause=0.1)
    lines = read_until(uno, ("Awaiting Command",), max_wait=3.0)
    for line in lines:
        if line.startswith("UART_HEX:"):
            hex_part = line.split("UART_HEX:", 1)[1].strip()
            return [int(tok, 16) for tok in hex_part.split()]
    raise RuntimeError(f"Could not read UART_HEX from Uno. Got: {lines}")


def run_uart_gauntlet(
    esp_port: str,
    uno_port: str,
    trials: int,
    out_dir: Path,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = git_head_short()

    print(f"Opening ESP32 ({esp_port}) and Uno ({uno_port}) at {BAUD} baud...")
    with (
        serial.Serial(esp_port, BAUD, timeout=0.5) as esp32,
        serial.Serial(uno_port, BAUD, timeout=0.5) as uno,
    ):
        # Wait deterministically for both boards to finish their startup banners
        read_until(uno, ("Awaiting Command",), max_wait=6.0)
        read_until(esp32, ("Print CSV",), max_wait=6.0)
        time.sleep(0.2)
        esp32.reset_input_buffer()
        uno.reset_input_buffer()

        expected_bytes = fetch_expected_payload(uno)
        print(
            f"Loaded {len(expected_bytes)}-byte ground truth from Uno "
            f"(ASCII preview: {decode_uart.format_ascii(expected_bytes)!r})"
        )

        # Configure ESP32 for full 1024-transition capacity & 5s safety timeout
        send_cmd(esp32, "n1024", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)
        send_cmd(esp32, "t5", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)

        # Hold Uno D8 cleanly idle HIGH BEFORE arming ESP32
        send_cmd(uno, "1", pause=0.15)
        read_until(uno, ("Awaiting Command",), max_wait=2.0)

        summary: dict[str, Any] = {}

        for label, baud_rate, uno_cmd in UART_CONDITIONS:
            print(
                f"\n=== {label.upper()} ({baud_rate} baud 8N1, "
                f"{trials} trials x {len(expected_bytes)} bytes) ==="
            )
            cond_trials: list[dict[str, Any]] = []
            total_bytes_ok = 0
            total_framing_err = 0
            total_truncated = 0

            for trial in range(1, trials + 1):
                esp32.reset_input_buffer()
                uno.reset_input_buffer()

                # 1. Arm ESP32 (captures Initial reading = 1 on idle-HIGH line)
                send_cmd(esp32, "s", pause=0.05)
                read_until(esp32, ("Capturing...",), max_wait=2.0)
                time.sleep(0.05)

                # 2. Fire 100-byte UART 8N1 burst from Uno and wait for finish
                send_cmd(uno, uno_cmd, pause=0.05)
                read_until(uno, ("UART Burst Done!",), max_wait=5.0)
                time.sleep(0.02)

                # 3. Stop ESP32 cleanly (if it didn't already hit 1024)
                send_cmd(esp32, "x", pause=0.05)
                read_until(esp32, ("Awaiting Command",), max_wait=2.0)

                # 4. Export raw CSV via ESP32 `c` command
                esp32.reset_input_buffer()
                send_cmd(esp32, "c", pause=0.05)
                csv_lines = read_until(esp32, ("#END_CSV",), max_wait=15.0)
                # Drain the trailing "Awaiting Command..." line
                read_until(esp32, ("Awaiting Command",), max_wait=2.0)

                csv_path = out_dir / f"{label}_trial{trial:02d}.csv"
                csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

                # 5. Decode offline using scripts/decode_uart.py
                meta, frames = decode_uart.decode_csv_file(csv_path, baud=baud_rate)
                decoded_bytes = [f.value for f in frames]
                framing_err = sum(
                    1 for f in frames if f.framing_error and not f.truncated
                )
                trunc_err = sum(1 for f in frames if f.truncated)

                mismatches = sum(
                    1
                    for a, b in zip(decoded_bytes, expected_bytes)
                    if a != b
                ) + abs(len(decoded_bytes) - len(expected_bytes))

                transitions = int(meta.get("transitions", "-1"))
                init_reading = int(meta.get("init_reading", "-1"))
                stop_reason = meta.get("stop_reason", "")

                passed = (
                    init_reading == 1
                    and decoded_bytes == expected_bytes
                    and framing_err == 0
                    and trunc_err == 0
                    and transitions < 1024
                )

                total_bytes_ok += len(expected_bytes) - min(
                    mismatches, len(expected_bytes)
                )
                total_framing_err += framing_err
                total_truncated += trunc_err

                cond_trials.append(
                    {
                        "trial": trial,
                        "passed": passed,
                        "csv_file": str(csv_path),
                        "init_reading": init_reading,
                        "transitions": transitions,
                        "stop_reason": stop_reason,
                        "decoded_count": len(decoded_bytes),
                        "expected_count": len(expected_bytes),
                        "byte_mismatches": mismatches,
                        "framing_errors": framing_err,
                        "truncated_frames": trunc_err,
                    }
                )

                tag = "PASS" if passed else "FAIL"
                print(
                    f"  [Trial {trial:02d}] {tag} | init={init_reading} "
                    f"edges={transitions} stop={stop_reason} | "
                    f"bytes={len(decoded_bytes)}/{len(expected_bytes)} "
                    f"mismatches={mismatches} frame_err={framing_err} trunc={trunc_err}"
                )

            summary[label] = {
                "baud": baud_rate,
                "trials_passed": sum(1 for t in cond_trials if t["passed"]),
                "trials_total": trials,
                "total_payload_bytes": trials * len(expected_bytes),
                "total_bytes_matched": total_bytes_ok,
                "total_framing_errors": total_framing_err,
                "total_truncated_frames": total_truncated,
                "trials": cond_trials,
            }

        # Return Uno to safe resting LOW
        send_cmd(uno, "0", pause=0.1)

    report = {
        "firmware_commit": commit,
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run hardware UART 8N1 validation (9600 & 19200 baud)."
    )
    parser.add_argument("--esp", default=ESP32_PORT, help="ESP32 COM port (default: COM10)")
    parser.add_argument("--uno", default=UNO_PORT, help="Uno COM port (default: COM8)")
    parser.add_argument("--trials", type=int, default=10, help="100-byte bursts per baud (default: 10)")
    parser.add_argument("--out", default="output/uart_8n1", help="Output folder for CSV captures")
    args = parser.parse_args()
    run_uart_gauntlet(args.esp, args.uno, args.trials, Path(args.out))


if __name__ == "__main__":
    main()
