#include <Arduino.h>

// Pins
int outputPin = 8;

// Variables
int count = 1000; // No. of transitions (even number)
int counter;
int hert = 100;   // Burst frequency in Hz
unsigned long mirco = 5000;
bool light = false;

void hertToMicro() {
    mirco = 500000UL / hert;
}

void printValues() {
    Serial.println(F("Current Values Set:"));
    Serial.print(F("\tFrequency: "));
    Serial.print(hert);
    Serial.println(F(" Hz"));
    Serial.print(F("\tHalf-period: "));
    Serial.print(mirco);
    Serial.println(F(" us"));
    Serial.print(F("\tNo. of Transitions: "));
    Serial.println(count);
}

void printMenu() {
    Serial.println(F("Commands:"));
    Serial.println(F("\ts = Start burst"));
    Serial.println(F("\ta = 100 Hz (5000 us half-period)"));
    Serial.println(F("\tb = 1 kHz (500 us half-period)"));
    Serial.println(F("\tc = 5 kHz (100 us half-period)"));
    Serial.println(F("\td = 10 kHz (50 us half-period)"));
    Serial.println(F("\te<hz> = Custom frequency (31..25000 Hz)"));
    Serial.println(F("\tt<count> = Set even no. of transitions (2..2000)"));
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
    Serial.println(F("Uno Generator Ready!"));
    printValues();
    printMenu();
    printPrompt();
}

void burst() {
    Serial.print(F("Bursting "));
    Serial.print(count);
    Serial.print(F(" transitions at "));
    Serial.print(hert);
    Serial.print(F(" Hz ("));
    Serial.print(mirco);
    Serial.println(F(" us half-period)..."));
    Serial.flush(); // finish printing before starting timed pulses

    int devide = count / 2;
    for (counter = 0; counter < devide; counter++) {
        digitalWrite(outputPin, LOW);
        delayMicroseconds(mirco);
        digitalWrite(outputPin, HIGH);
        delayMicroseconds(mirco);
    }
    digitalWrite(outputPin, LOW);
    light = false;

    Serial.println(F("Burst Done!"));
    printPrompt();
}

void SerialInMe() {
    if (Serial.available() == 0) {
        return;
    }

    char ting = Serial.read();

    if (light == false) {
        switch (ting) {
            case 's': {
                light = true;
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
                if (newBurst >= 31 && newBurst <= 25000) {
                    hert = newBurst;
                    hertToMicro();
                    Serial.print(F("Set frequency to "));
                    Serial.print(hert);
                    Serial.print(F(" Hz ("));
                    Serial.print(mirco);
                    Serial.println(F(" us half-period)!"));
                } else {
                    Serial.println(F("Error!! Frequency must be 31..25000 Hz."));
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
}

void loop() {
    SerialInMe();

    if (light == true) {
        burst();
    }
}
