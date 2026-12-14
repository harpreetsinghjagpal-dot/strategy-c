"""Strategy C daily scan: signals + near-signal (high alert) list -> docs/scan.json"""
import json, os, sys, tempfile, urllib.request
import duckdb, pandas as pd

PRICES = 'https://github.com/Johnbrick123/sp500-data/releases/download/data/prices.parquet'
CONS = 'https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv'
OUT = sys.argv[1] if len(sys.argv) > 1 else 'docs/scan.json'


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
                "where date>=current_date-interval 500 day order by ticker,date").df()
cons = pd.read_csv(f'{tmp}/constituents.csv')
names = dict(zip(cons.Symbol.str.replace('.', '-', regex=False), cons.Security))
sectors = dict(zip(cons.Symbol.str.replace('.', '-', regex=False), cons.get('GICS Sector', pd.Series(dtype=str))))
last = df.date.max()
live = set(df[df.date == last].ticker) & set(names)
df = df[df.ticker.isin(live)].copy()
g = df.groupby('ticker', sort=False)
df['sma200'] = g.adj_close.transform(lambda s: s.rolling(200).mean())
df['sma200_20'] = g.sma200.shift(20)
df['ret5'] = df.adj_close / g.adj_close.shift(5) - 1
df['sig'] = (df.adj_close > df.sma200) & (df.sma200 > df.sma200_20) & (df.ret5 < -0.05)
df['prev'] = g.sig.shift().fillna(False)
df['a4'] = g.adj_close.shift(4)
df['a3'] = g.adj_close.shift(3)
df['sma_up1'] = g.sma200.shift(19)
df['sma_up2'] = g.sma200.shift(18)
t = df[df.date == last].copy()

sig = t[t.sig].copy()
sig['fresh'] = ~sig.prev.astype(bool)
rows = [{'t': r.ticker, 'c': names[r.ticker], 's': str(sectors.get(r.ticker, '')), 'f': bool(r.fresh),
         'p': round(float(r.close), 2), 'd': round(float(r.ret5 * 100), 1), 'g': round(float(r.close * 1.05), 2)}
        for r in sig.sort_values(['fresh', 'ret5'], ascending=[False, True]).itertuples()]

# High alert: trend conditions hold, not a signal yet, and a small further drop
# (<=1.5% by next trading day, <=2% within two) would complete the 5-day -5% condition.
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
        alerts.append({'t': r.ticker, 'c': names[r.ticker], 's': str(sectors.get(r.ticker, '')),
                       'p': round(float(r.close), 2), 'd': round(float(r.ret5 * 100), 1),
                       'days': best[0], 'need': round(float(best[1] * 100), 1), 'trig': round(float(best[2]), 2),
                       'room': round(float((r.adj_close / r.sma200 - 1) * 100), 1)})
alerts.sort(key=lambda a: (-a['need'], a['days']))

out = {'date': str(last.date()), 'checked': len(live), 'rows': rows, 'alerts': alerts[:60],
       'alertsTotal': len(alerts), 'made': pd.Timestamp.now(tz='America/Edmonton').strftime('%Y-%m-%d %H:%M')}
os.makedirs(os.path.dirname(OUT) or '.', exist_ok=True)
with open(OUT, 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
print('DATE', out['date'], 'checked', out['checked'], 'signals', len(rows),
      'fresh', sum(r['f'] for r in rows), 'alerts', len(alerts))
