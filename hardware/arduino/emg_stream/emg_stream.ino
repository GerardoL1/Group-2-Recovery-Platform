
const int EMG_PIN = A0;
const unsigned long SAMPLE_PERIOD_US = 1000;
const unsigned long BAUD_RATE = 230400;

unsigned long nextSample;

void setup() {
  Serial.begin(BAUD_RATE);
  nextSample = micros();
}

void loop() {
  unsigned long now = micros();

  if ((long)(now - nextSample) < 0) {
    return;
  }

  nextSample += SAMPLE_PERIOD_US;

  if ((long)(now - nextSample) > 10000) {
    nextSample = now + SAMPLE_PERIOD_US;
  }

  int emgValue = analogRead(EMG_PIN);

  Serial.print(now);
  Serial.print(',');
  Serial.print(emgValue);
  Serial.print('\n');
}
