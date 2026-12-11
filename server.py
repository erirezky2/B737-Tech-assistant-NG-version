#!/usr/bin/env python3
"""Server aplikasi pencarian manual B737NG.

Menjalankan web statis (index.html, assets/) sekaligus API pencarian di atas
data/index.json — sehingga browser tidak perlu mengunduh seluruh isi manual.

  python3 server.py            # http://0.0.0.0:3000
  python3 server.py 8080
"""
import gzip
import hashlib
import http.server
import json
import os
import re
import socketserver
import sys
import threading
import time
import urllib.parse
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(ROOT, 'data', 'index.json')
INDEX_GZ = INDEX_PATH + '.gz'
DRIVE_MAP_PATH = os.path.join(ROOT, 'data', 'drive-map.json')
DRIVE_MAP = {}
_PDF_LOCK = threading.Lock()

ATA_TITLES = {
    '05': 'Time Limits', '06': 'Dimensions and Areas', '07': 'Lifting and Shoring',
    '08': 'Leveling and Weighing', '09': 'Towing and Taxiing',
    '10': 'Parking, Mooring, Storage', '11': 'Placards and Markings',
    '12': 'Servicing', '20': 'Standard Practices', '21': 'Air Conditioning',
    '22': 'Auto Flight', '23': 'Communications', '24': 'Electrical Power',
    '25': 'Equipment/Furnishings', '26': 'Fire Protection', '27': 'Flight Controls',
    '28': 'Fuel', '29': 'Hydraulic Power', '30': 'Ice and Rain Protection',
    '31': 'Indicating/Recording', '32': 'Landing Gear', '33': 'Lights',
    '34': 'Navigation', '35': 'Oxygen', '36': 'Pneumatic', '38': 'Water/Waste',
    '44': 'Cabin Systems', '46': 'Information Systems', '47': 'Inert Gas System',
    '49': 'Auxiliary Power Unit', '51': 'Structures', '52': 'Doors',
    '53': 'Fuselage', '54': 'Nacelles/Pylons', '55': 'Stabilizers',
    '56': 'Windows', '57': 'Wings', '70': 'Power Plant', '71': 'Power Plant',
    '72': 'Engine', '73': 'Engine Fuel and Control', '74': 'Ignition',
    '75': 'Bleed Air', '76': 'Engine Controls', '77': 'Engine Indicating',
    '78': 'Exhaust', '79': 'Engine Oil', '80': 'Starting',
}

SYN_RAW = [
    ('hyd', 'hydraulic'), ('hidrolik', 'hydraulic'), ('hydro', 'hydraulic'),
    ('elec', 'electrical'), ('electric', 'electrical'),
    ('apu', 'auxiliary power unit'), ('pneu', 'pneumatic'), ('pnuematic', 'pneumatic'),
    ('ac', 'air conditioning'), ('acs', 'air conditioning'),
    ('pack', 'air conditioning pack'), ('packs', 'air conditioning pack'),
    ('ldg', 'landing gear'), ('gear', 'landing gear'),
    ('eng', 'engine'), ('engines', 'engine'),
    ('tr', 'thrust reverser'), ('reverser', 'thrust reverser'),
    ('cb', 'circuit breaker'), ('cbs', 'circuit breaker'),
    ('eicas', 'engine indicating and crew alerting system'),
    ('fms', 'flight management system'), ('fmc', 'flight management computer'),
    ('mcp', 'mode control panel'), ('afds', 'autopilot flight director system'),
    ('autopilot', 'autopilot flight director system'),
    ('adiru', 'air data inertial reference unit'),
    ('iru', 'inertial reference unit'), ('pitot', 'pitot static'),
    ('static', 'pitot static'), ('firex', 'fire extinguisher'),
    ('extinguisher', 'fire extinguisher'), ('oxy', 'oxygen'), ('o2', 'oxygen'),
    ('batt', 'battery'), ('bat', 'battery'),
    ('gen', 'generator'), ('generators', 'generator'), ('xfr', 'transfer'),
    ('pwr', 'power'), ('qrh', 'quick reference handbook'),
    ('fcom', 'flight crew operations manual'), ('amm', 'aircraft maintenance manual'),
    ('mel', 'minimum equipment list'), ('cdl', 'configuration deviation list'),
    ('srm', 'structural repair manual'), ('ipc', 'illustrated parts catalog'),
    ('wdm', 'wiring diagram manual'), ('ssm', 'system schematics manual'),
    ('fppm', 'flight planning and performance manual'),
    ('fctm', 'flight crew training manual'), ('fim', 'fault isolation manual'),
    ('temp', 'temperature'), ('press', 'pressure'),
    ('vavle', 'valve'), ('ind', 'indication'), ('indicating', 'indication'),
    ('sel', 'selector'), ('sw', 'switch'), ('switches', 'switch'),
    ('proc', 'procedure'), ('procedures', 'procedure'), ('lim', 'limitation'),
    ('limits', 'limitation'),
]

