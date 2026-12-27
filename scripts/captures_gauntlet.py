"""Milestone 2 automated capture runner & analyzer.

Talks to the Freenove ESP32-WROVER analyzer (COM10) and ELEGOO Arduino Uno R3
Timer1 burst generator (COM8), runs:
  1. Square-wave bursts: 100 Hz, 1 kHz, 5 kHz, and 10 kHz (1,000 transitions x N trials)
  2. Pulse-width polarity tests: 50 us HIGH pulses (idle LOW) & 50 us LOW pulses (idle HIGH)

Saves every raw capture file and generates summary.json + summary.md with
transition-count, alternating-level, and interval-error statistics (median, p95, worst).
"""

import argparse
import json
import math
import re
import statistics
import subprocess
import time
from pathlib import Path

import serial

ESP32_PORT = "COM10"
UNO_PORT = "COM8"
BAUD = 115200

# (label, uno_command, nominal_freq_hz, nominal_half_period_us, esp_timeout_s)
SQUARE_CONDITIONS = [
    ("100hz", "a", 100, 5000, 15),
    ("1khz", "b", 1000, 500, 10),
    ("5khz", "c", 5000, 100, 10),
    ("10khz", "d", 10000, 50, 10),
]

# (label, idle_cmd, pulse_cmd, expected_init_level, target_pulse_level, nominal_pulse_us, nominal_gap_us, expected_transitions)
PULSE_CONDITIONS = [
    ("pulse_50us_high", "0", "p", 0, 1, 50, 500, 200),
    ("pulse_50us_low", "1", "q", 1, 0, 50, 500, 200),
]

HEADER_RE = re.compile(
    r"Initial reading:\s*([01]),\s*Initial Time:\s*(\d+),\s*Transitions:\s*(\d+)"
)
EVENT_RE = re.compile(
    r"reading:\s*([01]),\s*time\(micros\):\s*(\d+)(?:\s+Time between last event:(\d+))?"
)
STOP_RE = re.compile(r"Reason for Stop:\s*(\S+)")


def send_cmd(port: serial.Serial, cmd: str, pause: float = 0.12) -> None:
    """Send one newline-terminated command to a board."""
    port.write((cmd + "\n").encode("ascii"))
    port.flush()
    time.sleep(pause)


def read_until(port: serial.Serial, stop_tokens: tuple[str, ...], max_wait: float = 20.0) -> list[str]:
    """Read decoded lines from a serial port until any stop token appears or deadline expires."""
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


def percentile(sorted_vals: list[float], pct: float) -> float:
    """Nearest-rank percentile on a non-empty sorted list."""
    if not sorted_vals:
        return math.nan
    idx = math.ceil((pct / 100.0) * len(sorted_vals)) - 1
    idx = max(0, min(idx, len(sorted_vals) - 1))
    return sorted_vals[idx]


def parse_events(lines: list[str]) -> tuple[int | None, int | None, int | None, str | None, list[tuple[int, int]]]:
    init_level = None
    init_time = None
    header_count = None
    stop_reason = None
    events: list[tuple[int, int]] = []

    for line in lines:
        m = HEADER_RE.search(line)
        if m:
            init_level = int(m.group(1))
            init_time = int(m.group(2))
            header_count = int(m.group(3))
            continue
        m = EVENT_RE.search(line)
        if m:
            events.append((int(m.group(1)), int(m.group(2))))
            continue
        m = STOP_RE.search(line)
        if m:
            stop_reason = m.group(1)

    return init_level, init_time, header_count, stop_reason, events


def count_level_errors(init_level: int | None, events: list[tuple[int, int]]) -> int:
    if init_level is None:
        return len(events)
    errors = 0
    prev = init_level
    for lvl, _ in events:
        if lvl == prev:
            errors += 1
        prev = lvl
    return errors


def parse_square_capture(lines: list[str], expected_transitions: int, nominal_half_us: int) -> dict:
    init_level, init_time, header_count, stop_reason, events = parse_events(lines)
    level_errors = count_level_errors(init_level, events)

    intervals: list[int] = []
    for i in range(1, len(events)):
        intervals.append((events[i][1] - events[i - 1][1]) & 0xFFFFFFFF)

    abs_err = sorted(abs(dt - nominal_half_us) for dt in intervals)
    med = statistics.median(intervals) if intervals else None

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
        "median_interval_us": med,
        "max_interval_us": max(intervals) if intervals else None,
        "median_err_us": statistics.median(abs_err) if abs_err else None,
        "p95_err_us": percentile(abs_err, 95) if abs_err else None,
        "worst_err_us": max(abs_err) if abs_err else None,
        "intervals_us": intervals,
    }


