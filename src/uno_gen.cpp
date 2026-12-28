#include <Arduino.h>
#include <avr/pgmspace.h>

// Pin D8 on Arduino Uno R3 = AVR PORTB bit 0 (PB0)
const int outputPin = 8;

// Square-wave burst settings
int count = 1000;            // No. of transitions (even number)
int hert = 100;              // Burst frequency in Hz
unsigned long mirco = 5000;  // Half-period in microseconds

// Pulse-width polarity test settings (nominal 50 us pulses with 500 us gaps)
const unsigned int PULSE_US = 50;
const unsigned int GAP_US = 500;
const int PULSE_COUNT = 100; // 100 pulses = 200 transitions

// Fixed 100-byte UART 8N1 validation payload stored in Flash (PROGMEM).
// Covers 0x00, 0xFF, 0x55, 0xAA, edge-case bit patterns, readable ASCII, and mixed bytes.
const int UART_PAYLOAD_LEN = 100;
const uint8_t UART_PAYLOAD[UART_PAYLOAD_LEN] PROGMEM = {
    // 0..15: Stress patterns (0x00, 0xFF, 0x55, 0xAA, single-bit edges)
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

void hertToMicro() {
    mirco = 500000UL / hert;
}

// Wait exact hardware-timed microseconds using 16-bit Timer1 (prescaler 8 = 2 ticks/us).
// Valid range: 1..32767 us. Caller should pause interrupts for jitter-free timing.
static inline void waitTimer1Us(unsigned int us) {
    uint16_t ticks = (uint16_t)(us * 2U - 1U);
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = ticks;
    TIFR1 = _BV(OCF1A);                   // clear compare flag
    TCCR1B = _BV(WGM12) | _BV(CS11);      // CTC mode, prescaler /8 (2 MHz)
    while ((TIFR1 & _BV(OCF1A)) == 0) {}  // wait exact hardware match
    TCCR1B = 0;                           // stop Timer1
}

void printValues() {
    Serial.println(F("Current Values Set:"));
    Serial.print(F("\tFrequency: "));
    Serial.print(hert);
    Serial.println(F(" Hz"));
    Serial.print(F("\tHalf-period: "));
    Serial.print(mirco);
    Serial.println(F(" us (Timer1 hardware-timed)"));
    Serial.print(F("\tNo. of Transitions: "));
    Serial.println(count);
}

void printMenu() {
    Serial.println(F("Commands:"));
    Serial.println(F("\ts = Start hardware-timed square-wave burst (idle LOW)"));
    Serial.println(F("\ta = 100 Hz (5000 us half-period)"));
    Serial.println(F("\tb = 1 kHz (500 us half-period)"));
    Serial.println(F("\tc = 5 kHz (100 us half-period)"));
    Serial.println(F("\td = 10 kHz (50 us half-period)"));
    Serial.println(F("\te<hz> = Custom frequency (16..25000 Hz)"));
    Serial.println(F("\tt<count> = Set even no. of transitions (2..2000)"));
    Serial.println(F("\t0 = Set idle LOW on D8"));
    Serial.println(F("\t1 = Set idle HIGH on D8"));
    Serial.println(F("\tp = Fire 100x 50 us HIGH pulses (idle LOW, 200 transitions)"));
    Serial.println(F("\tq = Fire 100x 50 us LOW pulses (idle HIGH, 200 transitions)"));
    Serial.println(F("\tu = Send 100-byte UART 8N1 burst at 9600 baud (idle HIGH)"));
    Serial.println(F("\tw = Send 100-byte UART 8N1 burst at 19200 baud (idle HIGH)"));
    Serial.println(F("\tk = Print expected 100-byte UART payload in hex"));
    Serial.println(F("\tv = Show current values"));
    Serial.println(F("\th = Show command list"));
}

void printPrompt() {
    Serial.println(F("Awaiting Command... Type h to get cmd list."));
}

void setup() {
    pinMode(outputPin, OUTPUT);
    digitalWrite(outputPin, LOW);
    hertToMicro();

    Serial.begin(115200);
    Serial.println(F("NOT READY!"));
    delay(1000);
    Serial.println(F("Uno Timer1 Generator Ready!"));
    printValues();
    printMenu();
    printPrompt();
}

// Hardware-timed square-wave burst using Timer1 CTC + direct PINB toggle on D8 (PB0).
// Starts and ends cleanly at LOW with exact `count` transitions.
void burst() {
    Serial.print(F("Bursting "));
    Serial.print(count);
    Serial.print(F(" transitions at "));
    Serial.print(hert);
    Serial.print(F(" Hz ("));
    Serial.print(mirco);
    Serial.println(F(" us half-period, Timer1)..."));
    Serial.flush();

    // Ensure starting level is LOW (clear PB0)
    PORTB &= ~_BV(PB0);

    uint16_t ticks = (uint16_t)(mirco * 2UL - 1UL);
    noInterrupts();
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = ticks;
    TIFR1 = _BV(OCF1A);
    TCCR1B = _BV(WGM12) | _BV(CS11); // CTC mode, prescaler /8 (2 ticks/us)

    for (int i = 0; i < count; i++) {
        while ((TIFR1 & _BV(OCF1A)) == 0) {}
        TIFR1 = _BV(OCF1A);
        PINB = _BV(PB0); // Toggle D8 in 1 AVR instruction (0.125 us)
    }

    TCCR1B = 0;
    PORTB &= ~_BV(PB0); // Guarantee clean resting LOW
    interrupts();

    Serial.println(F("Burst Done!"));
    printPrompt();
}

// Hardware-timed isolated pulse train for explicit HIGH and LOW polarity tests.
// Caller should pre-set idle level ('0' for activeHigh, '1' for activeLow) before arming analyzer.
void pulseTrain(bool activeHigh) {
    Serial.print(F("Firing "));
    Serial.print(PULSE_COUNT);
    Serial.print(F("x "));
    Serial.print(PULSE_US);
    Serial.print(activeHigh ? F(" us HIGH") : F(" us LOW"));
    Serial.println(F(" pulses (Timer1)..."));
    Serial.flush();

    noInterrupts();
    for (int i = 0; i < PULSE_COUNT; i++) {
        if (activeHigh) {
            PORTB |= _BV(PB0);        // rising edge -> HIGH
            waitTimer1Us(PULSE_US);
            PORTB &= ~_BV(PB0);       // falling edge -> idle LOW
        } else {
            PORTB &= ~_BV(PB0);       // falling edge -> LOW
            waitTimer1Us(PULSE_US);
            PORTB |= _BV(PB0);        // rising edge -> idle HIGH
        }
        waitTimer1Us(GAP_US);
    }
    interrupts();

    Serial.println(F("Pulse Train Done!"));
    printPrompt();
}

// Helper: wait one hardware bit period on free-running Timer1 (CTC mode, prescaler /1).
static inline void waitBitTick() {
    while ((TIFR1 & _BV(OCF1A)) == 0) {}
    TIFR1 = _BV(OCF1A);
}

// Hardware-timed UART 8N1 transmitter on D8 (PB0), idle HIGH.
// Uses Timer1 prescaler /1 (16 ticks/us) for <0.05% baud error and zero cumulative drift.
// Sends 100 bytes with back-to-back frames plus deliberate idle gaps after bytes 49 and 74.
void sendUartBurst(unsigned long baud) {
    Serial.print(F("Sending "));
    Serial.print(UART_PAYLOAD_LEN);
    Serial.print(F("-byte UART 8N1 burst at "));
    Serial.print(baud);
    Serial.println(F(" baud on D8 (Timer1)..."));
    Serial.flush();

    // Exact 16 MHz ticks per bit (rounded to nearest integer)
    uint16_t bitTicks = (uint16_t)((F_CPU + (baud / 2UL)) / baud - 1UL);

    noInterrupts();
    PORTB |= _BV(PB0); // Ensure line is idle HIGH
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = bitTicks;
    TIFR1 = _BV(OCF1A);
    TCCR1B = _BV(WGM12) | _BV(CS10); // CTC mode, prescaler /1 (16 MHz)

    // Brief 4-bit idle-HIGH lead-in before first Start bit
    for (int g = 0; g < 4; g++) {
        waitBitTick();
    }

    for (int idx = 0; idx < UART_PAYLOAD_LEN; idx++) {
        uint8_t b = pgm_read_byte(&UART_PAYLOAD[idx]);

        // Start bit (LOW = 0)
        PORTB &= ~_BV(PB0);
        waitBitTick();

        // 8 data bits, LSB first (bit 0 -> bit 7)
        for (int bit = 0; bit < 8; bit++) {
            if ((b >> bit) & 0x01) {
                PORTB |= _BV(PB0);
            } else {
                PORTB &= ~_BV(PB0);
            }
            waitBitTick();
        }

        // Stop bit (HIGH = 1)
        PORTB |= _BV(PB0);
        waitBitTick();

        // Deliberate idle-HIGH gaps inside the burst (rest are back-to-back!)
        if (idx == 49) {
            for (int g = 0; g < 5; g++) {
                waitBitTick();
            }
        } else if (idx == 74) {
            for (int g = 0; g < 3; g++) {
                waitBitTick();
            }
        }
    }

    // Trailing idle-HIGH margin
    for (int g = 0; g < 4; g++) {
        waitBitTick();
    }
    TCCR1B = 0;
    PORTB |= _BV(PB0); // Remain cleanly idle HIGH
    interrupts();

    Serial.println(F("UART Burst Done!"));
    printPrompt();
}

void printUartPayloadHex() {
    Serial.print(F("UART_HEX:"));
    for (int i = 0; i < UART_PAYLOAD_LEN; i++) {
        uint8_t b = pgm_read_byte(&UART_PAYLOAD[i]);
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

void SerialInMe() {
    if (Serial.available() == 0) {
        return;
    }

    char ting = Serial.read();

    switch (ting) {
        case 's': {
            burst();
            break;
        }
        case 'a': {
            hert = 100;
            hertToMicro();
            Serial.println(F("Set frequency to 100 Hz (5000 us half-period)!"));
            printPrompt();
            break;
        }
        case 'b': {
            hert = 1000;
            hertToMicro();
            Serial.println(F("Set frequency to 1000 Hz (500 us half-period)!"));
            printPrompt();
            break;
        }
        case 'c': {
            hert = 5000;
            hertToMicro();
            Serial.println(F("Set frequency to 5000 Hz (100 us half-period)!"));
            printPrompt();
            break;
        }
        case 'd': {
            hert = 10000;
            hertToMicro();
            Serial.println(F("Set frequency to 10000 Hz (50 us half-period)!"));
            printPrompt();
            break;
        }
        case 'e': {
            int newBurst = Serial.parseInt();
            if (newBurst >= 16 && newBurst <= 25000) {
                hert = newBurst;
                hertToMicro();
                Serial.print(F("Set frequency to "));
                Serial.print(hert);
                Serial.print(F(" Hz ("));
                Serial.print(mirco);
                Serial.println(F(" us half-period)!"));
            } else {
                Serial.println(F("Error!! Frequency must be 16..25000 Hz."));
            }
            printPrompt();
            break;
        }
        case 't': {
            int newTran = Serial.parseInt();
            if (newTran >= 2 && newTran <= 2000 && (newTran % 2 == 0)) {
                count = newTran;
                Serial.print(F("Set transitions to "));
                Serial.print(count);
                Serial.println(F("!"));
            } else {
                Serial.println(F("Error!! Enter an even number from 2..2000."));
            }
            printPrompt();
            break;
        }
        case '0': {
            PORTB &= ~_BV(PB0);
            Serial.println(F("Idle set LOW on D8."));
            printPrompt();
            break;
        }
        case '1': {
            PORTB |= _BV(PB0);
            Serial.println(F("Idle set HIGH on D8."));
            printPrompt();
            break;
        }
        case 'p': {
            pulseTrain(true);
            break;
        }
        case 'q': {
            pulseTrain(false);
            break;
        }
        case 'u': {
            sendUartBurst(9600UL);
            break;
        }
        case 'w': {
            sendUartBurst(19200UL);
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
        default:
            break;
    }
}

void loop() {
    SerialInMe();
}
