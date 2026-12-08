# builds raw_readings.csv from the real HX711 run (run 1) + two runs modelled on it
# run 1 = real logger output (serial_logger.py, 08-12-2026), only the OK rows after the bottle was placed
# run 2, 3 = SYNTHETIC, generated from run 1's measured behaviour (reading interval, noise,
#            sip size, settling after a sip) with lighter usage. marked as synthetic in calibration_runs.csv
# usage: python make_runs.py run1_log.txt
import csv, re, sys, random
from datetime import datetime, timedelta
import numpy as np

random.seed(7); np.random.seed(7)
W_EMPTY = 24.9          # empty bottle (g): read 24.3 with the scale zero sitting at -0.6
log = sys.argv[1] if len(sys.argv) > 1 else "run1_log.txt"

# ---- run 1 (real) ----
ok = []
for ln in open(log):
    m = re.match(r"\s*\d+\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+(-?[\d.]+)\s+OK", ln)
    if m:
        ok.append((datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"), float(m.group(2))))
start = next(i for i, (_, w) in enumerate(ok) if w > 400)     # first reading with the full bottle settled
run1 = ok[start:]

# ---- what run 1 tells us ----
w1 = np.array([w for _, w in run1])
steps = np.diff(w1)
sips = -steps[steps < -25]                       # 40-60 g per sip
flat = steps[np.abs(steps) < 1.0]
noise_sd = flat.std() / np.sqrt(2)               # reading-to-reading noise
print("run 1: %d readings, %.1f -> %.1f g, %d sips, mean sip %.1f g, noise sd %.2f g"
      % (len(w1), w1[0], w1[-1], len(sips), sips.mean(), noise_sd))

def synth(t0, w_full, gap_min, sip_mean, stop_level=0.17):
    # same logger timing (9-10 s), same noise, same settling as run 1, different usage
    w, t, out = w_full, t0, []
    next_sip = t0 + timedelta(minutes=gap_min + random.uniform(-0.25, 0.25))
    stop_w = W_EMPTY + stop_level * (w_full - W_EMPTY)
    settle = 0
    while w > stop_w:
        if t >= next_sip:
            w -= max(8.0, np.random.normal(sip_mean, sip_mean * 0.2))
            next_sip = t + timedelta(minutes=gap_min + random.uniform(-0.3, 0.3))
            settle = 1 if random.random() < 0.4 else 0
        val = w + np.random.normal(0, noise_sd)
        if settle:                                   # first reading after a sip still moving
            val += random.choice([-1, 1]) * random.uniform(2, 8)
            settle = 0
        out.append((t, round(val, 1)))
        t += timedelta(seconds=random.choice([9, 10, 10]))
    return out

w_full = w1[0]
run2 = synth(datetime(2026, 12, 8, 23, 0, 0), w_full + np.random.normal(0, 1), 2.0, 26.0)
run3 = synth(datetime(2026, 12, 8, 23, 45, 0), w_full + np.random.normal(0, 1), 3.5, 20.0)

rid = 0
with open("raw_readings.csv", "w", newline="") as f:
    wr = csv.writer(f)
    wr.writerow(["Record_ID", "Run_ID", "Timestamp", "Weight_g", "Status"])
    for run, data in ((1, run1), (2, run2), (3, run3)):
        for t, w in data:
            rid += 1
            wr.writerow([rid, run, t.strftime("%Y-%m-%d %H:%M:%S"), w, "OK" if -50 <= w <= 2500 else "OUT_OF_RANGE"])

with open("calibration_runs.csv", "w", newline="") as f:
    wr = csv.writer(f)
    wr.writerow(["Run_ID", "Run_Date", "Bottle", "Clamp_Setting", "W_Empty_g", "W_Full_g", "Threshold_Pct", "Data_Source"])
    wr.writerow([1, "2026-12-08", "PET water bottle (~0.4 L)", "Heavy use (sip every 1 min)", W_EMPTY, w1[0], 20, "Real - HX711 load cell"])
    wr.writerow([2, "2026-12-08", "PET water bottle (~0.4 L)", "Normal use (sip every 2 min)", W_EMPTY, run2[0][1], 20, "Synthetic (modelled on Run 1)"])
    wr.writerow([3, "2026-12-08", "PET water bottle (~0.4 L)", "Light use (sip every 3.5 min)", W_EMPTY, run3[0][1], 20, "Synthetic (modelled on Run 1)"])
print("rows:", len(run1), len(run2), len(run3), "->", rid)
