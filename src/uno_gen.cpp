#include <Arduino.h>
#include <stdlib.h>

// Hardware pin: D8 on Arduino Uno R3 maps to AVR PORTB bit 0 (PB0)
const uint8_t OUTPUT_PIN = 8;
const unsigned long SERIAL_BAUD = 115200;

// Square-wave limits (Timer1 prescaler /8 gives 2 ticks/us, max 32768 us -> >= 16 Hz)
const long MIN_FREQ_HZ = 16;
const long MAX_FREQ_HZ = 25000;
const long MIN_TRANSITIONS = 2;
const long MAX_TRANSITIONS = 2000;

// Isolated pulse-width test settings (1 tick = 50 us pulse, 10 ticks = 500 us gap)
const unsigned int PULSE_TICK_US = 50;
const int PULSE_GAP_TICKS = 10;
const int PULSE_COUNT = 100; // 100 pulses = 200 transitions

// Square-wave burst configuration
int frequencyHz = 100;
unsigned long halfPeriodUs = 5000;
int transitionCount = 1000;

// Line buffer for serial commands
char line[32];

// Known 100-byte UART 8N1 validation payload.
// Covers 0x00, 0xFF, 0x55, 0xAA, single-bit edges, readable ASCII, and mixed bytes.
const int UART_PAYLOAD_LEN = 100;
const uint8_t UART_PAYLOAD[UART_PAYLOAD_LEN] = {
    // 0..15: Stress patterns (all-0, all-1, alternating bits, single-bit edges)
    0x00, 0xFF, 0x55, 0xAA, 0x00, 0xFF, 0x55, 0xAA,
    0x01, 0x80, 0x7F, 0xFE, 0x55, 0xAA, 0x00, 0xFF,
    // 16..63: 48-byte human-readable ASCII message
    'E', 'S', 'P', '3', '2', ' ', 'L', 'o', 'g', 'i', 'c', ' ',
    'A', 'n', 'a', 'l', 'y', 'z', 'e', 'r', ' ', 'U', 'A', 'R',
    'T', ' ', '8', 'N', '1', ' ', 'T', 'e', 's', 't', ' ', '-',
    ' ', 'N', 'o', 's', 'a', ' ', '2', '0', '2', '6', '!', ' ',
    // 64..99: 36 mixed binary/pattern bytes
    0x0F, 0xF0, 0x33, 0xCC, 0x55, 0xAA, 0x00, 0xFF,
    0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF1,
    0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x81, 0xC3,
    0xA5, 0x5A, 0xE7, 0x18, 0x69, 0x96, 0x00, 0xFF,
    0x55, 0xAA, 0x0D, 0x0A
};

// --- Direct AVR port helpers for D8 (PB0) ---
// Direct port writes avoid digitalWrite()'s ~4 us software lookup overhead.

static inline void setLineHigh() {
    PORTB |= _BV(PB0);
}

static inline void setLineLow() {
    PORTB &= ~_BV(PB0);
}

static inline void toggleLine() {
    // On AVR, writing 1 to a PINB bit toggles that output pin in one instruction (0.0625 us at 16 MHz).
    PINB = _BV(PB0);
}

// --- Unified 16-bit Timer1 CTC helpers ---

// Configure Timer1 in CTC mode: count 0..(cyclesPerTick - 1), flag OCF1A, reset to 0, repeat.
static inline void startTimer1(uint8_t clockBits, uint16_t cyclesPerTick) {
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = cyclesPerTick - 1U;
    TIFR1 = _BV(OCF1A);              // clear any old compare-match flag
    TCCR1B = _BV(WGM12) | clockBits; // CTC mode + chosen prescaler
}

// Wait for the next Timer1 compare match and clear the flag.
static inline void waitTimer1Tick() {
    while ((TIFR1 & _BV(OCF1A)) == 0) {}
    TIFR1 = _BV(OCF1A);
}

static inline void stopTimer1() {
    TCCR1B = 0;
}

// --- Serial command parsing helpers ---

void readLine() {
    size_t length = Serial.readBytesUntil('\n', line, sizeof(line) - 1);
    if (length > 0 && line[length - 1] == '\r') {
        length--;
    }
    line[length] = '\0';
}

long parseNumber(const char* text) {
    char* end = nullptr;
    long value = strtol(text, &end, 10);
    if (end == text || *end != '\0') {
        return -1;
    }
    return value;
}

// --- Serial output helpers ---

void printValues() {
    Serial.println(F("Current Values Set:"));
    Serial.print(F("\tFrequency: "));
    Serial.print(frequencyHz);
    Serial.println(F(" Hz"));
    Serial.print(F("\tHalf-period: "));
    Serial.print(halfPeriodUs);
    Serial.println(F(" us (Timer1 hardware-timed)"));
    Serial.print(F("\tTransitions: "));
    Serial.println(transitionCount);
}

