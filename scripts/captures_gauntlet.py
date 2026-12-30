"""Automated square-wave and pulse-width hardware validation runner.

Drives the Freenove ESP32-WROVER analyzer (COM10) and ELEGOO Arduino Uno R3
Timer1 generator (COM8), running:
  1. Square-wave bursts: 100 Hz, 1 kHz, 5 kHz, and 10 kHz
  2. Pulse-width polarity checks: 50 us HIGH (idle LOW) & 50 us LOW (idle HIGH)

Exports every capture as CSV via the ESP32 `c` command, validates structure and
timing bounds (worst error <= 20 us + 1% of nominal), writes summary.json, and
exits with code 1 if any trial fails.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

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


@dataclass(frozen=True)
class SquareCondition:
    """Configuration for one square-wave validation frequency."""

    label: str
    freq_hz: int
    nominal_half_us: int
    timeout_s: int


@dataclass(frozen=True)
class PulseCondition:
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
    SquareCondition("100hz", 100, 5000, 15),
    SquareCondition("1khz", 1000, 500, 10),
    SquareCondition("5khz", 5000, 100, 10),
    SquareCondition("10khz", 10000, 50, 10),
]

PULSE_CONDITIONS = [
    PulseCondition("pulse_50us_high", "0", "p", 0, 1, 50, 500, 200),
    PulseCondition("pulse_50us_low", "1", "q", 1, 0, 50, 500, 200),
]


def max_allowed_error_us(nominal_us: int) -> float:
    """Fixed timing tolerance: 20 us (polling/jitter) + 1% of nominal (resonator)."""
    return 20.0 + 0.01 * nominal_us


def percentile(sorted_vals: Sequence[float | int], pct: float) -> float:
    """Compute nearest-rank percentile on a non-empty sorted sequence."""
    if not sorted_vals:
        return math.nan
    idx = math.ceil((pct / 100.0) * len(sorted_vals)) - 1
    idx = max(0, min(idx, len(sorted_vals) - 1))
    return float(sorted_vals[idx])


def interval_stats(
    intervals: list[int],
    nominal_us: int,
) -> dict[str, float | int | None]:
    """Compute min/median/max interval and median/p95/worst absolute error."""
    if not intervals:
        return {
            "min_us": None,
            "median_us": None,
            "max_us": None,
            "median_err_us": None,
            "p95_err_us": None,
            "worst_err_us": None,
        }
    abs_err = sorted(abs(dt - nominal_us) for dt in intervals)
    return {
        "min_us": min(intervals),
        "median_us": statistics.median(intervals),
        "max_us": max(intervals),
        "median_err_us": statistics.median(abs_err),
        "p95_err_us": percentile(abs_err, 95),
        "worst_err_us": max(abs_err),
    }


def capture_csv_once(
    esp32: Any,
    uno: Any,
    uno_fire_cmd: str,
    uno_done_token: str,
    timeout_s: int,
) -> tuple[list[str], str, str]:
    """Arm ESP32, fire Uno signal, wait for both, and return CSV export lines."""
    esp32.reset_input_buffer()
    uno.reset_input_buffer()

    send_command(esp32, "s", pause=0.02)
    read_until(esp32, ("Capturing...",), max_wait=2.0)
    time.sleep(0.05)

    send_command(uno, uno_fire_cmd, pause=0.02)
    esp_done = read_until(esp32, ("Capture stopped:",), max_wait=timeout_s + 5.0)
    read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)
    uno_done = read_until(uno, (uno_done_token,), max_wait=timeout_s + 5.0)
    read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

    esp32.reset_input_buffer()
    send_command(esp32, "c", pause=0.02)
    csv_lines = read_until(esp32, ("# END_CSV",), max_wait=15.0)
    read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)

    return csv_lines, esp_done[-1], uno_done[-1]


def evaluate_square_trial(
    csv_path: Path,
    expected_transitions: int,
    nominal_half_us: int,
) -> tuple[dict[str, Any], list[int]]:
    """Load and validate one square-wave CSV capture."""
    error_limit = max_allowed_error_us(nominal_half_us)
    try:
        cap = load_capture(csv_path)
    except ValueError as exc:
        return (
            {
                "passed": False,
                "parse_error": str(exc),
                "init_level": None,
                "edges": 0,
                "stop_reason": None,
                "error_limit_us": error_limit,
                **interval_stats([], nominal_half_us),
            },
            [],
        )

    intervals = [
        cap.edges[i].time_us - cap.edges[i - 1].time_us
        for i in range(1, len(cap.edges))
    ]
    stats = interval_stats(intervals, nominal_half_us)
    worst_err = stats["worst_err_us"]

    passed = (
        cap.initial_level == 0
        and len(cap.edges) == expected_transitions
        and cap.stop_reason == "DONE"
        and worst_err is not None
        and worst_err <= error_limit
    )

    return (
        {
            "passed": passed,
            "parse_error": None,
            "init_level": cap.initial_level,
            "edges": len(cap.edges),
            "stop_reason": cap.stop_reason,
            "error_limit_us": error_limit,
            **stats,
        },
        intervals,
    )


def evaluate_pulse_trial(
    csv_path: Path,
    cond: PulseCondition,
) -> tuple[dict[str, Any], list[int]]:
    """Load and validate one isolated pulse-width polarity CSV capture."""
    error_limit = max_allowed_error_us(cond.nominal_pulse_us)
    gap_limit = max_allowed_error_us(cond.nominal_gap_us)
    try:
        cap = load_capture(csv_path)
    except ValueError as exc:
        return (
            {
                "passed": False,
                "parse_error": str(exc),
                "init_level": None,
                "edges": 0,
                "pulses_measured": 0,
                "stop_reason": None,
                "median_gap_us": None,
                "gap_worst_err_us": None,
                "gap_error_limit_us": gap_limit,
                "error_limit_us": error_limit,
                **interval_stats([], cond.nominal_pulse_us),
            },
            [],
        )

    pulse_widths: list[int] = []
    gap_widths: list[int] = []
    for i in range(1, len(cap.edges)):
        dt = cap.edges[i].time_us - cap.edges[i - 1].time_us
        if cap.edges[i - 1].level == cond.pulse_level:
            pulse_widths.append(dt)
        else:
            gap_widths.append(dt)

    stats = interval_stats(pulse_widths, cond.nominal_pulse_us)
    gap_stats = interval_stats(gap_widths, cond.nominal_gap_us)
    worst_err = stats["worst_err_us"]
    gap_worst_err = gap_stats["worst_err_us"]
    expected_pulses = cond.expected_transitions // 2

    passed = (
        cap.initial_level == cond.expected_init
        and len(cap.edges) == cond.expected_transitions
        and len(pulse_widths) == expected_pulses
        and len(gap_widths) == expected_pulses - 1
        and cap.stop_reason == "DONE"
        and worst_err is not None
        and worst_err <= error_limit
        and gap_worst_err is not None
        and gap_worst_err <= gap_limit
    )

    return (
        {
            "passed": passed,
            "parse_error": None,
            "init_level": cap.initial_level,
            "edges": len(cap.edges),
            "pulses_measured": len(pulse_widths),
            "stop_reason": cap.stop_reason,
            "median_gap_us": gap_stats["median_us"],
            "gap_worst_err_us": gap_worst_err,
            "gap_error_limit_us": gap_limit,
            "error_limit_us": error_limit,
            **stats,
        },
        pulse_widths,
    )


def run_square_suite(
    esp32: Any,
    uno: Any,
    trials: int,
    target_events: int,
    out_dir: Path,
) -> dict[str, Any]:
    """Run all square-wave frequencies and return aggregated statistics."""
    send_command(esp32, f"n{target_events}")
    read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)
    send_command(uno, "0")
    read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)
    send_command(uno, f"n{target_events}")
    read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

    summary: dict[str, Any] = {}
    for cond in SQUARE_CONDITIONS:
        error_limit = max_allowed_error_us(cond.nominal_half_us)
        print(
            f"\n=== SQUARE {cond.label.upper()} ({cond.freq_hz} Hz, "
            f"{cond.nominal_half_us} us half-period, limit <= {error_limit:.1f} us, "
            f"{trials} trials) ==="
        )
        send_command(esp32, f"t{cond.timeout_s}")
        read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)
        send_command(uno, f"f{cond.freq_hz}")
        read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

        cond_trials: list[dict[str, Any]] = []
        all_intervals: list[int] = []

        for trial in range(1, trials + 1):
            csv_lines, esp_msg, uno_msg = capture_csv_once(
                esp32, uno, "s", "Burst Done!", cond.timeout_s
            )
            csv_path = out_dir / f"{cond.label}_trial{trial:02d}.csv"
            csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

            res, intervals = evaluate_square_trial(
                csv_path, target_events, cond.nominal_half_us
            )
            all_intervals.extend(intervals)
            res.update(
                {
                    "trial": trial,
                    "csv_file": str(csv_path),
                    "esp_status": esp_msg,
                    "uno_status": uno_msg,
                }
            )
            cond_trials.append(res)

            tag = "PASS" if res["passed"] else "FAIL"
            err_note = f" ERR={res['parse_error']}" if res["parse_error"] else ""
            print(
                f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                f"edges={res['edges']}/{target_events} stop={res['stop_reason']} | "
                f"med={res['median_us']} us "
                f"(min={res['min_us']}, max={res['max_us']}, "
                f"worst_err={res['worst_err_us']} us){err_note}"
            )

        agg = interval_stats(all_intervals, cond.nominal_half_us)
        summary[cond.label] = {
            "freq_hz": cond.freq_hz,
            "nominal_half_period_us": cond.nominal_half_us,
            "error_limit_us": error_limit,
            "trials_passed": sum(1 for t in cond_trials if t["passed"]),
            "trials_total": trials,
            "expected_transitions_per_trial": target_events,
            "total_intervals": len(all_intervals),
            "min_interval_us": agg["min_us"],
            "median_interval_us": agg["median_us"],
            "max_interval_us": agg["max_us"],
            "median_err_us": agg["median_err_us"],
            "p95_err_us": agg["p95_err_us"],
            "worst_err_us": agg["worst_err_us"],
            "trials": cond_trials,
        }
    return summary


def run_pulse_suite(
    esp32: Any,
    uno: Any,
    pulse_trials: int,
    out_dir: Path,
) -> dict[str, Any]:
    """Run both 50 us pulse-width polarity checks and return statistics."""
    summary: dict[str, Any] = {}
    for cond in PULSE_CONDITIONS:
        error_limit = max_allowed_error_us(cond.nominal_pulse_us)
        print(
            f"\n=== PULSE {cond.label.upper()} ({cond.nominal_pulse_us} us, "
            f"idle={cond.expected_init}, limit <= {error_limit:.1f} us, "
            f"{pulse_trials} trials) ==="
        )
        send_command(esp32, f"n{cond.expected_transitions}")
        read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)
        send_command(esp32, "t10")
        read_until(esp32, (PROMPT_TOKEN,), max_wait=2.0)

        send_command(uno, cond.idle_cmd)
        read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

        cond_trials: list[dict[str, Any]] = []
        all_widths: list[int] = []

        for trial in range(1, pulse_trials + 1):
            csv_lines, esp_msg, uno_msg = capture_csv_once(
                esp32, uno, cond.pulse_cmd, "Pulse Train Done!", 10
            )
            csv_path = out_dir / f"{cond.label}_trial{trial:02d}.csv"
            csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

            res, widths = evaluate_pulse_trial(csv_path, cond)
            all_widths.extend(widths)
            res.update(
                {
                    "trial": trial,
                    "csv_file": str(csv_path),
                    "esp_status": esp_msg,
                    "uno_status": uno_msg,
                }
            )
            cond_trials.append(res)

            tag = "PASS" if res["passed"] else "FAIL"
            exp_pulses = cond.expected_transitions // 2
            err_note = f" ERR={res['parse_error']}" if res["parse_error"] else ""
            print(
                f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                f"pulses={res['pulses_measured']}/{exp_pulses} "
                f"stop={res['stop_reason']} | med={res['median_us']} us "
                f"(min={res['min_us']}, max={res['max_us']}, "
                f"worst_err={res['worst_err_us']} us, "
                f"gap_err={res['gap_worst_err_us']} us){err_note}"
            )

        agg = interval_stats(all_widths, cond.nominal_pulse_us)
        summary[cond.label] = {
            "idle_level": cond.expected_init,
            "pulse_level": cond.pulse_level,
            "nominal_pulse_us": cond.nominal_pulse_us,
            "nominal_gap_us": cond.nominal_gap_us,
            "error_limit_us": error_limit,
            "trials_passed": sum(1 for t in cond_trials if t["passed"]),
            "trials_total": pulse_trials,
            "pulses_per_trial": cond.expected_transitions // 2,
            "total_pulses": len(all_widths),
            "min_pulse_us": agg["min_us"],
            "median_pulse_us": agg["median_us"],
            "max_pulse_us": agg["max_us"],
            "median_err_us": agg["median_err_us"],
            "p95_err_us": agg["p95_err_us"],
            "worst_err_us": agg["worst_err_us"],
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
    """Open both boards, run square-wave and polarity suites, and save report."""
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = git_version()

    print(
        f"Opening ESP32 ({args.esp}) and Uno ({args.uno}) at {SERIAL_BAUD} baud..."
    )
    with (
        serial.Serial(args.esp, SERIAL_BAUD, timeout=0.5) as esp32,
        serial.Serial(args.uno, SERIAL_BAUD, timeout=0.5) as uno,
    ):
        wait_for_boards(esp32, uno)
        square_summary = run_square_suite(
            esp32, uno, args.trials, args.events, out_dir
        )
        pulse_summary = run_pulse_suite(
            esp32, uno, args.pulse_trials, out_dir
        )
        send_command(uno, "0")
        read_until(uno, (PROMPT_TOKEN,), max_wait=2.0)

    report = {
        "host_commit": commit,
        "analyzer": "Freenove ESP32-WROVER (GPIO32 INPUT, src/main.cpp CSV export)",
        "source": (
            "ELEGOO Arduino Uno R3 (D8 Timer1 hardware-timed, "
            "src/uno_gen.cpp, 1k/2k divider -> 2.935 V)"
        ),
        "timing_pass_bound": "worst_err_us <= 20 + 0.01 * nominal_us",
        "esp32_port": args.esp,
        "uno_port": args.uno,
        "square_wave": square_summary,
        "pulse_width_polarity": pulse_summary,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print_tables(square_summary, pulse_summary)
    print(f"\nSaved all CSV captures and summary.json to: {out_dir}")

    all_passed = all(
        d["trials_passed"] == d["trials_total"]
        for d in (*square_summary.values(), *pulse_summary.values())
    )
    if not all_passed:
        raise SystemExit(1)


def main() -> None:
    """Parse CLI arguments and launch the hardware validation gauntlet."""
    parser = argparse.ArgumentParser(
        description="Run ESP32 + Uno square-wave and pulse-width validation gauntlet."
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
        help="Output folder for raw CSV captures",
    )
    args = parser.parse_args()
    if args.trials < 1 or args.pulse_trials < 1:
        parser.error("--trials and --pulse-trials must each be at least 1.")
    run_gauntlet(args)


if __name__ == "__main__":
    main()
