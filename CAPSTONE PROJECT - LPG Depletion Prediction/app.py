# live LPG cylinder dashboard - reads the ESP32 + HX711 over USB serial and serves a web page
#   live:  python app.py
#   demo:  python app.py --demo          (no hardware, simulated cylinder)
# then open http://localhost:8000
# every reading is appended to 01_acquisition/live_readings.csv and 01_acquisition/all_readings.csv
# (all_readings = runs 1-3 from raw_readings.csv + every live run, same columns -> point KNIME at it)
# each live run also gets its row in 01_acquisition/calibration_runs.csv so the KNIME join works
# the dashboard reads KNIME's model_summary.csv (03_knime_outputs) and shows it next to the live model
import argparse, csv, json, os, random, statistics, threading, time, webbrowser
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ap = argparse.ArgumentParser()
ap.add_argument("--port", default="COM4")
ap.add_argument("--baud", type=int, default=115200)
ap.add_argument("--demo", action="store_true")
ap.add_argument("--http", type=int, default=8000)
ap.add_argument("--wempty", type=float, default=24.9)
ap.add_argument("--wfull", type=float, default=413.9, help="weight of a full cylinder (100%%)")
ap.add_argument("--threshold", type=float, default=20.0)
args = ap.parse_args()

HERE = os.path.dirname(os.path.abspath(__file__))
ACQ = os.path.join(HERE, "01_acquisition") if os.path.isdir(os.path.join(HERE, "01_acquisition")) else HERE
COLS = ["Record_ID", "Run_ID", "Timestamp", "Weight_g", "Status"]
CAL_COLS = ["Run_ID", "Run_Date", "Bottle", "Clamp_Setting", "W_Empty_g", "W_Full_g", "Threshold_Pct", "Data_Source"]
if args.demo:
    LIVE, ALL, CAL = os.path.join(HERE, "demo_readings.csv"), None, None
else:
    LIVE, ALL, CAL = os.path.join(ACQ, "live_readings.csv"), os.path.join(ACQ, "all_readings.csv"), os.path.join(ACQ, "calibration_runs.csv")