void printMenu() {
    Serial.println(F("Commands:"));
    Serial.println(F("\ts = Start hardware-timed square-wave burst (idle LOW)"));
    Serial.println(F("\tf<hz> = Set square-wave frequency (16..25000 Hz)"));
    Serial.println(F("\tn<count> = Set even transition count (2..2000)"));
    Serial.println(F("\t0 = Set D8 idle LOW"));
    Serial.println(F("\t1 = Set D8 idle HIGH"));
    Serial.println(F("\tp = Fire 100x 50 us HIGH pulses (idle LOW, 200 transitions)"));
    Serial.println(F("\tq = Fire 100x 50 us LOW pulses (idle HIGH, 200 transitions)"));
    Serial.println(F("\tu9600 = Send 100-byte UART 8N1 burst at 9600 baud (idle HIGH)"));
    Serial.println(F("\tu19200 = Send 100-byte UART 8N1 burst at 19200 baud (idle HIGH)"));
    Serial.println(F("\tk = Print expected 100-byte UART payload in hex"));
    Serial.println(F("\tv = Show current values"));
    Serial.println(F("\th = Show command list"));
}

void printPrompt() {
    Serial.println(F("Awaiting Command... Type h to get cmd list."));
}

void setFrequency(int hz) {
    frequencyHz = hz;
    halfPeriodUs = 500000UL / (unsigned long)hz;
    Serial.print(F("Set frequency to "));
    Serial.print(frequencyHz);
    Serial.print(F(" Hz ("));
    Serial.print(halfPeriodUs);
    Serial.println(F(" us half-period)."));
}

// --- Signal generators ---
// Interrupts are disabled during bursts so Timer0's millis() ISR cannot delay edges.
// Serial input is not serviced while a burst runs (though the UART hardware FIFO can
// still hold 2-3 bytes until interrupts resume).

void sendSquareWave() {
    Serial.print(F("Bursting "));
    Serial.print(transitionCount);
    Serial.print(F(" transitions at "));
    Serial.print(frequencyHz);
    Serial.print(F(" Hz ("));
    Serial.print(halfPeriodUs);
    Serial.println(F(" us half-period, Timer1)..."));
    Serial.flush();

    uint16_t ticksPerHalf = (uint16_t)(halfPeriodUs * 2UL); // prescaler /8 = 2 ticks/us

    noInterrupts();
    setLineLow();
    startTimer1(_BV(CS11), ticksPerHalf);

    for (int i = 0; i < transitionCount; i++) {
        waitTimer1Tick();
        toggleLine();
    }

    stopTimer1();
    setLineLow(); // guarantee clean resting LOW
    interrupts();

    Serial.println(F("Burst Done!"));
    printPrompt();
}

// Caller should pre-set idle level ('0' for activeHigh, '1' for activeLow) before arming analyzer.
// Uses a continuous 50 us Timer1 tick: 1 tick pulse + 10 ticks gap (500 us) with zero restart jitter.
void sendPulses(bool activeHigh) {
    Serial.print(F("Firing "));
    Serial.print(PULSE_COUNT);
    Serial.print(F("x "));
    Serial.print(PULSE_TICK_US);
    Serial.print(activeHigh ? F(" us HIGH") : F(" us LOW"));
    Serial.println(F(" pulses (Timer1)..."));
    Serial.flush();

    uint16_t ticksPerStep = PULSE_TICK_US * 2U; // prescaler /8 = 2 ticks/us

    noInterrupts();
    if (activeHigh) {
        setLineLow();
    } else {
        setLineHigh();
    }

    startTimer1(_BV(CS11), ticksPerStep);
    waitTimer1Tick(); // align first pulse edge to a clean tick boundary

    for (int i = 0; i < PULSE_COUNT; i++) {
        if (activeHigh) {
            setLineHigh();
            waitTimer1Tick();
            setLineLow();
        } else {
            setLineLow();
            waitTimer1Tick();
            setLineHigh();
        }
        for (int g = 0; g < PULSE_GAP_TICKS; g++) {
            waitTimer1Tick();
        }
    }

    stopTimer1();
    interrupts();

    Serial.println(F("Pulse Train Done!"));
    printPrompt();
}

