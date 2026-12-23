"""Fußballsender: sammelt kommende Live-Spiele und schreibt web/spiele.json.
Quellen: MagentaTV-Programm (guide.xml, geholt mit iptv-org/epg), DAZN-Spielplan, OpenLigaDB, fest.json (Handpflege).
Fällt eine Quelle aus, bleiben ihre zuletzt bekannten Spiele stehen."""
import datetime as D, json, pathlib, re, sys, unicodedata, urllib.request, xml.etree.ElementTree as T
from zoneinfo import ZoneInfo

W = pathlib.Path(__file__).parent
ZIEL, GUIDE = W / 'web/spiele.json', W / 'guide.xml'
UTC, BER = D.timezone.utc, ZoneInfo('Europe/Berlin')
now = D.datetime.now(UTC)
TAGE = 30
DAZN = {'Bundesliga': 'Bundesliga', 'Serie A': 'Serie A', 'LALIGA': 'La Liga', 'LaLiga': 'La Liga', 'Saudi Pro League': 'Saudi Pro League',
        'Copa Del Rey': 'Copa del Rey', 'Coppa Italia Frecciarossa': 'Coppa Italia', 'FA Cup': 'FA Cup', 'Emirates FA Cup': 'FA Cup',
        'Türkiye Kupası': 'Türkischer Pokal', 'TFF Süper Kupa': 'Türkischer Supercup'}
SKY = {'PL': 'Premier League', 'BL': 'Bundesliga', 'Bundesliga': 'Bundesliga', '2. BL': '2. Bundesliga', '2. Bundesliga': '2. Bundesliga',
       '3. Liga': '3. Liga', 'DFB-Pokal': 'DFB-Pokal', 'EFL Cup': 'Englischer Ligapokal', 'Carabao Cup': 'Englischer Ligapokal'}
SPORTDIGITAL = {'Türkiye Kupasi': 'Türkischer Pokal', 'Saudi Pro League': 'Saudi Pro League'}
OLDB = {'bl1': 'Bundesliga', 'bl2': '2. Bundesliga', 'bl3': '3. Liga', 'dfb': 'DFB-Pokal', 'pl': 'Premier League'}
EGAL = set('fc afc sc sv cf ac as ssc tsg vfb vfl fsv spvgg 1 04 05 07 1846 1899 sk cfc us ue rc rcd ca club de and & calcio'.split())


def hol(url):
    r = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (fussballsender)'})
    return json.load(urllib.request.urlopen(r, timeout=30))


def zeit(s):
    return D.datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(UTC)


def woerter(name):
    s = unicodedata.normalize('NFKD', name.lower().replace('ı', 'i').replace('ß', 'ss'))
    s = re.sub(r'[^a-z0-9 ]', ' ', ''.join(c for c in s if not unicodedata.combining(c)))
    w = set(s.split())
    return (w - EGAL) or w


def gleich(a, b):
    """Gleiche Partie, wenn mindestens eine Mannschaft auf derselben Seite übereinstimmt."""
    A, B = a.split(' - ', 1), b.split(' - ', 1)
    if len(A) < 2 or len(B) < 2:
        return a == b
    return any(x <= y or y <= x for x, y in ((woerter(A[i]), woerter(B[i])) for i in (0, 1)))


spiele = []


def add(start, liga, spiel, sender, quelle, art='', beginn=False):
    """art: '' = aus Programm, 'p' = laut Rechteverteilung, 'q' = Spielauswahl offen. beginn: Zeit ist Sendebeginn."""
    if start < now - D.timedelta(hours=3) or start > now + D.timedelta(days=60):
        return
    for x in spiele:
        if x['l'] == liga and abs((x['_s'] - start).total_seconds()) < 5400 and gleich(x['g'], spiel):
            break
    else:
        x = {'_s': start, 'l': liga, 'g': spiel, 'c': [], 'art': art, 'ab': beginn, 'q': quelle}
        spiele.append(x)
    if x['ab'] and not beginn:
        x['_s'], x['ab'] = start, False
    if not art:
        x['art'] = ''
    for s in sender:
        if s in x['c']:
            continue
        ober = s.split(' ')[0]
        if ober != s and ober in x['c']:
            x['c'][x['c'].index(ober)] = s
        elif not any(c.startswith(s + ' ') for c in x['c']):
            x['c'].append(s)


