"""Fetch recent headlines for every stock in docs/scan.json and translate them to Punjabi -> docs/news.json

Headlines come from Google News RSS. Translation uses deep-translator (Google Translate, free).
If an ANTHROPIC_API_KEY secret is set, Claude also researches each new signal and high alert and gives a % estimate.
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
T0 = time.time()
BUDGET = 600  # seconds for fetching headlines; after that, keep yesterday's news
for tk, co in stocks.items():  # fresh signals first, then alerts
    got = None
    for wait in ((0, 20, 60) if time.time() - T0 < BUDGET else ()):
        if wait:
            if time.time() - T0 + wait > BUDGET:
                break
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
    if time.time() - T0 < BUDGET:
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

# Google blocks most cloud servers; with a Claude key, translate whatever is still missing.
key = os.environ.get('ANTHROPIC_API_KEY')
left = [t for t in todo if t not in cache]
if key and left:
    try:
        import anthropic
        cl = anthropic.Anthropic(api_key=key)
        for i in range(0, len(left), 60):
            part = left[i:i + 60]
            msg = cl.messages.create(model=os.environ.get('TR_MODEL', 'claude-haiku-5-5'), max_tokens=8000, messages=[{
                'role': 'user', 'content': 'Translate each news headline into simple Punjabi (Gurmukhi script). Keep company '
                'names and tickers in English letters. Reply with ONLY a JSON array of strings, same order and length.\n'
                + json.dumps(part, ensure_ascii=False)}])
            txt = ''.join(b.text for b in msg.content if getattr(b, 'type', '') == 'text')
            arr = json.loads(txt[txt.find('['):txt.rfind(']') + 1])
            if len(arr) == len(part):
                for en, pa in zip(part, arr):
                    cache[en] = str(pa).strip()
        print('claude translated', len([t for t in left if t in cache]))
    except Exception as e:
        print('claude translation failed', str(e)[:120])

for v in news.values():
    for it in v['items']:
        it['pa'] = cache.get(it['en'], '')

# ---- AI analysis: Claude reads the news, the company's situation and the price data, and estimates the chance ----
key = os.environ.get('ANTHROPIC_API_KEY')
if key:
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        model = os.environ.get('AI_MODEL', 'claude-sonnet-5-5')
        searches = int(os.environ.get('AI_WEB_SEARCHES', '3'))
        today = scan['date']
        targets = [(r, 'signal') for r in scan['rows'] if r.get('f')]
        targets += [(a, 'alert') for a in scan['alerts'] if a.get('need', -9) > -1]
        old_ai = {tk: v.get('ai') for tk, v in old_stocks.items() if v.get('ai')}
        for r, kind in targets:
            tk = r['t']
            prev = old_ai.get(tk)
            if prev and prev.get('date') == today:      # already analysed for this scan date
                news.setdefault(tk, {'items': []})['ai'] = prev
                continue
            heads = '\n'.join(f"- {it['en']} ({it['src']}, {it['at'][:10]})" for it in news.get(tk, {}).get('items', [])) or '- (none found)'
            facts = (f"Ticker {tk}, {r['c']}, sector {r.get('s', '')}. Last close ${r['p']} on {today}. "
                     f"5-day change {r['d']}%. ")
            if kind == 'signal':
                facts += (f"TODAY IT IS A NEW 'Strategy C' SIGNAL. Trade if taken: buy at next open, target +5% "
                          f"(about ${r['g']}), no stop loss, exit after 60 trading days. ")
            else:
                facts += (f"It is NOT a signal yet: a close at or below ${r['trig']} within {r['days']} trading day(s) "
                          f"would make it one. It is {r['room']}% above its 200-day average. ")
            facts += (f"History since 2008: this stock had {r['pn']} such signals and {r['ph']} reached +5% within "
                      f"60 trading days; all stocks with a similar drop reached it {r['pb']}% of the time; "
                      f"blended base rate {r['pr']}%.")
            prompt = (
                f"{facts}\n\nRecent headlines:\n{heads}\n\n"
                "Research this company now with web search: why it fell, recent earnings and guidance, analyst moves, "
                "lawsuits, sector or macro news, anything that changes whether the drop is temporary. Then estimate the "
                "probability that, if bought at the next open, the stock closes at least 5% above that price at some "
                "point within the next 60 trading days. Start from the historical base rate and move it up or down "
                "only for concrete reasons you found. Be calibrated: never 0 or 100.\n"
                "Reply with ONLY one JSON object, no other text: "
                '{"pct": <integer 1-99>, "en": "<2-3 short sentences in plain English: main reasons and the biggest risk>", '
                '"pa": "<the same in simple Punjabi, Gurmukhi script>"}')
            kw = dict(model=model, max_tokens=1500, messages=[{'role': 'user', 'content': prompt}])
            if searches > 0:
                kw['tools'] = [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': searches}]
            try:
                msg = client.messages.create(**kw)
                text = ''.join(b.text for b in msg.content if getattr(b, 'type', '') == 'text')
                m = re.findall(r'\{[^{}]*"pct"[^{}]*\}', text, re.S)
                ai = json.loads(m[-1])
                pct = max(1, min(99, int(ai['pct'])))
                news.setdefault(tk, {'items': []})['ai'] = {'pct': pct, 'en': str(ai.get('en', ''))[:600],
                                                            'pa': str(ai.get('pa', ''))[:900], 'date': today}
                print('ai', tk, pct)
            except Exception as e:
                print('ai failed', tk, str(e)[:120])
            time.sleep(1)
    except Exception as e:
        print('ai analysis unavailable', e)

json.dump({'date': scan['date'], 'made': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'stocks': news},
          open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
print('news for', sum(1 for v in news.values() if v['items']), 'of', len(news), 'stocks')
