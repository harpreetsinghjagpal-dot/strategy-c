"""Fetch recent headlines for every stock in docs/scan.json and translate them to Punjabi -> docs/news.json

Headlines come from Google News RSS. Translation uses deep-translator (Google Translate, free).
If an ANTHROPIC_API_KEY secret is set, Claude also writes a short Punjabi gist per stock.
"""
import json, os, re, sys, time, html, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

SCAN = sys.argv[1] if len(sys.argv) > 1 else 'docs/scan.json'
OUT = sys.argv[2] if len(sys.argv) > 2 else 'docs/news.json'
PER_STOCK = 5
MAX_AGE = timedelta(days=10)

scan = json.load(open(SCAN, encoding='utf-8'))
stocks = {r['t']: r['c'] for r in scan['rows']}
stocks.update({a['t']: a['c'] for a in scan['alerts']})

try:
    old = json.load(open(OUT, encoding='utf-8'))
except Exception:
    old = {}
cache = {}  # english title -> punjabi, reused across runs
for items in old.get('stocks', {}).values():
    for it in items.get('items', []):
        if it.get('en') and it.get('pa'):
            cache[it['en']] = it['pa']


def clean_company(c):
    c = re.sub(r'\s*\((The)\)', '', c)
    c = re.sub(r',?\s+(Inc\.?|Corporation|Corp\.?|Company|Co\.|plc|Limited|Ltd\.?|Holdings?)$', '', c, flags=re.I)
    return c.strip()


def headlines(ticker, company):
    q = f'"{clean_company(company)}" OR "{ticker} stock" when:7d'
    url = 'https://news.google.com/rss/search?' + urllib.parse.urlencode(
        {'q': q, 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 strategy-c'})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    now = datetime.now(timezone.utc)
    out, seen = [], set()
    for item in root.iter('item'):
        title = html.unescape(item.findtext('title') or '').strip()
        link = (item.findtext('link') or '').strip()
        src = (item.findtext('source') or '').strip()
        try:
            when = parsedate_to_datetime(item.findtext('pubDate'))
        except Exception:
            continue
        if now - when > MAX_AGE:
            continue
        if src and title.endswith(' - ' + src):
            title = title[: -len(src) - 3].strip()
        key = title.lower()[:60]
        if not title or key in seen or not link.startswith('https://'):
            continue
        seen.add(key)
        out.append({'en': title, 'src': src, 'url': link, 'at': when.strftime('%Y-%m-%dT%H:%MZ')})
    out.sort(key=lambda x: x['at'], reverse=True)
    return out[:PER_STOCK]


news = {}
old_stocks = old.get('stocks', {})
limited = 0
for tk, co in stocks.items():  # fresh signals first, then alerts
    got = None
    for wait in (0, 20, 60):
        if wait:
            time.sleep(wait)
        try:
            got = headlines(tk, co)
            break
        except Exception as e:
            if '429' not in str(e):
                print('news failed', tk, e)
                break
    if got is None:
        limited += 1
        got = old_stocks.get(tk, {}).get('items', [])  # keep yesterday's news rather than nothing
    news[tk] = {'items': got}
    time.sleep(2.0)
print('news rate-limited for', limited, 'stocks')

# ---- translate titles to Punjabi (batched, cached, slow and polite) ----
todo = [t for t in dict.fromkeys(it['en'] for v in news.values() for it in v['items']) if t not in cache]
print('to translate', len(todo))
try:
    from deep_translator import GoogleTranslator
    tr = GoogleTranslator(source='en', target='pa')
    failures = 0

    def flush(chunk):
        global failures
        for wait in (0, 30, 90):
            if wait:
                time.sleep(wait)
            try:
                res = tr.translate('\n'.join(chunk))
                parts = [p.strip() for p in (res or '').split('\n')]
                if len(parts) == len(chunk):
                    for en, pa in zip(chunk, parts):
                        cache[en] = pa
                    return
                print('split mismatch; trying smaller pieces')
                break
            except Exception as e:
                print('translate retry:', str(e)[:80])
        failures += 1

    chunk, size = [], 0
    for t in todo:
        if failures >= 3:
            print('translation stopped for today; remaining titles stay English and are retried tomorrow')
            break
        if chunk and size + len(t) > 1500:
            flush(chunk)
            chunk, size = [], 0
            time.sleep(4)
        chunk.append(t)
        size += len(t) + 1
    if chunk and failures < 3:
        flush(chunk)
except ImportError:
    print('deep-translator missing; titles stay English')

for v in news.values():
    for it in v['items']:
        it['pa'] = cache.get(it['en'], '')

# ---- optional: Claude writes a short Punjabi gist per stock ----
key = os.environ.get('ANTHROPIC_API_KEY')
if key:
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        for tk, v in news.items():
            if not v['items']:
                continue
            heads = '\n'.join(f"- {it['en']} ({it['src']}, {it['at'][:10]})" for it in v['items'])
            msg = client.messages.create(
                model=os.environ.get('NEWS_MODEL', 'claude-haiku-5-5'), max_tokens=300,
                messages=[{'role': 'user', 'content':
                           f'Stock {tk} ({stocks[tk]}). Recent headlines:\n{heads}\n\n'
                           'In Punjabi (Gurmukhi script), write 2 short plain sentences on what the news says about '
                           'this company and why the stock may have moved. Use only these headlines; if they say '
                           'nothing about a price move, say so. No advice. Output only the sentences.'}])
            v['gist'] = msg.content[0].text.strip()
    except Exception as e:
        print('claude gist failed', e)

json.dump({'date': scan['date'], 'made': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'stocks': news},
          open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
print('news for', sum(1 for v in news.values() if v['items']), 'of', len(news), 'stocks')