SYN = {}
for a, b in SYN_RAW:
    SYN.setdefault(a, set()).add(b)
    SYN.setdefault(b, set()).add(a)

JUNK_RE = re.compile(
    r'LEFT BLANK|TABLE OF CONTENTS|EFFECTIVE PAGES|LIST OF (FIGURES|TABLES)'
    r'|HOW TO USE|END OF TASK|^TASK \S+$', re.I)

TOKEN_RE = re.compile(r'[a-z0-9][a-z0-9\-/.]*')
WORD_RE = re.compile(r'[a-z0-9]+')


def normalize(s: str) -> str:
    """huruf kecil, semua non-alfanumerik jadi spasi, panjang TETAP."""
    return re.sub(r'[^a-z0-9]', ' ', s.lower())


# ---------------------------------------------------------------- state
SECTIONS = []          # list of dict
BY_ID = {}
MANUALS = []
ATA_COUNTS = {}
MANUAL_COUNTS = {}
VOCAB = None
FAULTS = []            # tabel gejala FIM: "gejala -> task pemecahan masalah"
TASK_TO_SECTION = {}   # "32-11-802" -> id bagian FIM


def prose_ratio(text):
    """0..1 — seberapa 'teks sungguhan' sebuah bagian.

    Halaman gambar/label berisi banyak baris sangat pendek ("B", "CFWD",
    "[27] TOWING LEVER"), halaman prosedur berisi kalimat utuh.
    """
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    if not lines:
        return 0.0
    full = sum(1 for l in lines if len(l.split()) >= 6)
    return full / len(lines)


def load_drive_map():
    """Peta path PDF lokal -> file ID Google Drive (opsional)."""
    global DRIVE_MAP
    try:
        with open(DRIVE_MAP_PATH, encoding='utf-8') as fh:
            DRIVE_MAP = json.load(fh)
    except (OSError, ValueError):
        DRIVE_MAP = {}


def ensure_pdf(rel):
    """Pastikan PDF ada di disk. Kalau belum, unduh dari Google Drive."""
    path = os.path.abspath(os.path.join(ROOT, rel))
    manuals_dir = os.path.join(ROOT, 'manuals') + os.sep
    if not path.startswith(manuals_dir) or not path.lower().endswith('.pdf'):
        return None
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    fid = DRIVE_MAP.get(rel) or DRIVE_MAP.get(os.path.basename(rel))
    if not fid:
        return None
    with _PDF_LOCK:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.part'
        try:
            import gdown
            got = gdown.download(id=fid, output=tmp, quiet=True)
            if not got or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
                raise OSError('unduhan kosong')
            os.replace(tmp, path)
        except Exception as exc:                        # noqa: BLE001
            print(f'[drive] gagal unduh {rel}: {exc}', flush=True)
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
    return path


