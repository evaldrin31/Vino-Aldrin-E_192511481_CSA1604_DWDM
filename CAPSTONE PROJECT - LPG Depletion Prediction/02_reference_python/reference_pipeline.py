# reference version of the KNIME workflow - same steps, same rules.
# used only to cross-check the KNIME / Orange numbers, not as the main tool.
# usage: python reference_pipeline.py ../01_acquisition/raw_readings.csv ../01_acquisition/calibration_runs.csv
import sys, os, json
import numpy as np, pandas as pd

raw_path = sys.argv[1] if len(sys.argv) > 1 else "../01_acquisition/raw_readings.csv"
cal_path = sys.argv[2] if len(sys.argv) > 2 else "../01_acquisition/calibration_runs.csv"
OUT = "expected_outputs"
os.makedirs(OUT, exist_ok=True)
W_MIN, W_MAX, SPIKE_G, TRAIN_FRAC = -50.0, 2500.0, 50.0, 0.70

raw = pd.read_csv(raw_path, parse_dates=["Timestamp"])
cal = pd.read_csv(cal_path)
q = {"total_rows": len(raw)}

# 1 duplicates (same run + same second)
df = raw.drop_duplicates(subset=["Run_ID", "Timestamp"], keep="first").copy()
q["duplicates_removed"] = len(raw) - len(df)

# 2 range check - out of range rows dropped, blanks kept for now
bad = df["Weight_g"].notna() & ~df["Weight_g"].between(W_MIN, W_MAX)
q["out_of_range_removed"] = int(bad.sum())
df = df[~bad].copy()

# 3 spikes: compare with centred moving median (window 5) inside each run
df["Moving_Median"] = df.groupby("Run_ID")["Weight_g"].transform(
    lambda s: s.rolling(5, center=True, min_periods=1).median())
df["Deviation_g"] = (df["Weight_g"] - df["Moving_Median"]).abs()
spike = df["Deviation_g"] > SPIKE_G
q["spikes_removed"] = int(spike.sum())
df = df[~spike].copy()

# 4 missing readings -> linear interpolation, flagged
q["missing_filled"] = int(df["Weight_g"].isna().sum())
df["Quality_Flag"] = np.where(df["Weight_g"].isna(), "INTERPOLATED", "VALID")
df["Weight_g"] = df["Weight_g"].interpolate(method="linear").round(1)
q["clean_rows"] = len(df)
q["valid_reading_rate_pct"] = round((df["Quality_Flag"] == "VALID").sum() / q["total_rows"] * 100, 2)

# 5 level % using that run's calibration
df = df.merge(cal[["Run_ID", "W_Empty_g", "W_Full_g"]], on="Run_ID")
lvl = (df["Weight_g"] - df["W_Empty_g"]) / (df["W_Full_g"] - df["W_Empty_g"]) * 100
df["Simulated_Level_Percent"] = lvl.clip(0, 100).round(2)

# 6 elapsed minutes from start of each run
start = df.groupby("Run_ID")["Timestamp"].transform("min")
df["Elapsed_Min"] = ((df["Timestamp"] - start).dt.total_seconds() / 60).round(3)

