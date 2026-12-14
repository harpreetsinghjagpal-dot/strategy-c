"""Strategy C daily scan -> docs/scan.json

Today's signals, high alerts (1-2 days from a signal), a 6-month signal history with outcomes,
and history-based hit rates (2008 onward) for every stock shown.
Outcomes use daily closes: entry = close on the signal day, target = entry +5%,
hit = any close at or above target within 60 trading days.
"""
import json, os, sys, tempfile, urllib.request
import duckdb, numpy as np, pandas as pd

PRICES = 'https://github.com/Johnbrick123/sp500-data/releases/download/data/prices.parquet'
CONS = 'https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv'
OUT = sys.argv[1] if len(sys.argv) > 1 else 'docs/scan.json'
H, TGT, K = 60, 0.05, 8          # holding days, target, shrinkage weight for per-stock rates
HIST_DAYS = 183                  # history window shown in the app (calendar days)


def fetch(url, path):
    req = urllib.request.Request(url, headers={'User-Agent': 'strategy-c-scanner'})
    with urllib.request.urlopen(req, timeout=600) as r, open(path, 'wb') as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)


tmp = tempfile.mkdtemp()
fetch(PRICES, f'{tmp}/prices.parquet')
fetch(CONS, f'{tmp}/constituents.csv')

df = duckdb.sql(f"select date,ticker,close,adj_close from '{tmp}/prices.parquet' "
                "where date>='2007-01-01' and adj_close>0 order by ticker,date").df()
cons = pd.read_csv(f'{tmp}/constituents.csv')
sym = cons.Symbol.str.replace('.', '-', regex=False)
names = dict(zip(sym, cons.Security))
sectors = dict(zip(sym, cons.get('GICS Sector', pd.Series([''] * len(cons)))))
last = df.date.max()
live = set(df[df.date == last].ticker) & set(names)
df = df[df.ticker.isin(live)].copy()
g = df.groupby('ticker', sort=False)
df['sma200'] = g.adj_close.transform(lambda s: s.rolling(200).mean())
df['sma200_20'] = g.sma200.shift(20)
df['ret5'] = df.adj_close / g.adj_close.shift(5) - 1
df['sig'] = (df.adj_close > df.sma200) & (df.sma200 > df.sma200_20) & (df.ret5 < -0.05)
df['prev'] = g.sig.shift().fillna(False).astype(bool)
df['fresh'] = df.sig & ~df.prev
df['a4'] = g.adj_close.shift(4)
df['a3'] = g.adj_close.shift(3)
df['sma_up1'] = g.sma200.shift(19)
df['sma_up2'] = g.sma200.shift(18)

# ---------- every fresh signal since 2008 with its 60-day path ----------
recs, paths = [], []
for tk, s in df.groupby('ticker', sort=False):
    a, c, d, r5 = s.adj_close.to_numpy(), s.close.to_numpy(), s.date.to_numpy(), s.ret5.to_numpy()
    for i in np.flatnonzero(s.fresh.to_numpy()):
        fut = a[i + 1:i + 1 + H] / a[i] - 1
        hits = np.flatnonzero(fut >= TGT)
        hitday = int(hits[0]) + 1 if len(hits) else 0
        n = len(fut)
        status = 'h' if hitday else ('m' if n >= H else 'o')
        p = np.full(H, np.nan)
        p[:n] = fut
        paths.append(p)
        recs.append((tk, pd.Timestamp(d[i]), float(c[i]), float(r5[i]), status, hitday, n,
                     float(fut[-1]) if n else 0.0,
                     pd.Timestamp(d[i + hitday]) if hitday else None))
hist = pd.DataFrame(recs, columns=['t', 'date', 'entry', 'drop', 'status', 'hitday', 'n', 'last', 'hitdate'])
P = np.vstack(paths) if paths else np.empty((0, H))
closed = hist.status != 'o'
hc = hist[closed]


def bucket(dr):
    return 0 if dr > -0.07 else (1 if dr > -0.10 else 2)


hist['b'] = hist['drop'].map(bucket)
overall = float((hc.status == 'h').mean()) if len(hc) else 0.8
brate = {b: float((x.status == 'h').mean()) for b, x in hc.assign(b=hist.b[closed]).groupby('b')}
per = hc.groupby('t').status.agg(n='size', h=lambda x: int((x == 'h').sum()))
miss_avg = float(hist.loc[closed & (hist.status == 'm'), 'last'].mean() * 100) if (hc.status == 'm').any() else 0.0
days_avg = float(hist.loc[closed & (hist.status == 'h'), 'hitday'].mean()) if (hc.status == 'h').any() else 0.0


def chance(tk, dr):
    """History-based chance of reaching +5% within 60 days for a new signal (not a promise)."""
    pb = brate.get(bucket(dr), overall)
    n, h = (int(per.loc[tk, 'n']), int(per.loc[tk, 'h'])) if tk in per.index else (0, 0)
    return round(100 * (h + K * pb) / (n + K)), n, h, round(100 * pb)


