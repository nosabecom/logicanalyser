#include <Arduino.h>

//Pins
int led_pin = 4;

void setup(){
    pinMode(led_pin, OUTPUT);
}

void loop(){
    digitalWrite(led_pin, HIGH);
    delay(200);
    digitalWrite(led_pin, LOW);
    delay(200);
}