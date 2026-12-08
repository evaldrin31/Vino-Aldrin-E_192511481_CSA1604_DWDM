#include "HX711.h"
#define DT 16
#define SCK 4
HX711 scale;
float factor = 1.0; // replace with R/1000 after calibration (eg -142.0)
void setup() {
  Serial.begin(115200);
  scale.begin(DT, SCK);
  scale.set_scale(factor);
  delay(2000);
  scale.tare(); // platform must be empty here
  Serial.println("ready");
}
void loop() {
  if (scale.is_ready()) Serial.println(scale.get_units(20), 1);
  delay(8000); // get_units(20) takes ~2 s, so one reading every ~10 s
}
