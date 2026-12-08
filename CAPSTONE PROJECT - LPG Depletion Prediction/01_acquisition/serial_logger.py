# reads weight readings from the ESP32 (HX711 sketch) over USB serial
# and appends them to raw_readings.csv
# usage: python serial_logger.py --port COM4 --run 4
import argparse, csv, os, time
from datetime import datetime
import serial

W_MIN, W_MAX = -50.0, 2500.0   # anything outside this is flagged OUT_OF_RANGE
COLS = ["Record_ID", "Run_ID", "Timestamp", "Weight_g", "Status"]

ap = argparse.ArgumentParser()
ap.add_argument("--port", default="COM4")
ap.add_argument("--baud", type=int, default=115200)
ap.add_argument("--run", type=int, required=True)
ap.add_argument("--out", default="raw_readings.csv")
args = ap.parse_args()

new_file = not os.path.exists(args.out)
rid = 0
if not new_file:
    with open(args.out) as f:
        rid = sum(1 for _ in f) - 1

ser = serial.Serial(args.port, args.baud, timeout=3)
time.sleep(2)
print("logging run", args.run, "-> ctrl+c to stop")
with open(args.out, "a", newline="") as f:
    w = csv.writer(f)
    if new_file:
        w.writerow(COLS)
    try:
        while True:
            line = ser.readline().decode(errors="ignore").strip()
            if line == "ready":
                continue
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            rid += 1
            try:
                val = float(line)
                status = "OK" if W_MIN <= val <= W_MAX else "OUT_OF_RANGE"
            except ValueError:
                val, status = "", "READ_ERR"   # timeout or garbage line
            w.writerow([rid, args.run, ts, val, status])
            f.flush()
            print(rid, ts, val, status)
    except KeyboardInterrupt:
        print("stopped,", rid, "rows in", args.out)
ser.close()
