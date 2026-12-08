# Capstone Project – Prediction of LPG Cylinder Depletion Using Linear Regression on Load Cell Sensor-Based Simulated Data

**Student:** Vino Aldrin E (192511481), B.Tech CSE, SIMATS Engineering  
**Course:** CSA1604 – Data Warehousing and Data Mining  
**Course faculty:** Dr. K. V. Kanimozhi

A 10 kg bar load cell with an HX711 (24-bit analog-to-digital converter) on an ESP32 weighs a "cylinder" (a 0.4 L water bottle standing in for an LPG (Liquefied Petroleum Gas) cylinder, emptied with a straw). The readings go through ETL (Extract, Transform, Load) into a star-schema data warehouse, are analysed with OLAP (Online Analytical Processing), and a Linear Regression model predicts when the cylinder reaches the 20 % refill level. K-Means and Apriori are run on the same warehouse. The same steps are built in KNIME (Konstanz Information Miner), Orange and Power BI, and a live localhost dashboard shows the cylinder and the forecast in real time.

## Data

| Run | Source | Readings | Use |
| :---: | :--- | :---: | :--- |
| 1 | **Real** – HX711 load cell, logged with `serial_logger.py` on 08-12-2026 | 43 | sensor and calibration check, sip / noise model |
| 2 | Synthetic, modelled on Run 1 (`make_runs.py`) – sip every ~2 min | 176 | forecast training and testing |
| 3 | Synthetic, modelled on Run 1 (`make_runs.py`) – sip every ~3.5 min | 355 | forecast training and testing |

Calibration factor −423.71 (from a 414 g bottle), empty bottle 24.9 g, full 413.9 g, refill threshold 20 %.  
Level % = (W − W_empty) / (W_full − W_empty) × 100.

## Results (time-ordered 70 / 30 split)

| Run | Slope β1 (% / min) | MAE | RMSE | R² (test) | Predicted time to 20 % | Observed |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 2 | −3.0458 | 1.873 | 2.215 | 0.899 | 27.47 min | 28.13 min |
| 3 | −1.4107 | 2.019 | 2.515 | 0.899 | 58.23 min | 56.82 min |

Run 1 (real) is only 6.7 min long and stopped at 25 %; a whole-run fit gives R² = 0.96 and a slope of −11.11 % / min. Its 13-reading test split covers only two sips, so its test R² is not used.

`02_reference_python/model_comparison.py` compares Linear Regression with Polynomial Regression, Random Forest, SVR (Support Vector Regression) and kNN (k-Nearest Neighbours) on the same split – see `expected_outputs/model_comparison.csv`.

## Folders

```
01_acquisition/          esp32_loadcell.ino (calibration sketch), serial_logger.py,
                         real_readings.csv + run1_log.txt (raw real log), make_runs.py,
                         raw_readings.csv (runs 1-3), calibration_runs.csv, sensor_registry.csv
02_reference_python/     reference_pipeline.py (ETL, star schema, OLAP, regression),
                         mining_extras.py (K-Means, Apriori), model_comparison.py,
                         expected_outputs/ (every table the pipeline writes)
03_knime/                LPG_Depletion_DWDM.knwf (File > Import KNIME Workflow)
04_orange/               lpg_orange.ows + the Run 2 train / test / all files
05_powerbi/              LPG_Depletion_Dashboard.pbix
esp32_live/              esp32_live.ino (one reading per second for the dashboard)
app.py, dashboard.html   live localhost dashboard
Vino_Aldrin_E_192511481_CSA1604_DWDM_Capstone_Presentation.pptx   capstone presentation
```

## How to run

```
pip install pandas numpy scikit-learn matplotlib pyserial
cd 02_reference_python
python reference_pipeline.py
python mining_extras.py
python model_comparison.py
```

Live dashboard: upload `esp32_live/esp32_live.ino` (platform empty while it starts), close the Arduino IDE, then from this folder run `python app.py` (COM4 by default, `--port COM5` for another port). Without hardware: `python app.py --demo`. Open http://localhost:8000.

KNIME: import the `.knwf`, point the three CSV Readers at `01_acquisition`, then Reset and Execute all. Power BI: open the `.pbix` and press Refresh after KNIME has written its outputs.

## Hardware

ESP32 DevKit V1, HX711 module, 10 kg bar load cell, breadboard, jumper wires, USB cable, wooden board and a jar lid as the platform. DT → GPIO 16, SCK → GPIO 4.
