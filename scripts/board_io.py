"""Shared serial helpers for driving the ESP32 analyzer and Arduino Uno source."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_ESP32_PORT = "COM10"
DEFAULT_UNO_PORT = "COM8"
SERIAL_BAUD = 115200
PROMPT_TOKEN = "Awaiting Command"


def send_command(port: Any, cmd: str, pause: float = 0.08) -> None:
    """Send one newline-terminated ASCII command to a board."""
    port.write((cmd + "\n").encode("ascii"))
    port.flush()
    if pause > 0:
        time.sleep(pause)


def read_until(
    port: Any,
    stop_tokens: tuple[str, ...],
    max_wait: float = 15.0,
) -> list[str]:
    """Read serial lines until any stop token appears.

    Raises RuntimeError if the board reports an 'Error' line, or TimeoutError
    if no stop token arrives before max_wait seconds.
    """
    lines: list[str] = []
    deadline = time.monotonic() + max_wait

    while time.monotonic() < deadline:
        raw = port.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        lines.append(line)
        if line.startswith("Error"):
            raise RuntimeError(f"Board reported error: {line}")
        if any(token in line for token in stop_tokens):
            return lines

    raise TimeoutError(
        f"Timed out after {max_wait:.1f}s waiting for {stop_tokens}. "
        f"Last lines: {lines[-5:]}"
    )


def wait_for_boards(esp32: Any, uno: Any, max_wait: float = 8.0) -> None:
    """Wait until both boards are idle and ready at their command prompts.

    Opening the serial port resets the Uno (so it prints its boot banner),
    whereas the ESP32 may already be running. Sending 'x' to the ESP32 stops
    any leftover capture and always produces a prompt without an Error line.
    """
    read_until(uno, (PROMPT_TOKEN,), max_wait=max_wait)
    send_command(esp32, "x")
    read_until(esp32, (PROMPT_TOKEN,), max_wait=max_wait)
    time.sleep(0.15)
    esp32.reset_input_buffer()
    uno.reset_input_buffer()


def git_version() -> str:
    """Return this repo's Git commit hash (with '-dirty' if working tree has edits)."""
    try:
        return subprocess.check_output(
            ["git", "describe", "--always", "--dirty"],
            cwd=Path(__file__).resolve().parent,
            text=True,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"
