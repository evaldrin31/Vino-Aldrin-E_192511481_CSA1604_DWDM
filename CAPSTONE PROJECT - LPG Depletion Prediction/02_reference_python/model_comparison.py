# why linear regression: same time-ordered 70/30 split, five regressors, runs 2 and 3
# run: python model_comparison.py   (reads expected_outputs/fact_sensor_readings.csv + dim_simulation.csv)
import os, sys
import numpy as np, pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import PolynomialFeatures
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import RandomForestRegressor
from sklearn.svm import SVR
from sklearn.neighbors import KNeighborsRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

D = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'expected_outputs')
fact = pd.read_csv(os.path.join(D, 'fact_sensor_readings.csv'))
sim = pd.read_csv(os.path.join(D, 'dim_simulation.csv'))
df = fact.merge(sim, on='Simulation_Key')
run_col = [c for c in sim.columns if 'Run' in c][0]

models = {
    'Linear Regression': lambda: LinearRegression(),
    'Polynomial Regression (deg 2)': lambda: make_pipeline(PolynomialFeatures(2), LinearRegression()),
    'Random Forest': lambda: RandomForestRegressor(200, random_state=42),
    'SVR (RBF kernel)': lambda: SVR(C=100, gamma='scale'),
    'kNN (k = 5)': lambda: KNeighborsRegressor(5),
}
grid = pd.DataFrame({'Elapsed_Min': np.arange(0, 400, 0.01)})
rows = []
for run, g in df.groupby(run_col):
    g = g.sort_values('Elapsed_Min')
    obs = g[g.Simulated_Level_Percent <= 20].Elapsed_Min
    if obs.empty: continue                      # run 1 never reached 20 %
    cut = int(len(g) * 0.7)
    tr, te = g.iloc[:cut], g.iloc[cut:]
    for name, mk in models.items():
        m = mk().fit(tr[['Elapsed_Min']], tr.Simulated_Level_Percent)
        p = m.predict(te[['Elapsed_Min']])
        cross = grid.Elapsed_Min[m.predict(grid) <= 20]
        rows.append({'Run': run, 'Model': name,
                     'MAE': mean_absolute_error(te.Simulated_Level_Percent, p),
                     'RMSE': mean_squared_error(te.Simulated_Level_Percent, p) ** 0.5,
                     'R2': r2_score(te.Simulated_Level_Percent, p),
                     't_star_pred': round(float(cross.iloc[0]), 2) if len(cross) else None,
                     't_star_obs': round(float(obs.iloc[0]), 2)})
res = pd.DataFrame(rows)
res.round(3).to_csv(os.path.join(D, 'model_comparison.csv'), index=False)
print(res.round(3).to_string(index=False))
print(res.groupby('Model', sort=False)[['MAE', 'RMSE', 'R2']].mean().round(3))
