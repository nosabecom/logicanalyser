# Logic Analyser

This was built to analyse signal from different channels on my (Future) custom-made logic analyser. This will also consist of a companion desktop app to use with the logic analyser. 

>[!NOTE]
>If you want to read my full (ongoing) write up on this project to get more details and pictures, check out [my website](https://nosa.dev).

## Milestones

- [x] Capture a Single Channel 
- [x] Compare with known signal 
- [x] Store in Memory 
- [x] Measure Performance of capture (Currently doing)
- [ ] Support more channels
- [ ] Add capture controls
- [ ] Desktop App
- [ ] Generate Waveforms
- [ ] Decode UART
- [ ] Decode I²C 
- [ ] Decode SPI
- [ ] Build PCB

## End of human words. Below this line is ai.

### Setup: current ESP32 prototype

This describes the current single-channel firmware in `src/main.cpp` on a Freenove ESP32-WROVER. It polls **GPIO32** (`INPUT`), records the real initial input level separately from transitions, buffers up to **1,024 observed level changes** with `micros()` timestamps, and reports captured data on demand over USB serial at **115200 baud**. **GPIO14** generates a nominal 1 Hz square wave during capture for local loopback verification.

Independent-source performance measurements, CSV export, UART decoding, additional channels, the desktop app, and a custom PCB are not implemented yet.

### What you need

**Hardware**

- A Freenove ESP32-WROVER development board, as used in the FNK0047 kit.
- A USB cable that supports data and fits the board.
- A computer with an available USB port.
- A jumper wire for the GPIO14-to-GPIO32 loopback check (or GND / 3V3 steady-level checks on GPIO32). An independent 3.3 V-safe signal source is needed for Milestone 2 performance measurements.

The prototype stores its firmware in the ESP32's built-in flash. An SD card is not required.

**Software**

- [Visual Studio Code](https://code.visualstudio.com/).
- The official [PlatformIO IDE extension](https://docs.platformio.org/en/latest/integration/ide/vscode.html#installation). Its installation includes PlatformIO Core and the `pio` command.
- [Git](https://git-scm.com/downloads) if cloning the repository.
- Internet access for the first PlatformIO setup and build, which download the required platform and toolchain.

If Windows does not detect the board's serial port, follow [Freenove's USB driver instructions](https://docs.freenove.com/projects/fnk0047/en/latest/fnk0047/codes/C/Preface.html#ch340-importance) for the board.

### 1. Get the project

For a new checkout, run:

```powershell
git clone https://github.com/nosabecom/logicanalyser.git
cd logicanalyser
```

If you already have the project, open that checkout instead.

In VS Code, use **File > Open Folder** and select the folder containing `platformio.ini`. Allow PlatformIO to finish preparing the project.

The checked-in configuration in `platformio.ini` selects:

```ini
[env:freenove_esp32_wrover]
platform = espressif32
board = freenove_esp32_wrover
framework = arduino
extra_scripts = post:scripts/esp32_intellisense.py
monitor_echo = yes
monitor_speed = 115200
monitor_filters = send_on_enter
```

Keep the included `scripts/esp32_intellisense.py` file with the project; the configuration references it for editor include-path setup. See [PlatformIO's board documentation](https://docs.platformio.org/en/latest/boards/espressif32/freenove_esp32_wrover.html) for the board definition.

### 2. Wire the local loopback check

Disconnect USB power before changing connections.

- Connect **GPIO14** (`outputPin`) to **GPIO32** (`inputPin`) on the same ESP32 board.
- GPIO32 uses `INPUT` with no internal pull-up or pull-down resistor. An unconnected input can float.
- Remove the loopback wire before tying GPIO32 to GND/3V3 or connecting another signal source. Never connect GPIO14 directly to GND, 3V3, or another output.

> [!WARNING]
> GPIO32 is connected directly to the ESP32 and is for **3.3 V logic only**. Do not apply 5 V signals directly (for example from a 5 V Arduino Uno/Nano). Use a voltage divider or logic-level shifter before connecting any 5 V source, and always connect grounds together between boards.

### 3. Build and upload the firmware

Open a **PlatformIO Core CLI** terminal in the project folder containing `platformio.ini`.

Build without uploading:

```powershell
pio run
```

Close any open serial monitor on the board's port, then build and upload:

```powershell
pio run -t upload
```

If PlatformIO needs an explicit port, list devices with `pio device list` and specify `--upload-port COM10` (replacing `COM10` with your port).

### 4. Control captures over Serial Monitor

Open the serial monitor (baud rate `115200`, local echo, and send-on-enter are configured in `platformio.ini`):

```powershell
pio device monitor
```

Press **Ctrl+C** to exit the monitor before uploading again. On boot, the firmware starts **idle** and prints the current settings and command menu.

**Commands accepted while idle:**

| Command | Action |
| --- | --- |
| `s` | Start / rearm a fresh capture (resets transition count, initial-sample flag, stop reason, and timeout clock). |
| `p` | Print the initial sample, any stored transitions (works for zero, partial, or full captures), and stop reason. |
| `n<count>` | Set target transition count (`1` to `1024`, default `20`). Values outside `1..1024` are rejected. |
| `t<count>` | Set capture timeout in seconds (`1` to `3600`, default `5`). Values outside `1..3600` are rejected. |
| `v` | Show current `Max Transitions`, `Target No. of transitions`, and `Time till Timeout`. |
| `h` | Show the command list. |

**Commands accepted while capturing:**

- Only **`x`** is accepted while capturing: it stops capture early with `Reason for Stop: STOPPED`. All other keys are ignored until capture ends.

**Stop reasons reported by `p`:**

- `DONE` — captured the configured target transition count (`tarEnv`, up to `1024`).
- `TIMEOUT` — reached the configured timeout before hitting the target count.
- `STOPPED` — stopped early by the user with `x`.
- `NONE` — no completed capture yet since boot/rearm.

### 5. Output format and timestamp behavior

Representative output from `p`:

```text
Initial reading: 0, Initial Time: 222946438, Transitions: 20
reading: 1, time(micros): 223000013
reading: 0, time(micros): 223500009 Time between last event:499996
Reason for Stop: DONE
```

| Field | Meaning |
| --- | --- |
| `Initial reading` / `Initial Time` | First real GPIO32 level (`0` = LOW, `1` = HIGH) and `micros()` timestamp taken when capture starts, stored separately from transitions. A steady LOW or steady HIGH input produces `Transitions: 0`. |
| `Transitions` | Number of actual observed level changes stored (`0` to `tarEnv`, max `1024`). |
| `reading` | Observed GPIO32 level after a transition (`0` = LOW, `1` = HIGH). |
| `time(micros)` | ESP32 uptime since boot in microsecond units (`micros()`). |
| `Time between last event` | `timeHappened[c] - timeHappened[c - 1]` in microseconds (printed from the second transition onward). |

**Timestamp origin, units, and rollover:**

- Timestamps come from Arduino-ESP32 `micros()`, which reads the chip's uptime timer in **microsecond units** as a 32-bit `unsigned long`.
- A 32-bit unsigned microsecond counter wraps from `4,294,967,295` back to `0` after ~71.58 minutes. Both inter-event intervals and timeout checks (`micros() - sTime >= timeoutTime`) use unsigned subtraction, which remains accurate across a rollover as long as the measured span is shorter than ~71.5 minutes.
- Recording in microsecond units does **not** guarantee ±1 µs physical-edge accuracy. Polling overhead and timing error have not yet been characterized against an independent signal source.

### Verified behavior and current limitations

- **Verified on ESP32 hardware (local tests):** steady LOW (`GPIO32 → GND`) and steady HIGH (`GPIO32 → 3V3`) both report `Transitions: 0`; 1 Hz loopback captures starting from both `0` and `1` record clean alternating transitions; `DONE`, `TIMEOUT`, `STOPPED`, partial retrieval, repeated rearm without reset, and out-of-range `n`/`t` rejection all work over serial.
- **Not yet measured / implemented:** independent-source maximum reliable frequency, pulse-width limits, interval-error statistics, CSV export, and UART decoding.
- **Troubleshooting:** if typing doesn't appear or `n`/`t` numbers aren't parsed, ensure `monitor_echo = yes` and `monitor_filters = send_on_enter` are active in `platformio.ini`. If `GPIO32` logs unexpected edges, confirm it is actively driven and not floating.
