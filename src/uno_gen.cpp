#include <Arduino.h>

// Pins
int outputPin = 8;

// Variables
int count = 1000; //No. of transitions
int counter; // store number of counts
int hert = 100; //burst in Hz
unsigned long mirco;
bool light = false;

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
                break;
            }
            case 'c':{
                hert = 5000;
                break;
            }
            case 'd':{
                hert = 10000;
                break;
            }
            case 'e':{
                int newBurst = Serial.parseInt();
                hert = newBurst;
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
    if (light == true){
        burst();
    }
}