class _Stream:
    """Pembaca JSON bertahap supaya memori tetap kecil saat indeks dimuat."""

    def __init__(self, fh, chunk=1 << 20):
        self.fh = fh
        self.chunk = chunk
        self.buf = ''
        self.pos = 0
        self.eof = False
        self.dec = json.JSONDecoder()

    def _fill(self):
        if self.eof:
            return False
        data = self.fh.read(self.chunk)
        if not data:
            self.eof = True
            return False
        self.buf = self.buf[self.pos:] + data
        self.pos = 0
        return True

    def skip_ws(self):
        while True:
            while self.pos < len(self.buf) and self.buf[self.pos] in ' \t\r\n':
                self.pos += 1
            if self.pos < len(self.buf) or not self._fill():
                return

    def peek(self):
        self.skip_ws()
        while self.pos >= len(self.buf):
            if not self._fill():
                raise ValueError('JSON tidak lengkap')
            self.skip_ws()
        return self.buf[self.pos]

    def expect(self, ch):
        got = self.peek()
        if got != ch:
            raise ValueError(f'JSON rusak: butuh {ch!r}, dapat {got!r}')
        self.pos += 1

    def read_string(self):
        self.skip_ws()
        while True:
            try:
                val, end = json.decoder.scanstring(self.buf, self.pos + 1)
            except ValueError:
                if self._fill():
                    continue
                raise
            self.pos = end
            return val

    def read_value(self):
        self.skip_ws()
        while True:
            try:
                val, end = self.dec.raw_decode(self.buf, self.pos)
            except ValueError:
                if self._fill():
                    continue
                raise
            self.pos = end
            return val


def make_entry(s):
    """Satu bagian indeks; teks asli disimpan terkompresi (hemat memori)."""
    text = s.get('text') or ''
    ata = str(s.get('ata') or '00').zfill(2)
    chapter = s.get('chapter') or ATA_TITLES.get(ata, '')
    return {
        'id': s['id'],
        'manual': s.get('manual', 'doc'),
        'ata': ata,
        'title': s.get('title') or '(tanpa judul)',
        'page': s.get('page', ''),
        'pageEnd': s.get('pageEnd', ''),
        'source': s.get('source', ''),
        'taskKey': s.get('taskKey', ''),
        'pdf': s.get('pdf', ''),
        'phys': s.get('phys') or [],
        'chapter': chapter,
        'nt': normalize(text),
        'ntitle': normalize(s.get('title') or ''),
        'nchapter': normalize(chapter),
        'prose': prose_ratio(text),
        'tlen': len(text),
        'cz': zlib.compress(text.encode('utf-8'), 6) if text else b'',
    }


def sec_text(sec):
    """Teks asli sebuah bagian."""
    cz = sec.get('cz')
    if cz:
        return zlib.decompress(cz).decode('utf-8', 'ignore')
    return sec.get('text') or ''