def parse_pulse_capture(
    lines: list[str],
    expected_init: int,
    pulse_level: int,
    nominal_pulse_us: int,
    expected_transitions: int,
) -> dict:
    """Validate isolated pulses of one polarity (e.g. 50 us HIGH or 50 us LOW)."""
    init_level, init_time, header_count, stop_reason, events = parse_events(lines)
    level_errors = count_level_errors(init_level, events)

    # A pulse of `pulse_level` starts at event[i-1] (level == pulse_level)
    # and ends at event[i] (level != pulse_level).
    pulse_widths: list[int] = []
    gap_widths: list[int] = []
    for i in range(1, len(events)):
        dt = (events[i][1] - events[i - 1][1]) & 0xFFFFFFFF
        if events[i - 1][0] == pulse_level:
            pulse_widths.append(dt)
        else:
            gap_widths.append(dt)

    abs_err = sorted(abs(w - nominal_pulse_us) for w in pulse_widths)
    expected_pulses = expected_transitions // 2

    passed = (
        init_level == expected_init
        and header_count == expected_transitions
        and len(events) == expected_transitions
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
        "median_pulse_us": statistics.median(pulse_widths) if pulse_widths else None,
        "max_pulse_us": max(pulse_widths) if pulse_widths else None,
        "median_err_us": statistics.median(abs_err) if abs_err else None,
        "p95_err_us": percentile(abs_err, 95) if abs_err else None,
        "worst_err_us": max(abs_err) if abs_err else None,
        "median_gap_us": statistics.median(gap_widths) if gap_widths else None,
        "pulse_widths_us": pulse_widths,
    }


def git_head_short() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


