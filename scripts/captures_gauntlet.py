"""Automated square-wave and pulse-width hardware validation runner.

Talks to the Freenove ESP32-WROVER analyzer (COM10) and ELEGOO Arduino Uno R3
Timer1 burst generator (COM8), runs:
  1. Square-wave bursts: 100 Hz, 1 kHz, 5 kHz, and 10 kHz
  2. Pulse-width polarity tests: 50 us HIGH (idle LOW) & 50 us LOW (idle HIGH)

Saves every raw capture file and generates summary.json with transition-count,
alternating-level, and interval-error statistics (median, p95, worst).
"""

import argparse
import json
import math
import re
import statistics
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import serial  # type: ignore[import-untyped]

ESP32_PORT = "COM10"
UNO_PORT = "COM8"
BAUD = 115200


@dataclass(frozen=True)
class SquareCondition:
    """Configuration for one square-wave validation frequency."""

    label: str
    uno_cmd: str
    freq_hz: int
    nominal_half_us: int
    timeout_s: int


@dataclass(frozen=True)
class PulseCondition:  # pylint: disable=too-many-instance-attributes
    """Configuration for one isolated pulse-width polarity check."""

    label: str
    idle_cmd: str
    pulse_cmd: str
    expected_init: int
    pulse_level: int
    nominal_pulse_us: int
    nominal_gap_us: int
    expected_transitions: int


SQUARE_CONDITIONS = [
    SquareCondition("100hz", "a", 100, 5000, 15),
    SquareCondition("1khz", "b", 1000, 500, 10),
    SquareCondition("5khz", "c", 5000, 100, 10),
    SquareCondition("10khz", "d", 10000, 50, 10),
]

PULSE_CONDITIONS = [
    PulseCondition("pulse_50us_high", "0", "p", 0, 1, 50, 500, 200),
    PulseCondition("pulse_50us_low", "1", "q", 1, 0, 50, 500, 200),
]

HEADER_RE = re.compile(
    r"Initial reading:\s*([01]),\s*Initial Time:\s*(\d+),\s*"
    r"Transitions:\s*(\d+)"
)
EVENT_RE = re.compile(
    r"reading:\s*([01]),\s*time\(micros\):\s*(\d+)"
    r"(?:\s+Time between last event:(\d+))?"
)
STOP_RE = re.compile(r"Reason for Stop:\s*(\S+)")


def send_cmd(port: Any, cmd: str, pause: float = 0.12) -> None:
    """Send one newline-terminated command to a board."""
    port.write((cmd + "\n").encode("ascii"))
    port.flush()
    time.sleep(pause)