def load_index():
    global SECTIONS, BY_ID, MANUALS, ATA_COUNTS, MANUAL_COUNTS, FAULTS
    t0 = time.time()
    use_gz = os.path.exists(INDEX_GZ)
    path = INDEX_GZ if use_gz else INDEX_PATH
    data = {}
    out = []
    with (gzip.open(path, 'rt', encoding='utf-8') if use_gz
          else open(path, encoding='utf-8')) as fh:
        st = _Stream(fh)
        st.expect('{')
        while True:
            ch = st.peek()
            if ch == '}':
                st.pos += 1
                break
            if ch == ',':
                st.pos += 1
                continue
            key = st.read_string()
            st.expect(':')
            if key != 'sections':
                data[key] = st.read_value()
                continue
            st.expect('[')
            while True:
                ch = st.peek()
                if ch == ']':
                    st.pos += 1
                    break
                if ch == ',':
                    st.pos += 1
                    continue
                out.append(make_entry(st.read_value()))
    MANUALS = data.get('manuals', [])
    SECTIONS = out
    BY_ID = {s['id']: s for s in out}
    TASK_TO_SECTION.clear()
    for s in out:
        k = s['taskKey']
        if k and k not in TASK_TO_SECTION:
            TASK_TO_SECTION[k] = s['id']

    FAULTS = []
    for f in data.get('faults', []):
        FAULTS.append({
            'desc': f.get('desc', ''),
            'code': f.get('code', ''),
            'chapter': f.get('chapter', ''),
            'task': f.get('task', ''),
            'ata': str(f.get('ata') or '00'),
            'source': f.get('source', ''),
            'page': f.get('page', ''),
            'nd': normalize(f.get('desc', '')),
            'ncode': normalize(f.get('code', '')),
            'ntask': normalize(f"{f.get('chapter', '')} {f.get('task', '')}"),
        })
    MANUAL_COUNTS = {}
    ATA_COUNTS = {}
    for s in out:
        MANUAL_COUNTS[s['manual']] = MANUAL_COUNTS.get(s['manual'], 0) + 1
        ATA_COUNTS[s['ata']] = ATA_COUNTS.get(s['ata'], 0) + 1
    print(f'[index] {len(out):,} bagian dimuat dalam {time.time() - t0:.1f}s')


def manual_label(mid):
    for m in MANUALS:
        if m['id'] == mid:
            return m.get('short') or m.get('name', mid)
    return mid.upper()


def manual_name(mid):
    for m in MANUALS:
        if m['id'] == mid:
            return m.get('name', mid)
    return mid.upper()


# ---------------------------------------------------------------- pencarian
def tokenize(s):
    return [t for t in TOKEN_RE.findall(s.lower())
            if len(t) > 1 or any(c.isdigit() for c in t)]


def parse_query(raw):
    phrases = []

    def take(m):
        p = m.group(1).strip()
        if p:
            phrases.append(p)
        return ' '

    rest = re.sub(r'"([^"]*)"?', take, raw)
    terms = list(dict.fromkeys(tokenize(rest)))
    return terms, phrases


def candidates(term, expand=None):
    out = [term]
    out.extend(SYN.get(term, ()))
    bare = re.sub(r'[^a-z0-9]+', ' ', term)
    if bare != term and bare.strip():
        out.append(bare)
    if expand:
        out.extend(expand.get(term, ()))
    seen, uniq = set(), []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def count_occ(hay, needle, cap=8):
    if not needle:
        return 0
    n, i = 0, 0
    while True:
        i = hay.find(needle, i)
        if i == -1:
            return n
        n += 1
        if n >= cap:
            return n
        i += len(needle)


def term_score(sec, term, expand):
    """kembalikan (skor, apakah muncul di judul)"""
    best = 0.0
    in_title = False
    chapter_norm = sec['nchapter']
    for c in candidates(term, expand):
        w = 1.0 if c == term else 0.72
        if c in sec['ntitle']:
            in_title = True
            s = (24 if sec['ntitle'].startswith(c) else 17) * w
            best = max(best, s)
        n = count_occ(sec['nt'], c)
        if n:
            best = max(best, (5 + min(n, 5)) * w)
        if chapter_norm and c in chapter_norm:
            best = max(best, 12 * w)
    return best, in_title