def run_gauntlet(
    esp_port: str,
    uno_port: str,
    trials: int,
    pulse_trials: int,
    target_events: int,
    out_dir: Path,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = git_head_short()

    print(f"Opening ESP32 ({esp_port}) and Uno ({uno_port}) at {BAUD} baud...")
    with (
        serial.Serial(esp_port, BAUD, timeout=0.5) as esp32,
        serial.Serial(uno_port, BAUD, timeout=0.5) as uno,
    ):
        time.sleep(2.5)
        esp32.reset_input_buffer()
        uno.reset_input_buffer()

        # ---------------- PART 1: SQUARE-WAVE VALIDATION ----------------
        send_cmd(esp32, f"n{target_events}", pause=0.2)
        read_until(esp32, ("Awaiting Command",), max_wait=2.0)

        send_cmd(uno, "0", pause=0.15)
        read_until(uno, ("Awaiting Command",), max_wait=2.0)

        send_cmd(uno, f"t{target_events}", pause=0.2)
        read_until(uno, ("Awaiting Command",), max_wait=2.0)

        square_summary: dict[str, dict] = {}

        for label, uno_cmd, freq_hz, nominal_half_us, timeout_s in SQUARE_CONDITIONS:
            print(f"\n=== SQUARE {label.upper()} ({freq_hz} Hz, {nominal_half_us} us half-period, {trials} trials) ===")

            send_cmd(esp32, f"t{timeout_s}", pause=0.2)
            read_until(esp32, ("Awaiting Command",), max_wait=2.0)

            send_cmd(uno, uno_cmd, pause=0.2)
            read_until(uno, ("Awaiting Command",), max_wait=2.0)

            cond_trials = []
            all_intervals: list[int] = []

            for trial in range(1, trials + 1):
                esp32.reset_input_buffer()
                uno.reset_input_buffer()

                send_cmd(esp32, "s", pause=0.05)
                read_until(esp32, ("Capturing...",), max_wait=2.0)
                time.sleep(0.05)

                send_cmd(uno, "s", pause=0.05)
                esp_done = read_until(esp32, ("Done!", "Timed out!"), max_wait=timeout_s + 5.0)
                uno_done = read_until(uno, ("Burst Done!",), max_wait=timeout_s + 5.0)

                send_cmd(esp32, "p", pause=0.05)
                dump_lines = read_until(esp32, ("Printed!",), max_wait=15.0)

                raw_path = out_dir / f"{label}_trial{trial:02d}.txt"
                raw_path.write_text("\n".join(dump_lines) + "\n", encoding="utf-8")

                res = parse_square_capture(dump_lines, target_events, nominal_half_us)
                all_intervals.extend(res["intervals_us"])
                compact = {k: v for k, v in res.items() if k != "intervals_us"}
                compact["trial"] = trial
                compact["raw_file"] = str(raw_path)
                compact["esp_status"] = esp_done[-1] if esp_done else ""
                compact["uno_status"] = uno_done[-1] if uno_done else ""
                cond_trials.append(compact)

                tag = "PASS" if res["passed"] else "FAIL"
                print(
                    f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                    f"count={res['parsed_events']}/{target_events} lvl_err={res['level_errors']} "
                    f"stop={res['stop_reason']} | med={res['median_interval_us']} us "
                    f"(min={res['min_interval_us']}, max={res['max_interval_us']}, worst_err={res['worst_err_us']} us)"
                )

            pass_count = sum(1 for t in cond_trials if t["passed"])
            abs_err = sorted(abs(dt - nominal_half_us) for dt in all_intervals)
            square_summary[label] = {
                "freq_hz": freq_hz,
                "nominal_half_period_us": nominal_half_us,
                "trials_passed": pass_count,
                "trials_total": trials,
                "expected_transitions_per_trial": target_events,
                "total_intervals": len(all_intervals),
                "min_interval_us": min(all_intervals) if all_intervals else None,
                "median_interval_us": statistics.median(all_intervals) if all_intervals else None,
                "max_interval_us": max(all_intervals) if all_intervals else None,
                "median_err_us": statistics.median(abs_err) if abs_err else None,
                "p95_err_us": percentile(abs_err, 95) if abs_err else None,
                "worst_err_us": max(abs_err) if abs_err else None,
                "trials": cond_trials,
            }

        # ---------------- PART 2: 50 us PULSE-WIDTH POLARITY TESTS ----------------
        pulse_summary: dict[str, dict] = {}

        for label, idle_cmd, pulse_cmd, exp_init, pulse_lvl, nom_pw, nom_gap, exp_trans in PULSE_CONDITIONS:
            print(f"\n=== PULSE {label.upper()} ({nom_pw} us pulses, idle={exp_init}, {pulse_trials} trials) ===")

            send_cmd(esp32, f"n{exp_trans}", pause=0.2)
            read_until(esp32, ("Awaiting Command",), max_wait=2.0)
            send_cmd(esp32, "t10", pause=0.2)
            read_until(esp32, ("Awaiting Command",), max_wait=2.0)

            # Set resting polarity BEFORE arming ESP32 so Initial reading matches idle!
            send_cmd(uno, idle_cmd, pause=0.15)
            read_until(uno, ("Awaiting Command",), max_wait=2.0)

            cond_trials = []
            all_widths: list[int] = []

            for trial in range(1, pulse_trials + 1):
                esp32.reset_input_buffer()
                uno.reset_input_buffer()

                send_cmd(esp32, "s", pause=0.05)
                read_until(esp32, ("Capturing...",), max_wait=2.0)
                time.sleep(0.05)

                send_cmd(uno, pulse_cmd, pause=0.05)
                esp_done = read_until(esp32, ("Done!", "Timed out!"), max_wait=12.0)
                uno_done = read_until(uno, ("Pulse Train Done!",), max_wait=12.0)

                send_cmd(esp32, "p", pause=0.05)
                dump_lines = read_until(esp32, ("Printed!",), max_wait=10.0)

                raw_path = out_dir / f"{label}_trial{trial:02d}.txt"
                raw_path.write_text("\n".join(dump_lines) + "\n", encoding="utf-8")

                res = parse_pulse_capture(dump_lines, exp_init, pulse_lvl, nom_pw, exp_trans)
                all_widths.extend(res["pulse_widths_us"])
                compact = {k: v for k, v in res.items() if k != "pulse_widths_us"}
                compact["trial"] = trial
                compact["raw_file"] = str(raw_path)
                compact["esp_status"] = esp_done[-1] if esp_done else ""
                compact["uno_status"] = uno_done[-1] if uno_done else ""
                cond_trials.append(compact)

                tag = "PASS" if res["passed"] else "FAIL"
                print(
                    f"  [Trial {trial:02d}] {tag} | init={res['init_level']} "
                    f"pulses={res['pulses_measured']}/{exp_trans // 2} lvl_err={res['level_errors']} "
                    f"stop={res['stop_reason']} | pulse med={res['median_pulse_us']} us "
                    f"(min={res['min_pulse_us']}, max={res['max_pulse_us']}, worst_err={res['worst_err_us']} us)"
                )

            pass_count = sum(1 for t in cond_trials if t["passed"])
            abs_err = sorted(abs(w - nom_pw) for w in all_widths)
            pulse_summary[label] = {
                "idle_level": exp_init,
                "pulse_level": pulse_lvl,
                "nominal_pulse_us": nom_pw,
                "nominal_gap_us": nom_gap,
                "trials_passed": pass_count,
                "trials_total": pulse_trials,
                "pulses_per_trial": exp_trans // 2,
                "total_pulses": len(all_widths),
                "min_pulse_us": min(all_widths) if all_widths else None,
                "median_pulse_us": statistics.median(all_widths) if all_widths else None,
                "max_pulse_us": max(all_widths) if all_widths else None,
                "median_err_us": statistics.median(abs_err) if abs_err else None,
                "p95_err_us": percentile(abs_err, 95) if abs_err else None,
                "worst_err_us": max(abs_err) if abs_err else None,
                "trials": cond_trials,
            }

        # Return Uno to safe resting LOW
        send_cmd(uno, "0", pause=0.1)

        report = {
            "firmware_commit_base": commit,
            "analyzer": "Freenove ESP32-WROVER (GPIO32 INPUT, src/main.cpp)",
            "source": "ELEGOO Arduino Uno R3 (D8 Timer1 hardware-timed, src/uno_gen.cpp, 1k/2k divider -> 2.935 V)",
            "esp32_port": esp_port,
            "uno_port": uno_port,
            "square_wave": square_summary,
            "pulse_width_polarity": pulse_summary,
        }
        (out_dir / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

        print("\n=== MILESTONE 2 SUMMARY: SQUARE WAVES ===")
        print(f"{'Cond':<8} {'Pass':<7} {'Nom(us)':>8} {'Med(us)':>8} {'Min..Max':>13} {'ErrMed':>7} {'ErrP95':>7} {'ErrMax':>7}")
        for label, d in square_summary.items():
            rng = f"{d['min_interval_us']}..{d['max_interval_us']}"
            print(
                f"{label:<8} {d['trials_passed']}/{d['trials_total']:<5} {d['nominal_half_period_us']:>8} "
                f"{str(d['median_interval_us']):>8} {rng:>13} {str(d['median_err_us']):>7} "
                f"{str(d['p95_err_us']):>7} {str(d['worst_err_us']):>7}"
            )

        print("\n=== MILESTONE 2 SUMMARY: 50 us PULSE-WIDTH POLARITY ===")
        print(f"{'Cond':<16} {'Pass':<7} {'Idle':>4} {'Med(us)':>8} {'Min..Max':>11} {'ErrMed':>7} {'ErrP95':>7} {'ErrMax':>7}")
        for label, d in pulse_summary.items():
            rng = f"{d['min_pulse_us']}..{d['max_pulse_us']}"
            print(
                f"{label:<16} {d['trials_passed']}/{d['trials_total']:<5} {d['idle_level']:>4} "
                f"{str(d['median_pulse_us']):>8} {rng:>11} {str(d['median_err_us']):>7} "
                f"{str(d['p95_err_us']):>7} {str(d['worst_err_us']):>7}"
            )
        print(f"\nSaved all raw captures and summary.json to: {out_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Milestone 2 ESP32 + Uno validation gauntlet.")
    parser.add_argument("--esp", default=ESP32_PORT, help="ESP32 COM port (default: COM10)")
    parser.add_argument("--uno", default=UNO_PORT, help="Arduino Uno COM port (default: COM8)")
    parser.add_argument("--trials", type=int, default=10, help="Square-wave trials per frequency (default: 10)")
    parser.add_argument("--pulse-trials", type=int, default=5, help="Pulse-width trials per polarity (default: 5)")
    parser.add_argument("--events", type=int, default=1000, help="Transitions per square-wave burst (default: 1000)")
    parser.add_argument("--out", default="output/milestone2", help="Output folder for raw captures")
    args = parser.parse_args()

    run_gauntlet(args.esp, args.uno, args.trials, args.pulse_trials, args.events, Path(args.out))