def read_rows(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def start_ids():
    # carry on numbering after whatever is already on disk, so restarts never reuse a Run_ID / Record_ID
    if ALL and not os.path.exists(ALL) and os.path.exists(os.path.join(ACQ, "raw_readings.csv")):
        with open(os.path.join(ACQ, "raw_readings.csv")) as src, open(ALL, "w", newline="") as dst:
            dst.write(src.read())
    run = rid = 0
    for path in (ALL, LIVE, CAL):
        for r in read_rows(path):
            try:
                run = max(run, int(float(r.get("Run_ID") or 0)))
                rid = max(rid, int(float(r.get("Record_ID") or 0)))
            except ValueError:
                pass
    return run, rid


RUN0, RID0 = start_ids()

W_MIN, W_MAX, SPIKE_G, NO_CYL_G, REFILL_G = -50.0, 2500.0, 50.0, 8.0, 60.0
lock = threading.Lock()
S = {
    "mode": "demo" if args.demo else "live", "port": args.port, "connected": False, "port_msg": "",
    "w_empty": args.wempty, "w_full": args.wfull, "cfg_full": args.wfull, "auto_full": False, "threshold": args.threshold, "run": RUN0,
    "run_start": None, "readings": [], "events": [], "last_t": None, "rid": RID0, "cal_full": None,
    "filtered": 0, "total": 0, "present": False, "pending": None, "crossed": set(),
}
ser = None


def event(kind, msg):
    S["events"].insert(0, {"t": time.time(), "kind": kind, "msg": msg})
    del S["events"][60:]


def write_csv(t, w, status):
    S["rid"] += 1
    row = [S["rid"], S["run"], datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"), "" if w is None else w, status]
    for path in (LIVE, ALL):
        if not path:
            continue
        new = not os.path.exists(path)
        try:
            with open(path, "a", newline="") as f:
                wr = csv.writer(f)
                if new:
                    wr.writerow(COLS)
                wr.writerow(row)
        except PermissionError:
            pass                                          # file open in Excel, skip this row for that file


def save_cal():
    # add or update this run's row in calibration_runs.csv
    if not CAL or S["run_start"] is None or S["w_full"] is None:
        return
    if S["cal_full"] is not None and abs(S["cal_full"] - S["w_full"]) < 0.05 and S.get("cal_run") == S["run"] \
            and S.get("cal_empty") == S["w_empty"] and S.get("cal_thr") == S["threshold"]:
        return
    rows = [r for r in read_rows(CAL) if str(r.get("Run_ID")).split(".")[0] != str(S["run"])]
    rows.append({"Run_ID": S["run"], "Run_Date": datetime.fromtimestamp(S["run_start"]).strftime("%Y-%m-%d"),
                 "Bottle": "PET water bottle (~0.4 L)", "Clamp_Setting": "Live dashboard run",
                 "W_Empty_g": S["w_empty"], "W_Full_g": round(S["w_full"], 1), "Threshold_Pct": S["threshold"],
                 "Data_Source": "Real - HX711 live dashboard"})
    rows.sort(key=lambda r: int(float(r["Run_ID"])))
    try:
        with open(CAL, "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=CAL_COLS, extrasaction="ignore")
            wr.writeheader(); wr.writerows(rows)
        S["cal_full"], S["cal_run"], S["cal_empty"], S["cal_thr"] = S["w_full"], S["run"], S["w_empty"], S["threshold"]
    except PermissionError:
        event("warn", "calibration_runs.csv is open in another program (Excel?), could not update it")


def level_of(w):
    if S["w_full"] is None or S["w_full"] - S["w_empty"] < 5:
        return None
    return max(0.0, min(100.0, (w - S["w_empty"]) / (S["w_full"] - S["w_empty"]) * 100))


def new_run(t, w):
    # full = the known full weight of the cylinder (settings), not whatever happens to be placed.
    # only if a heavier cylinder goes on does full move up to that weight
    S["run"] += 1
    S["run_start"], S["readings"], S["crossed"] = t, [], set()
    if w > S["cfg_full"] + 5:
        S["cfg_full"] = w
        S["auto_full"] = True
        event("run", f"Cylinder placed at {w:.1f} g, heavier than the saved full weight, so full is now {w:.1f} g (run {S['run']})")
    else:
        S["auto_full"] = False
        lvl = (w - S["w_empty"]) / (S["cfg_full"] - S["w_empty"]) * 100
        event("run", f"Cylinder placed at {w:.1f} g ({max(0, lvl):.0f}% of the {S['cfg_full']:.1f} g full weight), run {S['run']} started")
    S["w_full"] = S["cfg_full"]


def accept(t, w):
    # w is a confirmed reading (not a spike)
    if not S["present"]:
        if w > NO_CYL_G:
            S["present"] = True
            new_run(t, w)
        else:
            S["last_t"] = t
            return
    elif w < NO_CYL_G:
        S["present"] = False
        event("info", "Cylinder removed from the platform")
        S["last_t"] = t
        return
    elif S["readings"] and w - S["readings"][-1]["w"] > REFILL_G:
        event("run", "Weight jumped up, treating it as a refill")
        new_run(t, w)
    if S["auto_full"] and len(S["readings"]) < 6 and w > S["w_full"]:
        S["w_full"] = S["cfg_full"] = w                   # settle the full weight over the first readings
    lvl = level_of(w)
    S["readings"].append({"t": t, "w": round(w, 1), "lvl": None if lvl is None else round(lvl, 2)})
    del S["readings"][:-4000]
    S["last_t"] = t
    save_cal()
    if lvl is not None:
        for mark, kind, msg in ((50, "info", "Half the gas used"), (S["threshold"] + 5, "warn", "Approaching the refill level"),
                                (S["threshold"], "alert", "Refill level reached, book a refill"), (3, "alert", "Cylinder is empty")):
            if lvl <= mark and mark not in S["crossed"]:
                S["crossed"].add(mark)
                event(kind, f"{msg} ({lvl:.1f}%)")


def ingest(w):
    t = time.time()
    with lock:
        S["total"] += 1
        if w is None:
            write_csv(t, None, "READ_ERR")
            return
        S["last_raw"], S["last_t"] = w, t
        if not W_MIN <= w <= W_MAX:
            S["filtered"] += 1
            write_csv(t, w, "OUT_OF_RANGE")
            S["oor"] = S.get("oor", 0) + 1
            if S["oor"] == 1:
                event("filter", f"Out-of-range reading ignored ({w:.1f} g)")
            if S["oor"] == 3 and w < 0:
                event("alert", f"Scale keeps reading {w:.0f} g. It was zeroed with something on it: clear the platform and press Zero the scale")
            return
        S["oor"] = 0
        p, S["pending"] = S["pending"], None
        if p is not None:
            if abs(w - p[1]) <= SPIKE_G / 2:              # the jump held, so it was real
                write_csv(*p, "OK"); accept(*p)
            else:
                S["filtered"] += 1
                write_csv(*p, "SPIKE")
                event("filter", f"Spike filtered ({p[1]:.1f} g)")
        ref = S["readings"][-1]["w"] if (S["present"] and S["readings"]) else 0.0
        if abs(w - ref) > SPIKE_G:
            S["pending"] = (t, w)                         # wait one reading before trusting a big jump
            return
        write_csv(t, w, "OK")
        accept(t, w)


def fit():
    pts = [r for r in S["readings"] if r["lvl"] is not None]
    if len(pts) < 6 or pts[-1]["t"] - pts[0]["t"] < 30:
        return None
    t0 = S["run_start"]
    x = [(r["t"] - t0) / 60 for r in pts]
    y = [r["lvl"] for r in pts]
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx == 0:
        return None
    b1 = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx
    b0 = my - b1 * mx
    ss_res = sum((b - (b0 + b1 * a)) ** 2 for a, b in zip(x, y))
    ss_tot = sum((b - my) ** 2 for b in y)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0
    return b0, b1, r2, len(pts)


_km = {"mtime": None, "data": None}


def knime_models():
    # model_summary.csv written by KNIME (03_knime_outputs), else the reference copy
    cands = [os.path.join(HERE, "03_knime_outputs", "model_summary.csv"),
             os.path.join(HERE, "02_reference_python", "expected_outputs", "model_summary.csv")]
    path = next((p for p in cands if os.path.exists(p)), None)
    if not path:
        return None
    mt = os.path.getmtime(path)
    if _km["mtime"] == mt and _km.get("path") == path:
        return _km["data"]
    rows, cal = read_rows(path), {str(r["Run_ID"]).split(".")[0]: r for r in read_rows(CAL or os.path.join(ACQ, "calibration_runs.csv"))}
    def pick(r, *keys):
        for k in r:
            if any(x.lower() in k.lower() for x in keys):
                try: return float(r[k])
                except (TypeError, ValueError): return None
        return None
    out = []
    for i, r in enumerate(rows):
        run = r.get("Run_ID") or r.get("Simulation_Key")
        run = str(run).split(".")[0] if run else None
        out.append({"run": run, "slope": pick(r, "beta1", "slope"), "r2": pick(r, "r2", "r^2"),
                    "tstar": pick(r, "t_star_predicted", "tstar", "time to"),
                    "source": cal.get(run, {}).get("Data_Source", "") if run else "KNIME regression output"})
    data = {"file": os.path.relpath(path, HERE), "updated": mt, "runs": out}
    _km.update(mtime=mt, path=path, data=data)
    return data


def snapshot():
    with lock:
        now = time.time()
        cur = S["readings"][-1] if (S["present"] and S["readings"]) else None
        f = fit() if cur else None
        st = {}
        if f:
            b0, b1, r2, n = f
            x_now = (now - S["run_start"]) / 60
            span = S["w_full"] - S["w_empty"]
            st = {"b0": round(b0, 3), "b1": round(b1, 4), "r2": round(r2, 3), "n": n,
                  "rate_gpm": round(-b1 / 100 * span, 2), "rate_ppm": round(-b1, 3)}
            if b1 < -1e-4:
                st["t_thr_s"] = max(0, ((S["threshold"] - b0) / b1 - x_now) * 60)
                st["t_empty_s"] = max(0, ((0 - b0) / b1 - x_now) * 60)
        lvl = cur["lvl"] if cur else None
        if not S["present"]:
            status = "none"
        elif lvl is None:
            status = "ok"
        elif lvl <= 3:
            status = "empty"
        elif lvl <= S["threshold"]:
            status = "refill"
        elif lvl <= S["threshold"] + 5:
            status = "low"
        else:
            status = "ok"
        return {
            "mode": S["mode"], "port": S["port"], "connected": S["connected"], "port_msg": S["port_msg"],
            "age": None if S["last_t"] is None else round(now - S["last_t"], 1), "now": now,
            "run": S["run"], "run_start": S["run_start"], "w_empty": S["w_empty"], "w_full": S["w_full"],
            "threshold": S["threshold"], "status": status,
            "weight": cur["w"] if cur else None, "level": lvl,
            "net": round(cur["w"] - S["w_empty"], 1) if cur else None,
            "readings": [[round(r["t"] - S["run_start"], 1), r["w"], r["lvl"]] for r in S["readings"][-1500:]] if cur else [],
            "stats": st, "events": S["events"][:40], "total": S["total"], "filtered": S["filtered"],
            "valid": len(S["readings"]), "knime": knime_models(), "last_raw": S.get("last_raw"),
            "files": {"live": os.path.relpath(LIVE, HERE), "all": ALL and os.path.relpath(ALL, HERE)},
        }


def command(c, q):
    with lock:
        if c == "tare":
            if ser:
                ser.write(b"t")
            elif S["mode"] == "demo":
                demo_state["offset"] = -demo_state["true"]
            event("info", "Scale zeroed (tare). Keep the platform empty while it settles")
        elif c == "full" and S["present"] and S["readings"]:
            S["w_full"] = S["cfg_full"] = S["readings"][-1]["w"]
            for r in S["readings"]:
                l = level_of(r["w"]); r["lvl"] = None if l is None else round(l, 2)
            save_cal()
            event("info", f"Full weight set to {S['w_full']:.1f} g")
        elif c == "newrun" and S["readings"]:
            new_run(time.time(), S["readings"][-1]["w"]); save_cal()
        elif c == "settings":
            try:
                if q.get("wempty"): S["w_empty"] = float(q["wempty"][0])
                if q.get("wfull"): S["w_full"] = S["cfg_full"] = float(q["wfull"][0])
                if q.get("thr"): S["threshold"] = float(q["thr"][0]); S["crossed"] = set()
            except ValueError:
                return False
            for r in S["readings"]:
                l = level_of(r["w"]); r["lvl"] = None if l is None else round(l, 2)
            save_cal()
            event("info", f"Settings saved: empty {S['w_empty']:.1f} g, full {S['w_full'] or 0:.1f} g, refill at {S['threshold']:.0f}%")
    return True


# ---------- sources ----------
def serial_loop():
    global ser
    import serial
    while True:
        try:
            ser = serial.Serial()
            ser.port, ser.baudrate, ser.timeout = args.port, args.baud, 2
            ser.dtr = False; ser.rts = False                 # keeps the ESP32 from rebooting (and re-zeroing) on connect
            ser.open()
            with lock:
                S["connected"], S["port_msg"] = True, ""
                event("info", f"Connected to the ESP32 on {args.port}")
            while True:
                line = ser.readline().decode(errors="ignore").strip()
                if not line:
                    continue
                if line == "ready":
                    with lock: event("info", "ESP32 started and zeroed the scale")
                    continue
                if line[0] in "-0123456789.":
                    try:
                        ingest(float(line))
                    except ValueError:
                        ingest(None)
        except Exception as e:
            msg = str(e)
            with lock:
                if S["connected"]:
                    event("alert", f"Lost the connection to {args.port}")
                S["connected"] = False
                S["port_msg"] = ("COM port busy. Close the Arduino Serial Monitor." if "denied" in msg.lower()
                                 else f"Can't open {args.port}. Check the USB cable.")
            ser = None
            time.sleep(3)


demo_state = {"true": 0.0, "offset": 0.0}


def demo_loop():
    with lock:
        S["connected"] = True
        event("info", "Demo mode: simulated cylinder, no hardware connected")
    full, empty = 413.9, args.wempty
    while True:
        for _ in range(4):
            demo_state["true"] = 0.0; ingest(round(random.gauss(0, 0.15) + demo_state["offset"], 1)); time.sleep(1)
        w = full + random.gauss(0, 1)
        next_sip, k = random.randint(6, 10), 0
        while w > empty + 0.1 * (full - empty):
            k += 1
            wobble = 0
            if k >= next_sip:
                w -= random.uniform(14, 30)
                next_sip = k + random.randint(6, 11)
                wobble = random.choice([-1, 1]) * random.uniform(2, 6) if random.random() < 0.4 else 0
            demo_state["true"] = w
            val = w + random.gauss(0, 0.16) + wobble + demo_state["offset"]
            if random.random() < 0.01:
                val = random.choice([8388.6, w + 240])
            ingest(round(val, 1))
            time.sleep(1)
        for _ in range(3):
            demo_state["true"] = w; ingest(round(w + random.gauss(0, 0.16), 1)); time.sleep(1)


# ---------- web ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            self.send(200, open(os.path.join(HERE, "dashboard.html"), "rb").read(), "text/html; charset=utf-8")
        elif u.path == "/api/state":
            self.send(200, json.dumps(snapshot()).encode(), "application/json")
        elif u.path == "/api/cmd":
            q = parse_qs(u.query)
            ok = command(q.get("c", [""])[0], q)
            self.send(200 if ok else 400, b'{"ok":%s}' % (b"true" if ok else b"false"), "application/json")
        elif u.path in ("/live_readings.csv", "/api/readings.csv") and os.path.exists(LIVE):
            self.send(200, open(LIVE, "rb").read(), "text/csv")
        elif u.path == "/all_readings.csv" and ALL and os.path.exists(ALL):
            self.send(200, open(ALL, "rb").read(), "text/csv")
        else:
            self.send(404, b"not found", "text/plain")


if __name__ == "__main__":
    threading.Thread(target=demo_loop if args.demo else serial_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", args.http), H)
    url = f"http://localhost:{args.http}"
    print(f"dashboard on {url}  ({'demo' if args.demo else 'live on ' + args.port})  ctrl+c to stop")
    print("saving readings to", LIVE + (" and " + ALL if ALL else ""), "| next Run_ID", RUN0 + 1)
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