def score_section(sec, terms, phrases, mode, expand):
    total, matched, title_hits = 0.0, 0, 0
    for t in terms:
        s, in_title = term_score(sec, t, expand)
        if s > 0:
            matched += 1
            total += s
        if in_title:
            title_hits += 1
    if mode == 'all' and terms and matched < len(terms):
        return 0.0
    for p in phrases:
        pn = normalize(p).strip()
        if not pn:
            continue
        if pn in sec['ntitle']:
            total += 34
            matched += 1
            continue
        if pn in sec['nt']:
            total += 20
            matched += 1
            continue
        if mode == 'all':
            return 0.0
    if not matched:
        return 0.0
    if terms and title_hits == len(terms):
        total += 55
    elif title_hits >= 2:
        total += 18
    wanted = len(terms) + len(phrases)
    if wanted > 1:
        total *= 1 + 0.3 * (matched / wanted)
    if len(terms) > 1 and len(sec['ntitle']) < 90:
        total *= 1.08
    if JUNK_RE.search(sec['title']):
        total *= 0.08

    # halaman gambar (cuma label) tidak seberguna teks prosedur
    if sec['prose'] < 0.10:
        total *= 0.30
    elif sec['prose'] < 0.22:
        total *= 0.65
    if sec['tlen'] < 220:
        total *= 0.75

    # FIM = buku troubleshooting, sedikit dinaikkan untuk pertanyaan gejala
    if sec['manual'] == 'fim':
        total *= 1.15
    return total


def fault_search(raw, limit=40):
    """Cari di tabel gejala FIM (kode fault + maintenance message BITE)."""
    terms = [t for t in tokenize(raw) if t not in ('task', 'fim') and len(t) > 1]
    if not terms:
        return {'total': 0, 'hits': [], 'q': raw}
    full, part = [], []
    for f in FAULTS:
        hay = f['nd'] + ' ' + f['ncode'] + ' ' + f['ntask']
        matched = [t for t in terms if t in hay]
        if not matched:
            continue
        base = min(len(f['desc']), 200) * 0.05
        if len(matched) == len(terms):
            sc = 100.0 + (25 if f['nd'].startswith(terms[0]) else 0) - base
            full.append((sc, f))
        else:
            part.append((len(matched) / len(terms) * 60.0 - base, f))
    # utamakan baris yang memuat SEMUA kata; sisa kata hanya bila hasilnya sedikit
    scored = full if len(full) >= 5 else full + part
    scored.sort(key=lambda x: (-x[0], x[1]['desc']))
    hits = []
    for sc, f in scored[:limit]:
        sid = TASK_TO_SECTION.get(f"{f['chapter']}-{f['task']}", '')
        sec = BY_ID.get(sid) if sid else None
        hits.append({
            'desc': f['desc'],
            'code': f['code'],
            'chapter': f['chapter'],
            'task': f['task'],
            'ata': f['ata'],
            'page': f['page'],
            'id': sid,
            'title': sec['title'] if sec else '',
            'pageEnd': sec['pageEnd'] if sec else '',
            'score': round(sc, 1),
        })
    return {'total': len(scored), 'hits': hits, 'q': raw, 'terms': terms}


def ensure_vocab():
    global VOCAB
    if VOCAB is None:
        t0 = time.time()
        words = set()
        for s in SECTIONS:
            for w in WORD_RE.findall(s['nt']):
                if len(w) >= 4:
                    words.add(w)
        VOCAB = words
        print(f'[index] kosakata {len(words):,} kata ({time.time() - t0:.1f}s)')
    return VOCAB


def lev_le(a, b, limit):
    if a == b:
        return True
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        best_row = cur[0]
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            best_row = min(best_row, cur[j])
        if best_row > limit:
            return False
        prev = cur
    return prev[-1] <= limit


def fuzzy_for(term):
    if len(term) < 4 or term[0].isdigit():
        return []
    limit = 2 if len(term) >= 7 else 1
    out = []
    for w in ensure_vocab():
        if w[0] != term[0] or abs(len(w) - len(term)) > limit:
            continue
        if lev_le(w, term, limit):
            out.append(w)
            if len(out) >= 6:
                break
    return out


def snippet(sec, needles, width=280):
    nt = sec['nt']
    at = -1
    for nd in needles:
        i = nt.find(nd)
        if i != -1 and (at == -1 or i < at):
            at = i
    text = sec_text(sec)
    start = 0
    if at > 90:
        start = max(0, at - 90)
        sp = text.find(' ', start)
        if sp != -1 and sp - start < 40:
            start = sp + 1
    end = min(len(text), start + width)
    if end < len(text):
        sp = text.rfind(' ', start, end)
        if sp > start:
            end = sp
    body = text[start:end]
    ranges = ranges_in(nt, start, end, needles)
    prefix = '\u2026 ' if start > 0 else ''
    suffix = ' \u2026' if end < len(text) else ''
    if prefix:
        ranges = [[a + 2, b + 2] for a, b in ranges]
    return prefix + body + suffix, ranges


