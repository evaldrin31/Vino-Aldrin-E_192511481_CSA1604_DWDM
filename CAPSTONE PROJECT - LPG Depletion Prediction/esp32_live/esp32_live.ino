// live version for the dashboard: one reading about every second, 't' over serial zeroes the scale
#include "HX711.h"
#define DT 16
#define SCK 4
HX711 scale;
float factor = -423.71;
void setup() {
  Serial.begin(115200);
  scale.begin(DT, SCK);
  scale.set_scale(factor);
  delay(2000);
  scale.tare(); // platform must be empty here
  Serial.println("ready");
}
void loop() {
  if (Serial.available() && Serial.read() == 't') { scale.tare(10); Serial.println("ready"); }
  if (scale.is_ready()) Serial.println(scale.get_units(5), 1);
  delay(600);
}