def read_until(
    port: Any,
    stop_tokens: tuple[str, ...],
    max_wait: float = 20.0,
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


def percentile(sorted_vals: Sequence[float | int], pct: float) -> float:
    """Compute nearest-rank percentile on a non-empty sorted sequence."""
    if not sorted_vals:
        return math.nan
    idx = math.ceil((pct / 100.0) * len(sorted_vals)) - 1
    idx = max(0, min(idx, len(sorted_vals) - 1))
    return float(sorted_vals[idx])


def parse_events(
    lines: list[str],
) -> tuple[
    int | None,
    int | None,
    int | None,
    str | None,
    list[tuple[int, int]],
]:
    """Extract initial metadata, stop reason, and (level, time_us) events."""
    init_level = None
    init_time = None
    header_count = None
    stop_reason = None
    events: list[tuple[int, int]] = []

    for line in lines:
        match = HEADER_RE.search(line)
        if match:
            init_level = int(match.group(1))
            init_time = int(match.group(2))
            header_count = int(match.group(3))
            continue
        match = EVENT_RE.search(line)
        if match:
            events.append((int(match.group(1)), int(match.group(2))))
            continue
        match = STOP_RE.search(line)
        if match:
            stop_reason = match.group(1)

    return init_level, init_time, header_count, stop_reason, events


def count_level_errors(
    init_level: int | None,
    events: list[tuple[int, int]],
) -> int:
    """Count consecutive duplicate levels starting from init_level."""
    if init_level is None:
        return len(events)
    errors = 0
    prev = init_level
    for lvl, _ in events:
        if lvl == prev:
            errors += 1
        prev = lvl
    return errors


def parse_square_capture(
    lines: list[str],
    expected_transitions: int,
    nominal_half_us: int,
) -> dict[str, Any]:
    """Validate one square-wave capture and compute interval error stats."""
    init_level, init_time, header_count, stop_reason, events = parse_events(
        lines
    )
    level_errors = count_level_errors(init_level, events)

    intervals = [
        (events[i][1] - events[i - 1][1]) & 0xFFFFFFFF
        for i in range(1, len(events))
    ]
    abs_err = sorted(abs(dt - nominal_half_us) for dt in intervals)

    passed = (
        init_level == 0
        and header_count == expected_transitions
        and len(events) == expected_transitions
        and level_errors == 0
        and stop_reason == "DONE"
    )

    return {
        "passed": passed,
        "init_level": init_level,
        "init_time_us": init_time,
        "header_transitions": header_count,
        "parsed_events": len(events),
        "level_errors": level_errors,
        "stop_reason": stop_reason,
        "min_interval_us": min(intervals) if intervals else None,
        "median_interval_us": (
            statistics.median(intervals) if intervals else None
        ),
        "max_interval_us": max(intervals) if intervals else None,
        "median_err_us": statistics.median(abs_err) if abs_err else None,
        "p95_err_us": percentile(abs_err, 95) if abs_err else None,
        "worst_err_us": max(abs_err) if abs_err else None,
        "intervals_us": intervals,
    }


def parse_pulse_capture(
    lines: list[str],
    cond: PulseCondition,
) -> dict[str, Any]:
    """Validate isolated pulses of one polarity (50 us HIGH or 50 us LOW)."""
    init_level, init_time, header_count, stop_reason, events = parse_events(
        lines
    )
    level_errors = count_level_errors(init_level, events)

    pulse_widths: list[int] = []
    gap_widths: list[int] = []
    for i in range(1, len(events)):
        dt = (events[i][1] - events[i - 1][1]) & 0xFFFFFFFF
        if events[i - 1][0] == cond.pulse_level:
            pulse_widths.append(dt)
        else:
            gap_widths.append(dt)

    abs_err = sorted(abs(w - cond.nominal_pulse_us) for w in pulse_widths)
    expected_pulses = cond.expected_transitions // 2

    passed = (
        init_level == cond.expected_init
        and header_count == cond.expected_transitions
        and len(events) == cond.expected_transitions
        and len(pulse_widths) == expected_pulses
        and level_errors == 0
        and stop_reason == "DONE"
    )

    return {
        "passed": passed,
        "init_level": init_level,
        "init_time_us": init_time,
        "header_transitions": header_count,
        "parsed_events": len(events),
        "pulses_measured": len(pulse_widths),
        "level_errors": level_errors,
        "stop_reason": stop_reason,
        "min_pulse_us": min(pulse_widths) if pulse_widths else None,
        "median_pulse_us": (
            statistics.median(pulse_widths) if pulse_widths else None
        ),
        "max_pulse_us": max(pulse_widths) if pulse_widths else None,
        "median_err_us": statistics.median(abs_err) if abs_err else None,
        "p95_err_us": percentile(abs_err, 95) if abs_err else None,
        "worst_err_us": max(abs_err) if abs_err else None,
        "median_gap_us": (
            statistics.median(gap_widths) if gap_widths else None
        ),
        "pulse_widths_us": pulse_widths,
    }


def git_head_short() -> str:
    """Return the current short Git HEAD commit hash, or 'unknown'."""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            text=True,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def capture_once(
    esp32: Any,
    uno: Any,
    uno_fire_cmd: str,
    uno_done_token: str,
    timeout_s: int,
) -> tuple[list[str], str, str]:
    """Arm ESP32, fire Uno signal, wait for both, and return dump lines."""
    esp32.reset_input_buffer()
    uno.reset_input_buffer()

    send_cmd(esp32, "s", pause=0.05)
    read_until(esp32, ("Capturing...",), max_wait=2.0)
    time.sleep(0.05)

    send_cmd(uno, uno_fire_cmd, pause=0.05)
    esp_done = read_until(
        esp32,
        ("Done!", "Timed out!"),
        max_wait=timeout_s + 5.0,
    )
    uno_done = read_until(uno, (uno_done_token,), max_wait=timeout_s + 5.0)

    send_cmd(esp32, "p", pause=0.05)
    dump_lines = read_until(esp32, ("Printed!",), max_wait=15.0)
    esp_msg = esp_done[-1] if esp_done else ""
    uno_msg = uno_done[-1] if uno_done else ""
    return dump_lines, esp_msg, uno_msg


def run_square_suite(  # pylint: disable=too-many-locals
    esp32: Any,
    uno: Any,
    trials: int,
    target_events: int,
    out_dir: Path,
) -> dict[str, Any]:
    """Run all square-wave conditions and return aggregated statistics."""
    send_cmd(esp32, f"n{target_events}", pause=0.2)
    read_until(esp32, ("Awaiting Command",), max_wait=2.0)
    send_cmd(uno, "0", pause=0.15)
    read_until(uno, ("Awaiting Command",), max_wait=2.0)
    send_cmd(uno, f"t{target_events}", pause=0.2)
    read_until(uno, ("Awaiting Command",), max_wait=2.0)

    summary: dict[str, Any] = {}
    for cond in SQUARE_CONDITIONS:
        print(
            f"\n=== SQUARE {cond.label.upper()} ({cond.freq_hz} Hz, "
            f"{cond.nominal_half_us} us half-period, {trials} trials) ==="
        )
        send_cmd(esp32, f"t{cond.timeout_s}", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)
        send_cmd(uno, cond.uno_cmd, pause=0.2)
        read_until(uno, ("Awaiting Command",), max_wait=2.0)

        cond_trials: list[dict[str, Any]] = []
        all_intervals: list[int] = []

        for trial in range(1, trials + 1):
            dump_lines, esp_msg, uno_msg = capture_once(
                esp32, uno, "s", "Burst Done!", cond.timeout_s
            )
            raw_path = out_dir / f"{cond.label}_trial{trial:02d}.txt"
            raw_path.write_text("\n".join(dump_lines) + "\n", encoding="utf-8")

            res = parse_square_capture(
                dump_lines, target_events, cond.nominal_half_us
            )
            all_intervals.extend(res["intervals_us"])
            compact = {k: v for k, v in res.items() if k != "intervals_us"}
            compact.update(
                {
                    "trial": trial,
                    "raw_file": str(raw_path),
                    "esp_status": esp_msg,
                    "uno_status": uno_msg,
                }
            )
            cond_trials.append(compact)

            tag = "PASS" if res["passed"] else "FAIL"
            print(
                f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                f"count={res['parsed_events']}/{target_events} "
                f"lvl_err={res['level_errors']} stop={res['stop_reason']} | "
                f"med={res['median_interval_us']} us "
                f"(min={res['min_interval_us']}, max={res['max_interval_us']},"
                f" worst_err={res['worst_err_us']} us)"
            )

        abs_err = sorted(
            abs(dt - cond.nominal_half_us) for dt in all_intervals
        )
        summary[cond.label] = {
            "freq_hz": cond.freq_hz,
            "nominal_half_period_us": cond.nominal_half_us,
            "trials_passed": sum(1 for t in cond_trials if t["passed"]),
            "trials_total": trials,
            "expected_transitions_per_trial": target_events,
            "total_intervals": len(all_intervals),
            "min_interval_us": min(all_intervals) if all_intervals else None,
            "median_interval_us": (
                statistics.median(all_intervals) if all_intervals else None
            ),
            "max_interval_us": max(all_intervals) if all_intervals else None,
            "median_err_us": statistics.median(abs_err) if abs_err else None,
            "p95_err_us": percentile(abs_err, 95) if abs_err else None,
            "worst_err_us": max(abs_err) if abs_err else None,
            "trials": cond_trials,
        }
    return summary


def run_pulse_suite(  # pylint: disable=too-many-locals
    esp32: Any,
    uno: Any,
    pulse_trials: int,
    out_dir: Path,
) -> dict[str, Any]:
    """Run both 50 us pulse-width polarity checks and return statistics."""
    summary: dict[str, Any] = {}
    for cond in PULSE_CONDITIONS:
        print(
            f"\n=== PULSE {cond.label.upper()} ({cond.nominal_pulse_us} us, "
            f"idle={cond.expected_init}, {pulse_trials} trials) ==="
        )
        send_cmd(esp32, f"n{cond.expected_transitions}", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)
        send_cmd(esp32, "t10", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)

        send_cmd(uno, cond.idle_cmd, pause=0.15)
        read_until(uno, ("Awaiting Command",), max_wait=2.0)

        cond_trials: list[dict[str, Any]] = []
        all_widths: list[int] = []

        for trial in range(1, pulse_trials + 1):
            dump_lines, esp_msg, uno_msg = capture_once(
                esp32, uno, cond.pulse_cmd, "Pulse Train Done!", 10
            )
            raw_path = out_dir / f"{cond.label}_trial{trial:02d}.txt"
            raw_path.write_text("\n".join(dump_lines) + "\n", encoding="utf-8")

            res = parse_pulse_capture(dump_lines, cond)
            all_widths.extend(res["pulse_widths_us"])
            compact = {k: v for k, v in res.items() if k != "pulse_widths_us"}
            compact.update(
                {
                    "trial": trial,
                    "raw_file": str(raw_path),
                    "esp_status": esp_msg,
                    "uno_status": uno_msg,
                }
            )
            cond_trials.append(compact)

            tag = "PASS" if res["passed"] else "FAIL"
            exp_pulses = cond.expected_transitions // 2
            print(
                f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                f"pulses={res['pulses_measured']}/{exp_pulses} "
                f"lvl_err={res['level_errors']} stop={res['stop_reason']} | "
                f"med={res['median_pulse_us']} us "
                f"(min={res['min_pulse_us']}, max={res['max_pulse_us']}, "
                f"worst_err={res['worst_err_us']} us)"
            )

        abs_err = sorted(abs(w - cond.nominal_pulse_us) for w in all_widths)
        summary[cond.label] = {
            "idle_level": cond.expected_init,
            "pulse_level": cond.pulse_level,
            "nominal_pulse_us": cond.nominal_pulse_us,
            "nominal_gap_us": cond.nominal_gap_us,
            "trials_passed": sum(1 for t in cond_trials if t["passed"]),
            "trials_total": pulse_trials,
            "pulses_per_trial": cond.expected_transitions // 2,
            "total_pulses": len(all_widths),
            "min_pulse_us": min(all_widths) if all_widths else None,
            "median_pulse_us": (
                statistics.median(all_widths) if all_widths else None
            ),
            "max_pulse_us": max(all_widths) if all_widths else None,
            "median_err_us": statistics.median(abs_err) if abs_err else None,
            "p95_err_us": percentile(abs_err, 95) if abs_err else None,
            "worst_err_us": max(abs_err) if abs_err else None,
            "trials": cond_trials,
        }
    return summary


def print_tables(
    square_summary: dict[str, Any],
    pulse_summary: dict[str, Any],
) -> None:
    """Print human-readable square-wave and pulse-width summary tables."""
    print("\n=== SUMMARY: SQUARE WAVES ===")
    print(
        f"{'Cond':<8} {'Pass':<7} {'Nom(us)':>8} {'Med(us)':>8} "
        f"{'Min..Max':>13} {'ErrMed':>7} {'ErrP95':>7} {'ErrMax':>7}"
    )
    for label, data in square_summary.items():
        rng = f"{data['min_interval_us']}..{data['max_interval_us']}"
        passed = f"{data['trials_passed']}/{data['trials_total']}"
        print(
            f"{label:<8} {passed:<7} {data['nominal_half_period_us']:>8} "
            f"{str(data['median_interval_us']):>8} {rng:>13} "
            f"{str(data['median_err_us']):>7} {str(data['p95_err_us']):>7} "
            f"{str(data['worst_err_us']):>7}"
        )

    print("\n=== SUMMARY: 50 us PULSE-WIDTH POLARITY ===")
    print(
        f"{'Cond':<16} {'Pass':<7} {'Idle':>4} {'Med(us)':>8} "
        f"{'Min..Max':>11} {'ErrMed':>7} {'ErrP95':>7} {'ErrMax':>7}"
    )
    for label, data in pulse_summary.items():
        rng = f"{data['min_pulse_us']}..{data['max_pulse_us']}"
        passed = f"{data['trials_passed']}/{data['trials_total']}"
        print(
            f"{label:<16} {passed:<7} {data['idle_level']:>4} "
            f"{str(data['median_pulse_us']):>8} {rng:>11} "
            f"{str(data['median_err_us']):>7} {str(data['p95_err_us']):>7} "
            f"{str(data['worst_err_us']):>7}"
        )


def run_gauntlet(args: argparse.Namespace) -> None:
    """Open both boards, run square-wave and polarity suites, save report."""
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = git_head_short()

    print(
        f"Opening ESP32 ({args.esp}) and Uno ({args.uno}) at {BAUD} baud..."
    )
    with (
        serial.Serial(args.esp, BAUD, timeout=0.5) as esp32,
        serial.Serial(args.uno, BAUD, timeout=0.5) as uno,
    ):
        time.sleep(2.5)
        esp32.reset_input_buffer()
        uno.reset_input_buffer()

        square_summary = run_square_suite(
            esp32, uno, args.trials, args.events, out_dir
        )
        pulse_summary = run_pulse_suite(
            esp32, uno, args.pulse_trials, out_dir
        )
        send_cmd(uno, "0", pause=0.1)

    report = {
        "firmware_commit_base": commit,
        "analyzer": "Freenove ESP32-WROVER (GPIO32 INPUT, src/main.cpp)",
        "source": (
            "ELEGOO Arduino Uno R3 (D8 Timer1 hardware-timed, "
            "src/uno_gen.cpp, 1k/2k divider -> 2.935 V)"
        ),
        "esp32_port": args.esp,
        "uno_port": args.uno,
        "square_wave": square_summary,
        "pulse_width_polarity": pulse_summary,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print_tables(square_summary, pulse_summary)
    print(f"\nSaved all raw captures and summary.json to: {out_dir}")


def main() -> None:
    """Parse CLI arguments and launch the hardware validation gauntlet."""
    parser = argparse.ArgumentParser(
        description="Run ESP32 + Uno square-wave and pulse-width validation gauntlet."
    )
    parser.add_argument(
        "--esp", default=ESP32_PORT, help="ESP32 COM port (default: COM10)"
    )
    parser.add_argument(
        "--uno", default=UNO_PORT, help="Uno COM port (default: COM8)"
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=10,
        help="Square-wave trials per frequency (default: 10)",
    )
    parser.add_argument(
        "--pulse-trials",
        type=int,
        default=5,
        help="Pulse-width trials per polarity (default: 5)",
    )
    parser.add_argument(
        "--events",
        type=int,
        default=1000,
        help="Transitions per square-wave burst (default: 1000)",
    )
    parser.add_argument(
        "--out",
        default="output/square_wave",
        help="Output folder for raw captures",
    )
    run_gauntlet(parser.parse_args())


if __name__ == "__main__":
    main()
