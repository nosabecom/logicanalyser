#include <Arduino.h>


// Pins
int inputPin = 32;
int outputPin = 14;

// Variables
int readings;
int before;
int current;
unsigned long mills; 
int secs; 
int totalSecs; 
int mins; 
int hours; 
int totalMins;
unsigned long microsInContext;
unsigned long microsElapsed;
int timesMicrosElapsed;
int yolo = 0;
bool initialReadIf = false;
int initRead;
unsigned long initTime;
const int maxEnv = 1024;
unsigned long betweenEvents;
unsigned long timeHappened[maxEnv];
int levelItsAt[maxEnv];
int tarEnv = 20;
bool thecaptured = true;
const char* reasonStop = "NONE";
unsigned long sTime = 0;
unsigned long timeoutTime = 5000000UL;


void setup(){
    pinMode(inputPin, INPUT);
    pinMode(outputPin, OUTPUT);
    Serial.begin(115200);
    Serial.println("NOT READY!");
    delay(1000);
    Serial.println("Ready unc!\n");
    Serial.println("Commands:\n\t s = Start Program\n\t x = Stop Program\n\t p = Print Stored Events\n\t n<count> = Set number of transitions\n\t t<count> = Set time till timeout in seconds\n\t m<count> = Set number of maximum transitions\n");
}

void timing(){

    mills = millis();

    if (micros() < 1000000) {
        microsInContext = micros();
    } else {
        microsInContext = micros() % 1000000;
    }

    totalSecs = micros() / 1000000;

    if (totalSecs > 0 && totalSecs < 60){
        secs = totalSecs;
    } else if (totalSecs >= 60 && totalSecs < 3600){
        secs = totalSecs % 60;
        mins = totalSecs / 60;
    } else {
        secs = totalSecs % 60;
        totalMins = totalSecs / 60;
        mins = totalMins % 60;
        hours = totalSecs / 3600;
    }
    
}

void makeSig(){
    microsElapsed = micros() / 500000UL;

    timesMicrosElapsed = microsElapsed % 2;

    if (timesMicrosElapsed == 0) {
        digitalWrite(outputPin, HIGH);
    } else {
        digitalWrite(outputPin, LOW);
    }

}

void capture(){
    before = current;
    readings = digitalRead(inputPin);

    if (initialReadIf == false){
        initTime = micros();
        initRead = readings;
        before = readings;
        current = readings;
        initialReadIf = true;
    }

    current = readings;

    if (current != before) {
        levelItsAt[yolo] = readings;
        timeHappened[yolo] = micros();
        yolo++;
        //Serial.printf("%d,%d,%02d:%02d:%02d:%04lu\n", inputPin, readings, hours, mins, secs, millsInContext);
    } 
}

void printTing(){
    Serial.printf("Initial reading: %d, Initial Time: %lu, Transitions: %d\n", initRead, initTime, yolo);
    if (yolo > 0){
        Serial.printf("reading: %d, time(micros): %lu \n", levelItsAt[0], timeHappened[0]);
    }
    

    for(int c = 1; c < yolo; c++) {
        betweenEvents = timeHappened[c] - timeHappened[c - 1];
        Serial.printf("reading: %d, time(micros): %lu Time between last event:%lu \n", levelItsAt[c], timeHappened[c], betweenEvents);
    }

    Serial.printf("Reason for Stop: %s\n", reasonStop);
}

void isCapturing(){
    if (micros() - sTime >= timeoutTime){
        reasonStop = "TIMEOUT";
        thecaptured = true;
        Serial.printf("Timed out! Awaiting Command! Type h to get cmd list.\n");
        return;
    }
    
    if (yolo < tarEnv){
        makeSig();
        capture();
    } else if(yolo >= tarEnv){
        reasonStop = "DONE";
        thecaptured = true;
        Serial.printf("Done! Awaiting Command! Type h to get cmd list.\n");
    }
}

void takeinSerial(){
    if (Serial.available() == 0){
        return;
    }

    char ting = Serial.read();
    
    if (thecaptured == true){
        switch (ting) {
            case 's':{
                Serial.println("Capturing...\n");
                yolo = 0;
                initialReadIf = false;
                sTime = micros();
                thecaptured = false;
                reasonStop = "NONE";
                break;
            }
            case 'p':{
                printTing();
                Serial.println("Printed! Awaiting Command! Type h to get cmd list.");
                break;
            }
            case 'n':{
                int newTar = Serial.parseInt();
                if (newTar >= 1 && newTar <= maxEnv) {
                tarEnv = newTar;
                }
                break;
            }
            case 't':{
                int newTimeoutTime = Serial.parseInt();
                if (newTimeoutTime >= 1) {
                    timeoutTime = newTimeoutTime * 1000000UL;
                }
                break;
            }
            case 'm':{
                int newMaxEnv = Serial.parseInt();
                if (newMaxEnv >= 1){
                    newMaxEnv = maxEnv;
                }
                break;
            }
            case 'h':{
                Serial.println("Commands:\n\ts = Start Program\n\tx = Stop Program\n\tp = Print Stored Events\n\tn<count> = Set number of transitions\n\tt<count> = Set time till timeout in seconds\n\tm<count> = Set number of maximum transitions\n");
                break;
            }
        }
    } else {
        switch (ting) {
            case 'x':{
                reasonStop = "STOPPED";
                thecaptured = true;
                printTing();
                break;
            }
            default:
                break;
        }
    }
}

void loop(){
    takeinSerial();
    if(thecaptured == false){
        isCapturing();
    }
}

