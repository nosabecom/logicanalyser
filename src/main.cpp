#include <Arduino.h>
#include <stdlib.h>

// Hardware and capture limits
const uint8_t INPUT_PIN = 32;
const unsigned long SERIAL_BAUD = 115200;
const int MAX_EVENTS = 1024;
const long MIN_TIMEOUT_SECS = 1;
const long MAX_TIMEOUT_SECS = 3600; // < 71.58 min keeps captures within one 32-bit micros() wrap

// Capture configuration and sample buffers
uint8_t eventLevels[MAX_EVENTS];
unsigned long eventTimes[MAX_EVENTS];
int eventCount = 0;
int targetEvents = 20;
unsigned long timeoutUs = 5000000UL;

// Per-capture state (initial sample is stored separately from transitions)
uint8_t initialLevel = 0;
uint8_t lastLevel = 0;
unsigned long initialTime = 0;
unsigned long endTime = 0;
bool capturing = false;
const char* stopReason = "NONE";

// Line buffer for idle serial commands
char line[32];

// --- Serial command parsing helpers (idle only) ---

// Reads one newline-terminated command into `line`.
// Only called while idle because readBytesUntil() can wait up to 1 second.
void readLine() {
    size_t length = Serial.readBytesUntil('\n', line, sizeof(line) - 1);
    if (length > 0 && line[length - 1] == '\r') {
        length--; // strip Windows CRLF carriage return
    }
    line[length] = '\0';
}

// Parses a base-10 integer from `text`.
// Returns -1 (never a valid setting) if there are no digits or extra characters.
long parseNumber(const char* text) {
    char* end = nullptr;
    long value = strtol(text, &end, 10); // skips leading spaces
    if (end == text || *end != '\0') {
        return -1;
    }
    return value;
}

// --- Serial output helpers ---

void printValues() {
    Serial.printf(
        "Current Values Set:\n"
        "\tMax Transitions: %d\n"
        "\tTarget Transitions: %d\n"
        "\tTimeout: %lu secs\n",
        MAX_EVENTS,
        targetEvents,
        timeoutUs / 1000000UL
    );
}

void printMenu() {
    Serial.println(
        "Commands:\n"
        "\ts = Start capture\n"
        "\tx = Stop capture early\n"
        "\tp = Print captured transitions (human-readable)\n"
        "\tc = Export capture as CSV\n"
        "\tn<count> = Set target transitions (1..1024)\n"
        "\tt<secs> = Set capture timeout in seconds (1..3600)\n"
        "\tv = Show current values\n"
        "\th = Show command list"
    );
}

void printPrompt() {
    Serial.println("Awaiting Command... Type h to get cmd list.");
}

void printCapture() {
    unsigned long durationUs = endTime - initialTime;
    Serial.printf(
        "Initial level: %u, Initial time: %lu us, End time: %lu us, "
        "Duration: %lu us, Transitions: %d\n",
        initialLevel,
        initialTime,
        endTime,
        durationUs,
        eventCount
    );

    if (eventCount > 0) {
        Serial.printf(
            "  [0] level: %u, time: %lu us\n",
            eventLevels[0],
            eventTimes[0]
        );
    }

    for (int i = 1; i < eventCount; i++) {
        unsigned long deltaUs = eventTimes[i] - eventTimes[i - 1];
        Serial.printf(
            "  [%d] level: %u, time: %lu us, delta: %lu us\n",
            i,
            eventLevels[i],
            eventTimes[i],
            deltaUs
        );
    }

    Serial.printf("Stop reason: %s\n", stopReason);
}

void printCSV() {
    Serial.printf("# initial_level,%u\n", initialLevel);
    Serial.printf("# initial_time_us,%lu\n", initialTime);
    Serial.printf("# end_time_us,%lu\n", endTime);
    Serial.printf("# transitions,%d\n", eventCount);
    Serial.printf("# stop_reason,%s\n", stopReason);
    Serial.println("index,level,time_us");

    for (int i = 0; i < eventCount; i++) {
        Serial.printf("%d,%u,%lu\n", i, eventLevels[i], eventTimes[i]);
    }

    Serial.println("# END_CSV");
}

