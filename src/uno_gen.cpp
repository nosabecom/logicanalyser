#include <Arduino.h>

// Pins
int outputPin = 8;

// Variables
int count = 1000; //No. of transitions
int counter; // store number of counts
int hert = 100; //burst in Hz
unsigned long mirco;
bool light = false;

//text

void setup(){
    pinMode(outputPin, OUTPUT);
    Serial.begin(112500);
    Serial.println("NOT READY!");
    delay(1000);
    Serial.println("Ready!");
    Serial.printf("Current Values Set:\n\t Default Burst Set: %i\n\t No. of Transitions: 1000\n\t", hert);
    Serial.printf("Commands:\n\t s: Start burst\n\t a: 100 Hz burst\n\t b: 1 kHz burst\n\t c: 5 kHz burst\n\t d: 10 kHz burst\n\t e<number>: Set transition burst (in Hz)\n\t e<number>: Set no. of Transitions\n\t x: Stop burst");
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
    digitalWrite(outputPin, LOW);   
}

void SerialInMe(){
    if (Serial.available() == 0){
        return;
    }

    char ting = Serial.read();

    if (light == false){
        switch(ting){
            case 's':{
                light = true;
                break;
            }
            case 'a':{
                hert = 100;
                hertToMicro();
                break;
            }
            case 'b':{
                hert = 1000;
                hertToMicro();
                break;
            }
            case 'c':{
                hert = 5000;
                hertToMicro();
                break;
            }
            case 'd':{
                hert = 10000;
                hertToMicro();
                break;
            }
            case 'e':{
                int newBurst = Serial.parseInt();
                hert = newBurst;
                hertToMicro();
                break;
            }
            case 't':{
                int newTran = Serial.parseInt();
                count = newTran;
                break;
            }
        }
    } else {
        switch(ting){
            case 'x':{
                light = false;
            }
            default:
                break;
        }
    }
}

void loop(){
    SerialInMe();

    if (light == true){
        burst();
    }
}