Pc, Sc, Hd = P[closed.to_numpy()], hc.status.to_numpy(), hc.hitday.to_numpy()


def chance_open(n, r):
    """Of past signals that had not hit by day n and sat near return r, how many hit later."""
    if n <= 0:
        return None, 0
    col = Pc[:, n - 1]
    alive = (Hd == 0) | (Hd > n)
    for w in (0.015, 0.03, 0.06):
        m = alive & ~np.isnan(col) & (np.abs(col - r) <= w)
        if m.sum() >= 40 or w == 0.06:
            return (round(100 * float((Sc[m] == 'h').mean())) if m.sum() else None), int(m.sum())


t = df[df.date == last].copy()

# ---------- today's signals ----------
sig = t[t.sig].copy()
sig['fresh'] = ~sig.prev.astype(bool)
rows = []
for r in sig.sort_values(['fresh', 'ret5'], ascending=[False, True]).itertuples():
    pr, pn, ph, pb = chance(r.ticker, r.ret5)
    rows.append({'t': r.ticker, 'c': names[r.ticker], 's': str(sectors.get(r.ticker, '')), 'f': bool(r.fresh),
                 'p': round(float(r.close), 2), 'd': round(float(r.ret5 * 100), 1),
                 'g': round(float(r.close * 1.05), 2), 'pr': pr, 'pn': pn, 'ph': ph, 'pb': pb})

# ---------- high alerts ----------
up = t[(~t.sig) & (t.adj_close > t.sma200) & (t.sma200 > t.sma200_20)]
alerts = []
for r in up.itertuples():
    k = r.close / r.adj_close
    best = None
    for days, ref, smaold, lim in ((1, r.a4, r.sma_up1, 0.015), (2, r.a3, r.sma_up2, 0.02)):
        if pd.isna(ref):
            continue
        trig_adj = ref * 0.95
        need = min(trig_adj / r.adj_close - 1, 0.0)
        if -need <= lim and trig_adj > r.sma200 and (pd.isna(smaold) or r.sma200 > smaold):
            if best is None or need > best[1]:
                best = (days, need, trig_adj * k)
    if best:
        pr, pn, ph, pb = chance(r.ticker, -0.055)
        alerts.append({'t': r.ticker, 'c': names[r.ticker], 's': str(sectors.get(r.ticker, '')),
                       'p': round(float(r.close), 2), 'd': round(float(r.ret5 * 100), 1),
                       'days': best[0], 'need': round(float(best[1] * 100), 1), 'trig': round(float(best[2]), 2),
                       'room': round(float((r.adj_close / r.sma200 - 1) * 100), 1),
                       'pr': pr, 'pn': pn, 'ph': ph, 'pb': pb})
alerts.sort(key=lambda a: (-a['need'], a['days']))

# ---------- history: fresh signals in the last ~6 months ----------
recent = hist[hist.date >= last - pd.Timedelta(days=HIST_DAYS)].sort_values('date', ascending=False)
history = []
for r in recent.itertuples():
    item = {'t': r.t, 'c': names[r.t], 'd': r.date.strftime('%Y-%m-%d'), 'e': round(r.entry, 2),
            'g': round(r.entry * 1.05, 2), 's': r.status, 'n': int(r.n), 'dr': round(r.drop * 100, 1)}
    if r.status == 'h':
        item.update(hd=int(r.hitday), hdate=r.hitdate.strftime('%Y-%m-%d'), r=5.0)
    else:
        item['r'] = round(r.last * 100, 1)
    if r.status == 'o':
        p, pn = chance_open(int(r.n), float(r.last))
        if r.n == 0:
            p, pn = chance(r.t, r.drop)[0], 0
        item.update(p=p, pn=pn)
    history.append(item)

hsum = {k: int((recent.status == k).sum()) for k in ('h', 'm', 'o')}
out = {'date': str(last.date()), 'checked': len(live), 'rows': rows, 'alerts': alerts[:60],
       'alertsTotal': len(alerts), 'history': history, 'hsum': hsum,
       'stats': {'since': str(hist.date.min().date()) if len(hist) else '', 'n': int(len(hc)),
                 'hit': round(overall * 100, 1), 'missAvg': round(miss_avg, 1), 'daysAvg': round(days_avg, 1),
                 'buckets': {str(b): round(v * 100) for b, v in brate.items()}},
       'made': pd.Timestamp.now(tz='America/Edmonton').strftime('%Y-%m-%d %H:%M')}
os.makedirs(os.path.dirname(OUT) or '.', exist_ok=True)
with open(OUT, 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
print('DATE', out['date'], 'checked', out['checked'], 'signals', len(rows), 'fresh', sum(r['f'] for r in rows),
      'alerts', len(alerts), 'history', len(history), hsum, 'stats', out['stats'])
