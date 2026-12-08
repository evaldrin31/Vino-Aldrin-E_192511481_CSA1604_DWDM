# K-Means + Apriori on the warehouse tables (fact + dim_time + dim_simulation)
# run: python mining_extras.py   (needs pandas, numpy, scikit-learn, matplotlib)
import itertools, os
import numpy as np, pandas as pd
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import silhouette_score

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'expected_outputs')
OUT = os.path.join(D, 'mining')
os.makedirs(OUT, exist_ok=True)
fact = pd.read_csv(os.path.join(D, 'fact_sensor_readings.csv'))
sim = pd.read_csv(os.path.join(D, 'dim_simulation.csv'))
tim = pd.read_csv(os.path.join(D, 'dim_time.csv'))
df = fact.merge(sim, on='Simulation_Key').merge(tim, on='Time_Key')
run_col = 'Run' if 'Run' in df.columns else [c for c in sim.columns if 'Run' in c][0]

# 3-minute windows per run -> avg level + depletion rate (slope)
df['Win'] = (df.Elapsed_Min // 3).astype(int)
rows = []
for (run, w), g in df.groupby([run_col, 'Win']):
    if len(g) < 5: continue
    slope = np.polyfit(g.Elapsed_Min, g.Simulated_Level_Percent, 1)[0]
    rows.append({'Run': run, 'Window': w, 'Start_Min': w*3, 'Avg_Level': g.Simulated_Level_Percent.mean(),
                 'Rate': -slope, 'Hour': int(g.Hour.iloc[0]),
                 'Has_Interp': (g.Quality_Flag != 'VALID').any()})
win = pd.DataFrame(rows)

# ---------- K-Means ----------
X = StandardScaler().fit_transform(win[['Avg_Level', 'Rate']])
sil = {}
for k in range(2, 7):
    sil[k] = silhouette_score(X, KMeans(k, n_init=10, random_state=42).fit_predict(X))
best_k = max(sil, key=sil.get)
km = KMeans(best_k, n_init=10, random_state=42).fit(X)
win['Cluster'] = km.labels_
cent = win.groupby('Cluster').agg(Windows=('Rate', 'size'), Avg_Level=('Avg_Level', 'mean'), Rate=('Rate', 'mean')).round(2)
order = cent.sort_values('Rate').index
names = {c: n for c, n in zip(order, ['Slow', 'Medium', 'Fast', 'Very fast', 'C5', 'C6'])}
cent['Label'] = [names[c] for c in cent.index]
win['Usage'] = win.Cluster.map(names)
pd.Series(sil).round(3).rename('silhouette').to_csv(os.path.join(OUT, 'kmeans_silhouette.csv'), index_label='k')
cent.to_csv(os.path.join(OUT, 'kmeans_centers.csv'))
print('silhouette', {k: round(v, 3) for k, v in sil.items()}, 'best k =', best_k)
print(cent)
print(pd.crosstab(win.Run, win.Usage))

fig, ax = plt.subplots(figsize=(5.6, 3.6), dpi=200)
cols = ['#2e86c1', '#e67e22', '#c0392b', '#27ae60', '#8e44ad', '#7f8c8d']
for i, c in enumerate(order):
    g = win[win.Cluster == c]
    ax.scatter(g.Avg_Level, g.Rate, s=18, color=cols[i], label=f'{names[c]} (n={len(g)})')
ax.set_xlabel('Average level in window (%)', fontsize=8); ax.set_ylabel('Depletion rate (% / min)', fontsize=8)
ax.set_title(f'K-Means on 3-min windows (k = {best_k}, silhouette {sil[best_k]:.2f})', fontsize=9)
ax.tick_params(labelsize=7); ax.grid(alpha=.3); ax.legend(fontsize=7)
for s in ['top', 'right']: ax.spines[s].set_visible(False)
fig.tight_layout(); fig.savefig(os.path.join(OUT, 'kmeans_plot.png'))
win.round(3).to_csv(os.path.join(OUT, 'windows_with_clusters.csv'), index=False)

# ---------- Apriori ----------
def band(v):
    return 'Level=High' if v > 66 else ('Level=Mid' if v > 33 else 'Level=Low')
tx = []
for _, r in win.iterrows():
    t = {band(r.Avg_Level), 'Usage=' + r.Usage.replace(' ', ''), r.Run.replace(' ', '')}
    tx.append(frozenset(t))
N = len(tx); MIN_SUP, MIN_CONF = 0.10, 0.80

def support(s): return sum(1 for t in tx if s <= t) / N
items = sorted({i for t in tx for i in t})
freq = {}
level = [frozenset([i]) for i in items]
while level:
    keep = [s for s in level if support(s) >= MIN_SUP]
    for s in keep: freq[s] = support(s)
    nxt = {a | b for a, b in itertools.combinations(keep, 2) if len(a | b) == len(a) + 1}
    level = [c for c in nxt if all(frozenset(x) in freq for x in itertools.combinations(c, len(c) - 1))]
rules = []
for s, sup in freq.items():
    if len(s) < 2: continue
    for n in range(1, len(s)):
        for a in itertools.combinations(s, n):
            a = frozenset(a); c = s - a
            conf = sup / freq[a]
            if conf >= MIN_CONF:
                rules.append({'Antecedent': ', '.join(sorted(a)), 'Consequent': ', '.join(sorted(c)),
                              'Support': round(sup, 3), 'Confidence': round(conf, 3), 'Lift': round(conf / freq[c], 3)})
rules = pd.DataFrame(rules).sort_values(['Lift', 'Confidence', 'Support'], ascending=False)
pd.DataFrame([{'Itemset': ', '.join(sorted(s)), 'Support': round(v, 3)} for s, v in freq.items()]) \
    .sort_values('Support', ascending=False).to_csv(os.path.join(OUT, 'apriori_itemsets.csv'), index=False)
rules.to_csv(os.path.join(OUT, 'apriori_rules.csv'), index=False)
print(f'{N} transactions, {len(freq)} frequent itemsets, {len(rules)} rules (sup>={MIN_SUP}, conf>={MIN_CONF})')
print(rules.head(12).to_string(index=False))