def ranges_in(nt, start, end, needles):
    spans = []
    for nd in needles:
        if len(nd) < 2:
            continue
        i = nt.find(nd, start)
        while i != -1 and i < end:
            spans.append((i, min(i + len(nd), end)))
            i = nt.find(nd, i + len(nd))
    if not spans:
        return []
    spans.sort()
    merged = [list(spans[0])]
    for a, b in spans[1:]:
        if a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [[a - start, b - start] for a, b in merged]


def needles_for(terms, phrases, expand):
    out = []
    for t in terms:
        for c in candidates(t, expand):
            if len(c) > 1:
                out.append(c)
    for p in phrases:
        pn = normalize(p).strip()
        if pn:
            out.append(pn)
    return list(dict.fromkeys(out))


def search(raw, mode='all', manual='all', ata='all', limit=60):
    terms, phrases = parse_query(raw)
    if not terms and not phrases:
        return {'total': 0, 'hits': [], 'q': raw}

    pool = [s for s in SECTIONS
            if (manual == 'all' or s['manual'] == manual)
            and (ata == 'all' or s['ata'] == ata)]

    expand = {}
    scored = []
    for sec in pool:
        sc = score_section(sec, terms, phrases, mode, expand)
        if sc > 0:
            scored.append((sc, sec))

    if len(scored) < 8:
        added = False
        for t in terms:
            fz = fuzzy_for(t)
            if fz:
                expand[t] = fz
                added = True
        if added:
            seen = {s['id'] for _, s in scored}
            for sec in pool:
                if sec['id'] in seen:
                    continue
                sc = score_section(sec, terms, phrases, mode, expand) * 0.85
                if sc > 0:
                    scored.append((sc, sec))

    scored.sort(key=lambda x: (-x[0], x[1]['title']))
    needles = needles_for(terms, phrases, expand)
    hits = []
    for sc, sec in scored[:limit]:
        snip, ranges = snippet(sec, needles)
        hits.append({
            'id': sec['id'],
            'manual': sec['manual'],
            'manualLabel': manual_label(sec['manual']),
            'ata': sec['ata'],
            'chapter': sec['chapter'],
            'title': sec['title'],
            'page': sec['page'],
            'pageEnd': sec['pageEnd'],
            'source': sec['source'],
            'snip': snip,
            'ranges': ranges,
            'score': round(sc, 1),
        })
    return {'total': len(scored), 'hits': hits, 'q': raw, 'terms': terms, 'phrases': phrases}