def openliga():
    j = now.astimezone(BER)
    saison = j.year if j.month >= 7 else j.year - 1
    n = 0
    for kurz, liga in OLDB.items():
        for m in hol(f'https://api.openligadb.de/getmatchdata/{kurz}/{saison}'):
            s = zeit(m['matchDateTimeUTC'])
            if not now - D.timedelta(hours=3) < s < now + D.timedelta(days=60 if kurz == 'dfb' else TAGE):
                continue
            tag = s.astimezone(BER).weekday()
            sender = {'bl1': ['DAZN' if tag == 6 else 'Sky'], 'bl2': ['Sky'], 'bl3': ['MagentaSport'], 'dfb': ['Sky', 'RTL+'], 'pl': ['Sky']}[kurz]
            add(s, liga, f"{m['team1']['teamName']} - {m['team2']['teamName']}", sender, 'openliga', 'p')
            n += 1
    return n


def dazn():
    n = 0
    for i in range(TAGE):
        d = (now.astimezone(BER).date() + D.timedelta(i)).isoformat()
        u = f'https://epg.discovery.indazn.com/eu/v5/Epg?date={d}&country=de&languageCode=de&openBrowse=true&timeZoneOffset=60'
        for t in hol(u).get('Tiles', []):
            liga = DAZN.get((t.get('Competition') or {}).get('Title'))
            titel = t.get('Title') or ''
            if liga and t.get('Type') in ('Live', 'UpComing') and ' - ' in titel and 'Kommentar' not in titel:
                add(zeit(t['Start']), liga, titel.split(' | ')[0], ['DAZN'], 'dazn')
                n += 1
    return n


def programm():
    r = T.parse(GUIDE).getroot()
    namen = {c.get('id'): c.findtext('display-name') for c in r.findall('channel')}
    n = 0
    for p in r.findall('programme'):
        t, k = (p.findtext('title') or '').strip(), namen[p.get('channel')]
        s = D.datetime.strptime(p.get('start'), '%Y%m%d%H%M%S %z').astimezone(UTC)
        m = re.match(r'Live (' + '|'.join(re.escape(x) for x in sorted(SKY, key=len, reverse=True)) + r'): (.+)', t)
        if m and 'Analyse' not in m[2] and 'Spezial' not in m[2] and (' - ' in m[2] or 'onferenz' in m[2]):
            add(s, SKY[m[1]], re.split(r', (?:\d+\. Spieltag|Match of the Week|Viertelfinale|Halbfinale|Finale|Hinspiel|Rückspiel)', m[2])[0], [k], 'programm', beginn=True)
            n += 1
        m = re.match(r'LIVE (.+ - .+?), (.+?)(?: \(.*\))?$', t)
        if m and 'sportdigital' in k.lower() and m[2] in SPORTDIGITAL:
            add(s, SPORTDIGITAL[m[2]], m[1], ['Sportdigital'], 'programm', beginn=True)
            n += 1
    if not n and len(r.findall('programme')) < 500:
        raise RuntimeError('Programm ist leer')
    return n


def fest():
    L = json.loads((W / 'fest.json').read_text())
    for z in L:
        add(zeit(z['s']), z['l'], z['g'], z['c'], 'fest', z.get('art', ''))
    return len(L)


alt = json.loads(ZIEL.read_text()) if ZIEL.exists() else {'spiele': []}
status, kaputt = {}, set()
for f in (openliga, fest, dazn, programm):
    try:
        status[f.__name__] = f()
    except Exception as e:
        status[f.__name__] = 'Fehler'
        kaputt.add(f.__name__)
        print(f'::warning::{f.__name__}: {type(e).__name__}: {e}')
for x in alt['spiele']:
    if x['q'] in kaputt:
        add(zeit(x['s']), x['l'], x['g'], x['c'], x['q'], x['art'], x['ab'])
print(status)
if len(kaputt) >= 3:
    sys.exit('Zu viele Quellen ausgefallen, alte Liste bleibt stehen')
L = [{'s': x['_s'].strftime('%Y-%m-%dT%H:%MZ'), **{k: x[k] for k in ('l', 'g', 'c', 'art', 'ab', 'q')}} for x in sorted(spiele, key=lambda x: (x['_s'], x['l'], x['g']))]
ZIEL.write_text(json.dumps({'stand': now.strftime('%Y-%m-%dT%H:%MZ'), 'quellen': status, 'spiele': L}, ensure_ascii=False, indent=0))
print(len(L), 'Spiele')
