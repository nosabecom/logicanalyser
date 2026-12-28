#include <Arduino.h>


// Pins
int inputPin = 32;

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
unsigned long timeoutSecs = timeoutTime / 1000000UL;

// --- Human-readable print helpers (centralized) ---
void printValues(){
    Serial.printf("Current Values Set:\n\t Max Transitions: %d\n\t Target No. of transitions: %d\n\t Time till Timeout: %lu secs\n", maxEnv, tarEnv, timeoutSecs);
}

void printMenu(){
    Serial.println("Commands:\n\t s = Start Program\n\t x = Stop Program\n\t p = Print Stored Transitions\n\t n<count> = Set target number of transitions\n\t t<count> = Set time till timeout in seconds\n\t v = Show Current Values\n\t c = Print CSV");
}

void printPrompt(){
    Serial.println("Awaiting Command... Type h to get cmd list.");
}

void printInvalid(){
    Serial.println("Error!! Invalid number!");
    printPrompt();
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

void printCSV(){
    Serial.printf("# init_reading,%d\n# init_time_us,%lu\n# transitions,%d\n# stop_reason,%s\n# time_units,micros\n", initRead, initTime, yolo, reasonStop);
    Serial.printf("index,level,time\n");

    for(int d = 0; d < yolo; d++) {
        Serial.printf("%d,%d,%lu\n", d, levelItsAt[d], timeHappened[d]);
    }

    Serial.printf("#END_CSV\n");

}

void setup(){
    pinMode(inputPin, INPUT);
    Serial.begin(115200);
    Serial.printf("Ready unc!\n");
    printValues();
    printMenu();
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

void isCapturing(){
    if (micros() - sTime >= timeoutTime){
        reasonStop = "TIMEOUT";
        thecaptured = true;
        Serial.print("Timed out! ");
        printPrompt();
        return;
    }
    
    if (yolo < tarEnv){
        capture();
    } else if(yolo >= tarEnv){
        reasonStop = "DONE";
        thecaptured = true;
        Serial.print("Done! ");
        printPrompt();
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
                Serial.print("Printed! ");
                printPrompt();
                break;
            }
            case 'n':{
                int newTar = Serial.parseInt();
                if (newTar >= 1 && newTar <= maxEnv) {
                    tarEnv = newTar;
                    Serial.printf("Set no. of transitions to %d! ", newTar);
                    printPrompt();
                } else {
                    printInvalid();
                }
                break;
            }
            case 't':{
                int newTimeoutTime = Serial.parseInt();
                if (newTimeoutTime >= 1 && newTimeoutTime <= 3600) {
                    timeoutTime = newTimeoutTime * 1000000UL;
                    timeoutSecs = timeoutTime / 1000000UL;
                    Serial.printf("Set Timeout Time to %lu secs! ", timeoutSecs);
                    printPrompt();
                } else {
                    printInvalid();
                }
                break;
            }
            case 'v':{
                printValues();
                printPrompt();
                break;
            }
            case 'c':{
                printCSV();
                printPrompt();
                break;
            }
            case 'h':{
                printMenu();
                printPrompt();
                break;
            }
        }
    } else {
        switch (ting) {
            case 'x':{
                reasonStop = "STOPPED";
                thecaptured = true;
                Serial.print("Stopped program. ");
                printPrompt();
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