// --- Capture lifecycle ---

void startCapture() {
    Serial.println("Capturing...");
    Serial.flush(); // finish serial output before timing starts

    eventCount = 0;
    stopReason = "NONE";
    initialLevel = (uint8_t)digitalRead(INPUT_PIN);
    initialTime = micros();
    endTime = initialTime;
    lastLevel = initialLevel;
    capturing = true;
}

void stopCapture(const char* reason, unsigned long endMicros) {
    endTime = endMicros;
    stopReason = reason;
    capturing = false;
    Serial.printf("Capture stopped: %s\n", stopReason);
    printPrompt();
}

// Runs once per loop() while capturing. Keep this path minimal and print-free:
// any slow work here increases polling interval and risks missing fast edges.
void pollCapture() {
    uint8_t level = (uint8_t)digitalRead(INPUT_PIN);
    unsigned long now = micros(); // timestamp right after sampling the pin

    if (level != lastLevel) {
        eventLevels[eventCount] = level;
        eventTimes[eventCount] = now;
        eventCount++;
        lastLevel = level;
    }

    if (eventCount >= targetEvents) {
        stopCapture("DONE", now);
    } else if (now - initialTime >= timeoutUs) { // unsigned subtraction is rollover-safe
        stopCapture("TIMEOUT", now);
    }
}

// --- Command handling (idle) ---

void handleCommand() {
    readLine();
    if (line[0] == '\0') {
        return; // ignore blank lines (including leftover \r\n after 'x')
    }

    char cmd = line[0];
    bool takesNumber = (cmd == 'n' || cmd == 't');
    if (!takesNumber && line[1] != '\0') {
        Serial.println("Error: unknown command");
        printPrompt();
        return;
    }

    switch (cmd) {
        case 's': {
            startCapture();
            break;
        }
        case 'x': {
            // Not an error: a capture can finish just before 'x' arrives.
            Serial.println("Not capturing.");
            printPrompt();
            break;
        }
        case 'p': {
            printCapture();
            printPrompt();
            break;
        }
        case 'c': {
            printCSV();
            printPrompt();
            break;
        }
        case 'n': {
            long value = parseNumber(line + 1);
            if (value >= 1 && value <= MAX_EVENTS) {
                targetEvents = (int)value;
                Serial.printf("Set target transitions to %d.\n", targetEvents);
            } else {
                Serial.printf("Error: target transitions must be 1..%d.\n", MAX_EVENTS);
            }
            printPrompt();
            break;
        }
        case 't': {
            long value = parseNumber(line + 1);
            if (value >= MIN_TIMEOUT_SECS && value <= MAX_TIMEOUT_SECS) {
                timeoutUs = (unsigned long)value * 1000000UL;
                Serial.printf("Set timeout to %ld secs.\n", value);
            } else {
                Serial.printf(
                    "Error: timeout must be %ld..%ld secs.\n",
                    MIN_TIMEOUT_SECS,
                    MAX_TIMEOUT_SECS
                );
            }
            printPrompt();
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
            Serial.println("Error: unknown command");
            printPrompt();
            break;
        }
    }
}

void setup() {
    pinMode(INPUT_PIN, INPUT);
    Serial.begin(SERIAL_BAUD);
    Serial.println("ESP32 Logic Analyzer Ready!");
    printValues();
    printMenu();
    printPrompt();
}

void loop() {
    if (capturing) {
        if (Serial.available() > 0 && Serial.read() == 'x') {
            stopCapture("STOPPED", micros());
        }
        if (capturing) {
            pollCapture();
        }
    } else if (Serial.available() > 0) {
        handleCommand();
    }
}