# ---------------------------------------------------------------- HTTP
class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def log_message(self, fmt, *args):
        pass

    def json_reply(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == '/api/faults':
            t0 = time.time()
            raw = (qs.get('q', [''])[0] or '').strip()
            try:
                limit = max(1, min(200, int(qs.get('limit', ['60'])[0])))
            except ValueError:
                limit = 60
            res = fault_search(raw, limit)
            res['ms'] = round((time.time() - t0) * 1000)
            return self.json_reply(res)

        if parsed.path == '/api/meta':
            return self.json_reply({
                'sections': len(SECTIONS),
                'faults': len(FAULTS),
                'manuals': [
                    {'id': m['id'], 'name': m.get('name', m['id']),
                     'short': m.get('short', m['id'].upper()),
                     'count': MANUAL_COUNTS.get(m['id'], 0)}
                    for m in MANUALS
                ],
                'ata': [
                    {'ata': a,
                     'chapter': ATA_TITLES.get(a, ''),
                     'count': ATA_COUNTS[a]}
                    for a in sorted(ATA_COUNTS)
                ],
            })

        if parsed.path == '/api/search':
            t0 = time.time()
            raw = (qs.get('q', [''])[0] or '').strip()
            mode = 'any' if qs.get('mode', ['all'])[0] == 'any' else 'all'
            manual = qs.get('manual', ['all'])[0] or 'all'
            ata = qs.get('ata', ['all'])[0] or 'all'
            try:
                limit = max(1, min(200, int(qs.get('limit', ['60'])[0])))
            except ValueError:
                limit = 60
            res = search(raw, mode, manual, ata, limit)
            res['ms'] = round((time.time() - t0) * 1000)
            return self.json_reply(res)

        if parsed.path == '/api/page':
            return self.serve_page(qs)

        if parsed.path == '/api/doc':
            sec = BY_ID.get(qs.get('id', [''])[0])
            if not sec:
                return self.json_reply({'error': 'not found'}, 404)
            raw = (qs.get('q', [''])[0] or '')
            terms, phrases = parse_query(raw)
            needles = needles_for(terms, phrases, None)
            full = sec_text(sec)
            cap = 160000
            text = full[:cap]
            return self.json_reply({
                'id': sec['id'],
                'manual': sec['manual'],
                'manualLabel': manual_label(sec['manual']),
                'manualName': manual_name(sec['manual']),
                'ata': sec['ata'],
                'chapter': sec['chapter'],
                'title': sec['title'],
                'page': sec['page'],
                'pageEnd': sec['pageEnd'],
                'source': sec['source'],
                'text': text,
                'pdf': sec.get('pdf', ''),
                'phys': sec.get('phys') or [],
                'ranges': ranges_in(sec['nt'], 0, len(text), needles),
                'truncated': len(full) > cap,
            })

        return super().do_GET()


    # --- gambar halaman asli dari PDF -------------------------------------
    def serve_page(self, qs):
        doc = (qs.get('doc', [''])[0] or '').strip()
        try:
            pnum = int(qs.get('p', ['0'])[0])
            width = max(600, min(2400, int(qs.get('w', ['1500'])[0])))
        except ValueError:
            return self.json_reply({'error': 'parameter tidak valid'}, 400)
        manuals_dir = os.path.join(ROOT, 'manuals') + os.sep
        path = os.path.abspath(os.path.join(ROOT, doc))
        if (not doc or not path.startswith(manuals_dir)
                or not path.lower().endswith('.pdf') or pnum < 1):
            return self.json_reply({'error': 'permintaan tidak valid'}, 400)
        if not os.path.exists(path):
            path = ensure_pdf(doc)
        if not path:
            return self.json_reply({'error': 'PDF tidak ditemukan'}, 404)

        cache_dir = os.path.join(ROOT, 'data', 'pages')
        os.makedirs(cache_dir, exist_ok=True)
        key = hashlib.md5(f'{path}|{pnum}|{width}'.encode()).hexdigest()
        out = os.path.join(cache_dir, key + '.png')
        if not os.path.exists(out):
            try:
                import pymupdf
                with pymupdf.open(path) as pdf:
                    if pnum > pdf.page_count:
                        return self.json_reply({'error': 'halaman di luar jangkauan'}, 404)
                    page = pdf[pnum - 1]
                    zoom = width / max(1.0, page.rect.width)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                    tmp = f'{out}.{os.getpid()}.{time.time_ns()}.png'
                    pix.save(tmp)
                    os.replace(tmp, out)
            except Exception as exc:                        # noqa: BLE001
                return self.json_reply({'error': f'gagal render: {exc}'}, 500)

        with open(out, 'rb') as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'public, max-age=604800')
        self.end_headers()
        self.wfile.write(body)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    load_drive_map()
    load_index()
    httpd = Server(('0.0.0.0', port), Handler)
    print(f'B737NG Tech Assistant siap di http://0.0.0.0:{port}')
    httpd.serve_forever()
