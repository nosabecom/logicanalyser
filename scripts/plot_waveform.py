"""Generate an SVG waveform plot from a saved ESP32 Logic Analyzer CSV capture.

Renders the captured step waveform clamped to actual recorded data (never
extrapolating past capture boundaries), with time zero placed at the first
edge so repeated bursts align cleanly. When --baud is supplied, also annotates
UART 8N1 bit-center sample points and decoded bytes.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from capture_csv import Capture, load_capture  # noqa: E402
from decode_uart import decode_uart, level_at  # noqa: E402


def resolve_window(
    capture: Capture,
    start_us: float | None,
    end_us: float | None,
) -> tuple[int, float, float]:
    """Compute (origin_us, clamped_start_us, clamped_end_us) within captured span."""
    origin_us = capture.edges[0].time_us if capture.edges else 0
    min_rel_us = float(-origin_us)
    max_rel_us = float(capture.duration_us - origin_us)

    if start_us is None:
        # Include a short idle lead-in before the first edge when available,
        # which shows the initial level and also handles 1-edge DONE captures.
        lead_in = min(origin_us, max(50.0, 0.05 * max(max_rel_us, 1.0)))
        resolved_start = -lead_in if capture.edges else 0.0
    else:
        resolved_start = max(min_rel_us, min(start_us, max_rel_us))

    if end_us is None:
        resolved_end = max_rel_us
    else:
        resolved_end = max(min_rel_us, min(end_us, max_rel_us))

    if resolved_end <= resolved_start:
        raise ValueError(
            f"Empty plot window after clamping to [{min_rel_us:.0f}, {max_rel_us:.0f}] us: "
            f"start={resolved_start:.1f}, end={resolved_end:.1f}"
        )

    return origin_us, resolved_start, resolved_end


def draw_waveform(
    ax: plt.Axes,
    capture: Capture,
    start_us: float,
    end_us: float,
    origin_us: int,
) -> tuple[list[float], list[int]]:
    """Plot the captured digital signal as a post-step waveform over [start_us, end_us]."""
    abs_start = origin_us + start_us
    abs_end = origin_us + end_us

    times: list[float] = [start_us]
    levels: list[int] = [level_at(abs_start, capture)]

    for edge in capture.edges:
        if edge.time_us <= abs_start:
            continue
        if edge.time_us > abs_end:
            break
        times.append(edge.time_us - origin_us)
        levels.append(edge.level)

    if times[-1] < end_us:
        times.append(end_us)
        levels.append(levels[-1])

    ax.step(times, levels, where="post", color="#1f77b4", linewidth=1.8)
    ax.set_xlim(start_us, end_us)
    ax.set_ylim(-0.25, 1.55)
    ax.set_yticks([0, 1])
    ax.set_yticklabels(["LOW (0)", "HIGH (1)"])
    ax.set_xlabel("Time since first edge (us)")
    ax.grid(True, axis="x", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    return times, levels


def draw_uart_labels(
    ax: plt.Axes,
    capture: Capture,
    baud: int,
    start_us: float,
    end_us: float,
    origin_us: int,
) -> None:
    """Annotate complete UART 8N1 frames that lie fully inside [start_us, end_us]."""
    bit_us = 1_000_000.0 / baud
    frames = decode_uart(capture, baud)

    for frame in frames:
        if frame.value is None:
            continue

        frame_start = frame.start_time_us - origin_us
        frame_end = frame_start + 10.0 * bit_us
        if frame_start < start_us or frame_end > end_us:
            continue

        # Shade frame span gently and mark bit-center sample instants
        ax.axvspan(frame_start, frame_end, color="#e8f1fa", alpha=0.55, zorder=0)
        ax.axvline(frame_start, color="#999999", linestyle=":", linewidth=0.9)

        sample_xs: list[float] = []
        sample_ys: list[int] = []
        for offset in [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5]:
            sample_abs = frame.start_time_us + offset * bit_us
            sample_xs.append(sample_abs - origin_us)
            sample_ys.append(level_at(sample_abs, capture))

        ax.scatter(
            sample_xs[0:1], sample_ys[0:1], color="#d62728", s=22, zorder=4
        )
        ax.scatter(
            sample_xs[1:9], sample_ys[1:9], color="#2ca02c", s=20, zorder=4
        )
        ax.scatter(
            sample_xs[9:10], sample_ys[9:10], color="#ff7f0e", s=22, zorder=4
        )

        char_part = (
            f" '{chr(frame.value)}'" if 32 <= frame.value <= 126 else ""
        )
        err_part = " [ERR]" if frame.framing_error else ""
        label = f"0x{frame.value:02X}{char_part}{err_part}"
        ax.text(
            frame_start + 5.0 * bit_us,
            1.28,
            label,
            ha="center",
            va="center",
            fontsize=9,
            fontweight="bold",
            bbox={
                "boxstyle": "round,pad=0.22",
                "facecolor": "white",
                "edgecolor": "#cccccc",
            },
        )


def main() -> None:
    """CLI entrypoint for generating an SVG plot from a saved CSV capture."""
    parser = argparse.ArgumentParser(
        description="Plot an ESP32 Logic Analyzer CSV capture to SVG."
    )
    parser.add_argument("csv_path", help="Input CSV capture file")
    parser.add_argument("--out", required=True, help="Output SVG file path")
    parser.add_argument(
        "--baud",
        type=int,
        default=None,
        help="Optional UART 8N1 baud rate to annotate decoded frames (pair with --start-us/--end-us to zoom)",
    )
    parser.add_argument(
        "--start-us",
        type=float,
        default=None,
        help="Window start in us relative to first edge (clamped to capture span)",
    )
    parser.add_argument(
        "--end-us",
        type=float,
        default=None,
        help="Window end in us relative to first edge (recommended with --baud so byte labels stay readable)",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="Optional custom plot title",
    )
    args = parser.parse_args()

    if args.baud is not None and args.baud <= 0:
        parser.error("--baud must be a positive integer.")

    capture = load_capture(args.csv_path)
    origin_us, start_us, end_us = resolve_window(
        capture, args.start_us, args.end_us
    )

    fig, ax = plt.subplots(figsize=(11, 3.2))
    draw_waveform(ax, capture, start_us, end_us, origin_us)

    if args.baud is not None:
        draw_uart_labels(ax, capture, args.baud, start_us, end_us, origin_us)

    default_title = Path(args.csv_path).name
    if args.baud is not None:
        default_title += f" — UART 8N1 @ {args.baud} baud (red=Start, green=Data, orange=Stop)"
    ax.set_title(args.title or default_title, fontsize=11, pad=10)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, format="svg", bbox_inches="tight")
    plt.close(fig)
    print(f"Saved waveform SVG to: {out_path}")


if __name__ == "__main__":
    main()
