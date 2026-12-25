#include <Arduino.h>

// Pins
int outputPin = 8;

// Variables
int count = 1000; //No. of transitions
int counter; // store number of counts
int hert = 100; //burst in Hz
unsigned long mirco;

void setup(){
    pinMode(outputPin, OUTPUT);
    Serial.begin(112500);
    Serial.println("NOT READY!");
    delay(1000);
    Serial.println("Ready!");
    Serial.printf("Commands:\n\t s: start"); //come back and finish me
}

void hertToMicro(){
    
    mirco = ((1/hert) * 1000000) / 2;

}

void burst(){
    for ( counter = 0; counter < count; counter++){
        digitalWrite(outputPin, LOW);
        delayMicroseconds(mirco);
        digitalWrite(outputPin, HIGH);
        delayMicroseconds(mirco);
    }
    
}

void loop(){
}