# 7 star schema
df["Time_Key"] = df["Timestamp"].dt.strftime("%Y%m%d%H%M").astype(int)
dim_time = (df[["Time_Key", "Timestamp"]].assign(
    Date=df["Timestamp"].dt.strftime("%Y-%m-%d"),
    Hour=df["Timestamp"].dt.hour,
    Minute=df["Timestamp"].dt.minute,
    Ten_Min_Block=df["Timestamp"].dt.minute // 10 * 10)
    .drop(columns="Timestamp").drop_duplicates("Time_Key").sort_values("Time_Key"))
dim_sensor = pd.DataFrame([{"Sensor_Key": 1, "Sensor_Type": "10 kg bar load cell + HX711",
                            "Mount": "Cantilever screwed to a board edge (lid as platform)", "Interface": "ESP32 USB serial 115200"}])
dim_sim = cal.rename(columns={"Run_ID": "Simulation_Key"})
dim_sim.insert(1, "Run", "Run " + dim_sim["Simulation_Key"].astype(str))
fact = df.assign(Sensor_Key=1, Simulation_Key=df["Run_ID"])[
    ["Record_ID", "Time_Key", "Sensor_Key", "Simulation_Key", "Timestamp", "Weight_g",
     "Simulated_Level_Percent", "Elapsed_Min", "Quality_Flag"]]
fact.to_csv(f"{OUT}/fact_sensor_readings.csv", index=False)
dim_time.to_csv(f"{OUT}/dim_time.csv", index=False)
dim_sensor.to_csv(f"{OUT}/dim_sensor.csv", index=False)
dim_sim.to_csv(f"{OUT}/dim_simulation.csv", index=False)

# 8 OLAP
cube = fact.merge(dim_time, on="Time_Key").merge(dim_sim[["Simulation_Key", "Run"]], on="Simulation_Key")
agg = dict(Readings=("Record_ID", "count"), Avg_Level=("Simulated_Level_Percent", "mean"),
           Min_Level=("Simulated_Level_Percent", "min"), Max_Level=("Simulated_Level_Percent", "max"))
olap = {
    "rollup_date": cube.groupby("Date").agg(**agg),
    "rollup_run": cube.groupby(["Date", "Run"]).agg(**agg),
    "rollup_run_hour": cube.groupby(["Run", "Hour"]).agg(**agg),
    "drilldown_run2_10min": cube[cube.Run == "Run 2"].groupby(["Hour", "Ten_Min_Block"]).agg(**agg),
    "slice_run2": cube[cube.Run == "Run 2"].groupby("Hour").agg(**agg),
    "dice_run2_3_level20to50": cube[cube.Run.isin(["Run 2", "Run 3"]) &
                                   cube.Simulated_Level_Percent.between(20, 50)].groupby(["Run", "Hour"]).agg(**agg),
}
for k, v in olap.items():
    v.round(2).reset_index().to_csv(f"{OUT}/olap_{k}.csv", index=False)
# reconciliation check (slide 11): roll-up counts must equal fact rows
q["olap_rollup_reconciles"] = bool(olap["rollup_date"]["Readings"].sum() == len(fact))

# 9 regression per run, time-ordered split
summary, preds = [], []
for run, g in cube.sort_values("Elapsed_Min").groupby("Simulation_Key"):
    g = g.reset_index(drop=True)
    n_tr = int(round(len(g) * TRAIN_FRAC))
    tr, te = g.iloc[:n_tr], g.iloc[n_tr:]
    t, y = tr["Elapsed_Min"].values, tr["Simulated_Level_Percent"].values
    b1 = ((t - t.mean()) * (y - y.mean())).sum() / ((t - t.mean()) ** 2).sum()
    b0 = y.mean() - b1 * t.mean()
    yhat_te = b0 + b1 * te["Elapsed_Min"].values
    err = te["Simulated_Level_Percent"].values - yhat_te
    yt = te["Simulated_Level_Percent"].values
    mae, rmse = np.abs(err).mean(), np.sqrt((err ** 2).mean())
    r2 = 1 - (err ** 2).sum() / ((yt - yt.mean()) ** 2).sum()
    lth = 20.0
    t_pred = (lth - b0) / b1 if b1 < 0 else None
    below = g[g["Simulated_Level_Percent"] <= lth]
    t_obs = below["Elapsed_Min"].iloc[0] if len(below) else None
    summary.append({"Run_ID": run, "Train_Rows": n_tr, "Test_Rows": len(te),
                    "Train_Cutoff_Min": round(tr["Elapsed_Min"].iloc[-1], 2),
                    "Beta0_Intercept": round(b0, 4), "Beta1_Slope_pct_per_min": round(b1, 4),
                    "MAE": round(mae, 3), "RMSE": round(rmse, 3), "R2": round(r2, 4),
                    "Threshold_Pct": lth, "t_star_Predicted_Min": round(t_pred, 2) if t_pred else None,
                    "t_star_Observed_Min": round(t_obs, 2) if t_obs is not None else None,
                    "Delta_t_star_Min": round(abs(t_pred - t_obs), 2) if t_pred and t_obs is not None else None})
    g["Set"] = ["Train"] * n_tr + ["Test"] * len(te)
    g["Predicted_Level"] = (b0 + b1 * g["Elapsed_Min"]).round(2)
    g["Residual"] = (g["Simulated_Level_Percent"] - g["Predicted_Level"]).round(2)
    preds.append(g[["Record_ID", "Simulation_Key", "Run", "Timestamp", "Elapsed_Min",
                    "Simulated_Level_Percent", "Predicted_Level", "Residual", "Set"]])
pd.DataFrame(summary).to_csv(f"{OUT}/model_summary.csv", index=False)
pd.concat(preds).to_csv(f"{OUT}/predictions.csv", index=False)
json.dump(q, open(f"{OUT}/data_quality.json", "w"), indent=2)
print(json.dumps(q, indent=2))
print(pd.DataFrame(summary).to_string(index=False))
