# Logic Analyser

This was built to analyse signal from different channels on my (Future) custom-made logic analyser. This will also consist of a companion desktop app to use with the logic analyser. 

>[!NOTE]
>If you want to read my full (ongoing) write up on this project to get more details and pictures, check out [my website](https://nosa.dev).

## Milestones

- [x] Capture a Single Channel 
- [x] Compare with known signal 
- [x] Store in Memory 
- [x] Measure Performance of capture
- [ ] Support more channels
- [x] Add capture controls
- [ ] Desktop App
- [x] Generate Waveforms
- [x] Decode UART
- [ ] Decode I²C 
- [ ] Decode SPI
- [ ] Build PCB

## End of human words. Below this line is ai.

### Overview

This repository contains a hardware-verified **single-channel ESP32 logic analyzer** paired with an independent **Arduino Uno R3 hardware-timed signal generator** and host-side Python tooling for validation, offline UART 8N1 decoding, and SVG waveform plotting.

- **Analyzer firmware ([`src/main.cpp`](src/main.cpp)):** Runs on a **Freenove ESP32-WROVER**. Polls **GPIO32** (`INPUT`), records the real initial input level separately from edge transitions, buffers up to **1,024 transitions** with `micros()` timestamps and capture `end_time_us`, and exports human-readable summaries (`p`) or strict CSV (`c`) over USB serial at **115200 baud**.
- **Independent signal source ([`src/uno_gen.cpp`](src/uno_gen.cpp)):** Runs on an **ELEGOO Arduino Uno R3**. Uses AVR 16-bit **Timer1 CTC** mode and direct `PORTB`/`PINB` register access on **D8 (`PB0`)** with interrupts disabled during bursts to generate finite square waves (`16..25000 Hz`), isolated 50 µs HIGH/LOW pulse trains, and known 100-byte UART 8N1 bursts (`9600` and `19200` baud).
- **Host Python tooling ([`scripts/`](scripts/)):**
  - [`scripts/capture_csv.py`](scripts/capture_csv.py) — zero-hardware CSV parser with strict validation (`# END_CSV`, edge count, alternating levels, monotonic 32-bit `micros()` unwrap).
  - [`scripts/decode_uart.py`](scripts/decode_uart.py) — offline UART 8N1 decoder sampling bit centers (`+0.5` glitch rejection, `+1.5..+8.5` data bits, `+9.5` stop bit, distinct framing-error and truncation reporting).
  - [`scripts/plot_waveform.py`](scripts/plot_waveform.py) — generates crisp SVG digital waveform plots (and optional annotated UART bit-center overlays) from saved CSV captures.
  - [`scripts/captures_gauntlet.py`](scripts/captures_gauntlet.py) & [`scripts/uart_gauntlet.py`](scripts/uart_gauntlet.py) — automated hardware test runners using shared serial handshake helpers in [`scripts/board_io.py`](scripts/board_io.py).
  - [`test/test_decode_uart.py`](test/test_decode_uart.py) — synthetic software unit tests for CSV validation, 32-bit timestamp rollover, framing errors, truncations, glitch rejection, serial handshakes, and plot window clamping.

---

### Hardware Setup & Wiring

**Parts used in verification**
- **Analyzer:** Freenove ESP32-WROVER (`COM10`, 3.3 V logic)
- **Independent signal source:** ELEGOO Arduino Uno R3 (`COM8`, 5 V logic)
- **Level shifting:** Breadboard resistor voltage divider — **1 kΩ** series + **2 kΩ** to ground (measured **2.935 V** DC at the middle junction from a 4.4 V Uno output using a Greenlee DM-45 multimeter, safely below the ESP32's 3.3 V limit)
- **Common reference:** Shared `GND` wire between Uno and ESP32

```text
  ELEGOO Uno R3 (5 V)                      Breadboard Divider                      Freenove ESP32-WROVER (3.3 V)
  -------------------                      ------------------                      -----------------------------
                                      1 kΩ                    2 kΩ
      D8 (PB0) -----------------[======]-------+---------[======]---------+
                                               |                          |
                                               |   ~2.935 V (3.3 V-safe)  |
                                               +----------------------------------> GPIO32 (INPUT)
                                                                          |
      GND ----------------------------------------------------------------+-------> GND (shared ground)
```

> [!WARNING]
> **ESP32 GPIO32 is 3.3 V logic only.** Never connect a 5 V Arduino Uno pin directly to GPIO32. Always step 5 V signals down through a voltage divider (such as 1 kΩ / 2 kΩ) or a 3.3 V logic-level shifter, verify the junction voltage with a multimeter before connecting the ESP32, and always connect both boards' grounds together.

| Dual-Board Breadboard Bench | Multimeter Check on 1 kΩ / 2 kΩ Divider (2.935 V) |
| :---: | :---: |
| ![Breadboard wiring between Uno D8, 1k/2k voltage divider, and ESP32 GPIO32](evidence/wiring_bench.jpg) | ![Greenlee DM-45 multimeter reading 2.935 V at the divider junction](evidence/voltage_divider_multimeter.jpg) |

---

### Build, Upload, and Usage

**Tested commit:** [`f5aa85f`](https://github.com/nosabecom/logicanalyser/commit/f5aa85f) (both firmwares built, flashed, and hardware-verified from this clean commit).

**Prerequisites**
- [PlatformIO Core / IDE](https://platformio.org/) (`pio` CLI)
- Python 3.10+ with packages from [`requirements.txt`](requirements.txt):

```powershell
python -m pip install -r requirements.txt
```

**1. Build and flash both boards**

Configured environments in [`platformio.ini`](platformio.ini): `esp32` (`COM10`, `src/main.cpp`) and `uno` (`COM8`, `src/uno_gen.cpp`). Update `upload_port` / `monitor_port` in `platformio.ini` (or pass `--upload-port`) if your COM ports differ.

```powershell
# Build both targets without flashing
pio run -e esp32 -e uno

# Flash the ESP32 logic analyzer (COM10)
pio run -e esp32 -t upload

# Flash the Arduino Uno signal generator (COM8)
pio run -e uno -t upload
```

**2. Interactive Serial Commands (`115200` baud, newline-terminated)**

Open a monitor with `pio device monitor -e esp32` or `pio device monitor -e uno` (exit with `Ctrl+C` before reflashing).

*ESP32 Analyzer (`src/main.cpp`)*

| Command | Mode | Action |
| --- | --- | --- |
| `s` | Idle | Start / rearm a fresh capture (`Capturing...`), sampling `initial_level` and `initial_time_us` immediately before polling. |
| `x` | Capturing / Idle | Stop an active capture early (`Capture stopped: STOPPED`). If already idle, prints `Not capturing.`. |
| `p` | Idle | Print human-readable initial state, duration, transitions with inter-edge deltas, and stop reason. |
| `c` | Idle | Export structured CSV (`# initial_level`, `# initial_time_us`, `# end_time_us`, `# transitions`, `# stop_reason`, `index,level,time_us`, `# END_CSV`). |
| `n<count>` | Idle | Set target transitions (`1..1024`, default `20`). |
| `t<secs>` | Idle | Set safety timeout in seconds (`1..3600`, default `5`). |
| `v` / `h` | Idle | Print current settings / command list. |

Stop reasons: `DONE` (reached target count), `TIMEOUT` (elapsed time hit timeout), `STOPPED` (stopped early via `x`), `NONE` (no completed capture yet).

*Arduino Uno Generator (`src/uno_gen.cpp`)*

| Command | Action |
| --- | --- |
| `f<hz>` | Set square-wave frequency (`16..25000` Hz, default `100` Hz). |
| `n<count>` | Set even transition count (`2..2000`, default `1000`). |
| `s` | Fire hardware-timed Timer1 square-wave burst (starts and ends LOW). |
| `0` / `1` | Hold D8 cleanly idle LOW / idle HIGH. |
| `p` / `q` | Fire 100× nominal 50 µs HIGH pulses (idle LOW) / 50 µs LOW pulses (idle HIGH) with 500 µs gaps. |
| `u9600` / `u19200` | Transmit the documented 100-byte UART 8N1 payload at 9,600 or 19,200 baud (idle HIGH). |
| `k` | Print the expected 100-byte UART payload in hex (`UART_HEX:...`). |
| `v` / `h` | Print current settings / command list. |

**3. CSV Export Format & Timestamp Semantics**

```text
# initial_level,1
# initial_time_us,335723493
# end_time_us,335883079
# transitions,550
# stop_reason,STOPPED
index,level,time_us
0,0,335825995
1,1,335826470
...
# END_CSV
```

- Timestamps come from Arduino-ESP32 `micros()` (32-bit unsigned uptime counter in microsecond units, wrapping every ~71.58 minutes).
- Capture timeout is capped at `3600` s (60 min) so every capture stays within a single 32-bit rollover; unsigned subtraction (`(t - initial_time_us) & 0xFFFFFFFF`) in [`scripts/capture_csv.py`](scripts/capture_csv.py) and `now - initialTime >= timeoutUs` in firmware remain exact across wraparound.
- **Timing note:** Microsecond-unit timestamps do **not** imply ±1 µs physical-edge accuracy. Real observed timing uncertainty is measured and reported below.

**4. Run Validation, Offline Decoding, Unit Tests, and Waveform Plots**

```powershell
# Run synthetic software unit tests (no hardware needed)
python -m unittest discover -s test -v

# Run full hardware square-wave (100 Hz–10 kHz) + 50 us polarity validation
python scripts/captures_gauntlet.py --trials 10 --pulse-trials 5 --events 1000 --out output/square_wave

# Run full hardware UART 8N1 validation (9,600 & 19,200 baud, 10 x 100 bytes each)
python scripts/uart_gauntlet.py --trials 10 --out output/uart_8n1

# Decode a saved real CSV capture offline
python scripts/decode_uart.py evidence/uart_19200_trial01.csv --baud 19200

# Regenerate the annotated 19,200 baud UART SVG plot ('ESP32' bytes)
python scripts/plot_waveform.py evidence/uart_19200_trial01.csv --out evidence/uart_19200_esp32_window.svg --baud 19200 --start-us 8300 --end-us 11050

# Regenerate the 10 kHz square-wave SVG plot
python scripts/plot_waveform.py evidence/square_10khz_trial01.csv --out evidence/square_10khz_window.svg --start-us -100 --end-us 600
```

---

### Verified Results

> [!IMPORTANT]
> **Hardware vs. software evidence:** Physical measurements below were captured on real ESP32 + Uno hardware wired through the verified 1 kΩ / 2 kΩ divider at commit `f5aa85f` (full summaries saved in [`evidence/square_wave_summary.json`](evidence/square_wave_summary.json) and [`evidence/uart_8n1_summary.json`](evidence/uart_8n1_summary.json)). Synthetic software unit tests are listed separately at the end.

#### 1. Square-Wave Performance (`100 Hz` – `10 kHz`, Hardware)

**Validated square-wave capture through 10 kHz** (50% duty, 10 trials × 1,000 transitions per frequency = 40,000 real transitions; pass criterion fixed before run: exact initial level `0`, `1000/1000` alternating edges, `stop_reason == DONE`, worst interval error `<= 20 µs + 1% of nominal`).

| Frequency | Nominal Half-Period | Trials Passed | Median (µs) | Min..Max (µs) | Median Error (µs) | p95 Error (µs) | Worst Error (µs) | Pass Bound (µs) |
| --- | ---: | :---: | ---: | :---: | ---: | ---: | ---: | ---: |
| **100 Hz** | 5,000 µs | **10 / 10** | 5,018.0 | 5,009..5,031 | 18.0 | 27.0 | 31 | ≤ 70.0 |
| **1 kHz** | 500 µs | **10 / 10** | 501.0 | 492..513 | 3.0 | 9.0 | 13 | ≤ 25.0 |
| **5 kHz** | 100 µs | **10 / 10** | 98.0 | 88..110 | 3.0 | 6.0 | 12 | ≤ 21.0 |
| **10 kHz** | 50 µs | **10 / 10** | 53.0 | 44..58 | 3.0 | 6.0 | 8 | ≤ 20.5 |

*Clock vs. polling breakdown:* At 100 Hz, the consistent +18 µs (+0.36%) offset reflects clock mismatch from the Arduino Uno R3's ceramic resonator relative to the ESP32 crystal, rather than analyzer loop error. Across 1–10 kHz, ESP32 polling-loop quantization accounts for ~3 µs median, 6–9 µs p95, and 8–13 µs worst-case error.

![Real hardware 10 kHz square wave captured on ESP32 GPIO32](evidence/square_10khz_window.svg)

#### 2. 50 µs Pulse-Width Polarity Checks (Hardware)

Isolated 50 µs pulses separated by 500 µs idle gaps (5 trials × 100 pulses + 99 gaps per polarity = 1,000 pulses total, explicitly verifying both active-HIGH and active-LOW polarities; pulse pass bound `<= 20.5 µs`, gap pass bound `<= 25.0 µs`):

| Condition | Idle Level | Trials Passed | Pulses Captured | Median Width (µs) | Min..Max (µs) | Median / p95 / Worst Err (µs) | Worst Gap Err (µs) |
| --- | :---: | :---: | :---: | ---: | :---: | :---: | ---: |
| **50 µs HIGH** | `0` (LOW) | **5 / 5** | 500 / 500 | 53.0 | 44..57 | 3.0 / 6.0 / 7 | 13 (≤ 25.0) |
| **50 µs LOW** | `1` (HIGH) | **5 / 5** | 500 / 500 | 52.5 | 44..57 | 3.0 / 6.0 / 7 | 13 (≤ 25.0) |

#### 3. UART 8N1 Decoding Validation (Hardware)

Decoded entirely offline by [`scripts/decode_uart.py`](scripts/decode_uart.py) from real ESP32 CSV edge captures (never substituting the ESP32 hardware UART receiver). Each burst transmits 100 documented bytes containing stress patterns (`0x00`, `0xFF`, `0x55`, `0xAA`, single-bit edges), a 48-byte ASCII message, mixed binary bytes, back-to-back frames, and deliberate idle-HIGH gaps after bytes 49 and 74 (550 edges per burst, fitting comfortably within the 1,024-edge buffer).

| Baud Rate | Trials Passed | Bytes Matched | Edges / Trial | Framing Errors | Truncated Frames |
| --- | :---: | :---: | :---: | :---: | :---: |
| **9,600 baud (8N1)** | **10 / 10** | **1,000 / 1,000** | 550 (`init=1`, `STOPPED`) | 0 | 0 |
| **19,200 baud (8N1)** | **10 / 10** | **1,000 / 1,000** | 550 (`init=1`, `STOPPED`) | 0 | 0 |

**Known transmitted payload (Uno `k` command) vs. actual offline decoder output on [`evidence/uart_19200_trial01.csv`](evidence/uart_19200_trial01.csv):**

```text
Expected HEX (100 bytes):
00 FF 55 AA 00 FF 55 AA 01 80 7F FE 55 AA 00 FF 45 53 50 33 32 20 4C 6F 67 69 63 20 41 6E 61 6C 79 7A 65 72 20 55 41 52 54 20 38 4E 31 20 54 65 73 74 20 2D 20 4E 6F 73 61 20 32 30 32 36 21 20 0F F0 33 CC 55 AA 00 FF 12 34 56 78 9A BC DE F1 02 04 08 10 20 40 81 C3 A5 5A E7 18 69 96 00 FF 55 AA 0D 0A

Actual CLI output (`python scripts/decode_uart.py evidence/uart_19200_trial01.csv --baud 19200`):
File: evidence/uart_19200_trial01.csv
Baud: 19200 (8N1, idle HIGH)
Capture: initial_level=1 | edges=550 | duration_us=159586 | stop_reason=STOPPED
Decoded frames: 100 (100 complete) | Framing errors: 0 | Truncated frames: 0
HEX:   00 FF 55 AA 00 FF 55 AA 01 80 7F FE 55 AA 00 FF 45 53 50 33 32 20 4C 6F 67 69 63 20 41 6E 61 6C 79 7A 65 72 20 55 41 52 54 20 38 4E 31 20 54 65 73 74 20 2D 20 4E 6F 73 61 20 32 30 32 36 21 20 0F F0 33 CC 55 AA 00 FF 12 34 56 78 9A BC DE F1 02 04 08 10 20 40 81 C3 A5 5A E7 18 69 96 00 FF 55 AA 0D 0A
ASCII: ..U...U.....U...ESP32 Logic Analyzer UART 8N1 Test - Nosa 2026! ..3.U....4Vx........ @...Z..i...U...
```

![Real hardware 19,200 baud UART 8N1 capture showing decoded bytes 'ESP32' and bit-center sample points](evidence/uart_19200_esp32_window.svg)

#### 4. Software Unit Tests (Synthetic — Not Hardware Evidence)

`python -m unittest discover -s test -v` passes **12 / 12** synthetic tests in [`test/test_decode_uart.py`](test/test_decode_uart.py), verifying:
- Valid 9,600 & 19,200 baud 8N1 frames with back-to-back bytes, stress bytes, and idle gaps
- 32-bit `micros()` rollover through `load_capture`
- Explicit framing error detection and recovery (kept distinct from truncation)
- Truncated frames ending both LOW and HIGH (ensuring mid-frame HIGH cutoffs never invent a byte)
- Short 5 µs LOW glitch rejection at `+0.5` bit (both mid-stream and right before capture end)
- Strict CSV validation (missing `# END_CSV`, count mismatch, non-alternating levels, timestamps past `duration_us`)
- Serial error/timeout raising, non-rebooting ESP32 handshake (`wait_for_boards`), and plot window clamping / final `DONE` edge retention

---

### Debugging Case Study: Initial-State False Edge

- **Symptom:** Early captures logged a phantom first transition immediately upon arming whenever the input started steady HIGH (or steady LOW under an earlier active-low inversion), reporting `Transitions: 1` on a flat wire.
- **Root cause:** Global state variables (`before` / `current`) defaulted to `0` at startup instead of sampling the actual pin level when capture began, so a wire idling at `1` (such as UART idle HIGH or `3V3`) immediately triggered `level != lastLevel` on the first poll.
- **Detection:** Tested GPIO32 tied directly to `GND` (steady LOW) and `3V3` (steady HIGH) in isolation without any toggling source.
- **Fix:** Sample `initialLevel = digitalRead(INPUT_PIN)`, `initialTime = micros()`, and `lastLevel = initialLevel` once inside `startCapture()` right after flushing `"Capturing..."`, keeping `initial_level` in CSV metadata separate from transition records.
- **Verification:** Confirmed on ESP32 hardware that steady `GND` (`initial_level=0`) and steady `3V3` (`initial_level=1`) both report `0` transitions, and all 20 hardware UART captures begin cleanly at `initial_level=1` with the first recorded edge being byte 0's falling start bit.

---

### Limitations & Deferred Scope

- **Validated envelope, not a physical ceiling:** Square-wave capture is validated through **10 kHz** (50 µs half-period) and UART 8N1 through **19,200 baud**; this is **not** a sample rate, universal bandwidth, or mapped failure ceiling above 10 kHz.
- **Polling quantization:** Software polling in `loop()` introduces ~6–9 µs p95 (8–13 µs worst) timing error; `micros()` units do not guarantee ±1 µs edge accuracy.
- **Finite single-channel capture:** 1 digital channel, 1,024-transition RAM buffer (no continuous streaming).
- **Deferred for future phases:** Multi-channel capture, desktop GUI application, I²C/SPI decoders, automatic baud/protocol detection, 115,200 baud UART / MHz rates, and a custom PCB with dedicated input protection.

---

### Saved Evidence Directory

- [`evidence/wiring_bench.jpg`](evidence/wiring_bench.jpg) & [`evidence/voltage_divider_multimeter.jpg`](evidence/voltage_divider_multimeter.jpg) — physical bench wiring and 2.935 V multimeter verification
- [`evidence/square_10khz_trial01.csv`](evidence/square_10khz_trial01.csv) & [`evidence/square_wave_summary.json`](evidence/square_wave_summary.json) — real 10 kHz capture + 50-trial square-wave & polarity summary (`f5aa85f`)
- [`evidence/uart_19200_trial01.csv`](evidence/uart_19200_trial01.csv) & [`evidence/uart_8n1_summary.json`](evidence/uart_8n1_summary.json) — real 19,200 baud capture + 20-trial UART summary (`f5aa85f`)
- [`evidence/uart_19200_esp32_window.svg`](evidence/uart_19200_esp32_window.svg) & [`evidence/square_10khz_window.svg`](evidence/square_10khz_window.svg) — script-generated SVG plots from the saved real captures

---

### 2-Minute End-to-End Demo Outline

1. **Show safety & wiring:** Point out Uno `D8` → `1 kΩ / 2 kΩ` divider (2.935 V) → ESP32 `GPIO32` + shared `GND`.
2. **Capture a live 19,200 baud UART burst:** Run `python scripts/uart_gauntlet.py --trials 1 --out output/demo` (arms ESP32 idle HIGH, fires Uno's 100-byte Timer1 UART burst, stops capture, exports CSV via `c`, verifies 100/100 bytes).
3. **Inspect raw CSV:** Open `output/demo/uart_19200_trial01.csv` to show `# initial_level,1`, `# transitions,550`, `# end_time_us`, and raw `(index, level, time_us)` edge timestamps.
4. **Run offline decoder:** Run `python scripts/decode_uart.py output/demo/uart_19200_trial01.csv --baud 19200` to reconstruct `"ESP32 Logic Analyzer UART 8N1 Test - Nosa 2026! "` and stress bytes purely from edge timestamps.
5. **Render & open SVG waveform:** Run `python scripts/plot_waveform.py output/demo/uart_19200_trial01.csv --out output/demo/wave.svg --baud 19200 --start-us 8300 --end-us 11050` and inspect the bit-center dots and decoded `'E' 'S' 'P' '3' '2'` frames.