// Hardware-timed UART 8N1 transmitter on D8 (PB0), idle HIGH, LSB first.
// Prescaler /1 (16 MHz) gives <0.05% divider rounding error (actual rate also reflects
// the Uno board's ceramic resonator tolerance). Includes deliberate idle gaps after bytes 49 & 74.
void sendUartBurst(unsigned long baud) {
    Serial.print(F("Sending "));
    Serial.print(UART_PAYLOAD_LEN);
    Serial.print(F("-byte UART 8N1 burst at "));
    Serial.print(baud);
    Serial.println(F(" baud on D8 (Timer1)..."));
    Serial.flush();

    uint16_t cyclesPerBit = (uint16_t)((F_CPU + (baud / 2UL)) / baud);

    noInterrupts();
    setLineHigh(); // ensure idle HIGH
    startTimer1(_BV(CS10), cyclesPerBit); // prescaler /1 (16 ticks/us)

    // Brief 4-bit idle-HIGH lead-in before first Start bit
    for (int g = 0; g < 4; g++) {
        waitTimer1Tick();
    }

    for (int idx = 0; idx < UART_PAYLOAD_LEN; idx++) {
        uint8_t byteVal = UART_PAYLOAD[idx];

        // Start bit (LOW = 0)
        setLineLow();
        waitTimer1Tick();

        // 8 data bits, LSB first; shift in place so every bit has identical timing on AVR
        for (int bit = 0; bit < 8; bit++) {
            if (byteVal & 0x01) {
                setLineHigh();
            } else {
                setLineLow();
            }
            byteVal >>= 1;
            waitTimer1Tick();
        }

        // Stop bit (HIGH = 1)
        setLineHigh();
        waitTimer1Tick();

        // Deliberate idle-HIGH gaps inside the burst (all other frames are back-to-back)
        if (idx == 49) {
            for (int g = 0; g < 5; g++) {
                waitTimer1Tick();
            }
        } else if (idx == 74) {
            for (int g = 0; g < 3; g++) {
                waitTimer1Tick();
            }
        }
    }

    // Trailing idle-HIGH margin
    for (int g = 0; g < 4; g++) {
        waitTimer1Tick();
    }

    stopTimer1();
    setLineHigh();
    interrupts();

    Serial.println(F("UART Burst Done!"));
    printPrompt();
}

void printUartPayloadHex() {
    Serial.print(F("UART_HEX:"));
    for (int i = 0; i < UART_PAYLOAD_LEN; i++) {
        uint8_t b = UART_PAYLOAD[i];
        if (b < 0x10) {
            Serial.print('0');
        }
        Serial.print(b, HEX);
        if (i < UART_PAYLOAD_LEN - 1) {
            Serial.print(' ');
        }
    }
    Serial.println();
    printPrompt();
}

// --- Command handling ---

void handleCommand() {
    readLine();
    if (line[0] == '\0') {
        return;
    }

    char cmd = line[0];
    bool takesNumber = (cmd == 'f' || cmd == 'n' || cmd == 'u');
    if (!takesNumber && line[1] != '\0') {
        Serial.println(F("Error: unknown command"));
        printPrompt();
        return;
    }

    switch (cmd) {
        case 's': {
            sendSquareWave();
            break;
        }
        case 'f': {
            long hz = parseNumber(line + 1);
            if (hz >= MIN_FREQ_HZ && hz <= MAX_FREQ_HZ) {
                setFrequency((int)hz);
            } else {
                Serial.println(F("Error: frequency must be 16..25000 Hz."));
            }
            printPrompt();
            break;
        }
        case 'n': {
            long count = parseNumber(line + 1);
            if (count >= MIN_TRANSITIONS && count <= MAX_TRANSITIONS && (count % 2 == 0)) {
                transitionCount = (int)count;
                Serial.print(F("Set transitions to "));
                Serial.print(transitionCount);
                Serial.println(F("."));
            } else {
                Serial.println(F("Error: transitions must be an even number from 2..2000."));
            }
            printPrompt();
            break;
        }
        case '0': {
            setLineLow();
            Serial.println(F("Idle set LOW on D8."));
            printPrompt();
            break;
        }
        case '1': {
            setLineHigh();
            Serial.println(F("Idle set HIGH on D8."));
            printPrompt();
            break;
        }
        case 'p': {
            sendPulses(true);
            break;
        }
        case 'q': {
            sendPulses(false);
            break;
        }
        case 'u': {
            long baud = parseNumber(line + 1);
            if (baud == 9600L || baud == 19200L) {
                sendUartBurst((unsigned long)baud);
            } else {
                Serial.println(F("Error: UART baud must be 9600 or 19200."));
                printPrompt();
            }
            break;
        }
        case 'k': {
            printUartPayloadHex();
            break;
        }
        case 'v': {
            printValues();
            printPrompt();
            break;
        }
        case 'h': {
            printMenu();
            printPrompt();
            break;
        }
        default: {
            Serial.println(F("Error: unknown command"));
            printPrompt();
            break;
        }
    }
}

void setup() {
    pinMode(OUTPUT_PIN, OUTPUT);
    setLineLow();

    Serial.begin(SERIAL_BAUD);
    Serial.println(F("Uno Timer1 Generator Ready!"));
    printValues();
    printMenu();
    printPrompt();
}

void loop() {
    if (Serial.available() > 0) {
        handleCommand();
    }
}
