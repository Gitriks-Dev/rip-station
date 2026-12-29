#!/usr/bin/env python3
"""
Rip Station (NAS edition)
  Runs in Docker on the NAS. Insert a disc in the Blu-ray drive plugged into the NAS:
  it reads the disc, picks the right titles, rips them with MakeMKV straight onto the
  NAS, names everything for Jellyfin and files it into Movies / TV Shows, then ejects.
  The window is a web page served on port 8765.
"""
import os, re, sys, json, time, glob, shutil, errno, stat, struct, threading, subprocess, queue, traceback
import urllib.request, urllib.error, urllib.parse, collections, fcntl, hashlib, ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = '24.26.4'   # MAJOR.MINOR.PATCH - bump with every change and add a CHANGELOG.md entry

# ---------------- settings (docker-compose environment) ----------------
APP_DIR   = os.path.dirname(os.path.abspath(__file__))
DATA      = os.environ.get('RS_DATA', os.path.join(APP_DIR, 'data'))
DRIVE     = os.environ.get('RS_DRIVE', '/dev/sr0')
MOVIES    = os.environ.get('RS_MOVIES', '/media/movies')
TV        = os.environ.get('RS_TV', '/media/tv')
HOMEV     = os.environ.get('RS_HOME', '/media/home')          # Home Videos share (family discs, saved as they are)
PORT      = int(os.environ.get('RS_PORT', '8765'))
PIN       = os.environ.get('RS_PIN', '').strip()
NTFY      = os.environ.get('RS_NTFY', '').strip()
MK_KEY    = os.environ.get('RS_MAKEMKV_KEY', '').strip()
FAKE_DISC = os.environ.get('RS_FAKE_DISC', '')          # test hook: a file whose text is the disc label
STAGE_DIR = '.ripstation'                                # hidden work folder inside each share (Jellyfin skips dot folders)
MIN_LEN   = '120'
HOME_MIN_LEN = '10'
PROG_STALL_INFO = int(os.environ.get('RS_PROG_STALL_INFO', '600'))   # disc read stuck at the same % this long = give up
PROG_STALL_MKV = 1200
STALL_SECS = 900

LOGS    = os.path.join(DATA, 'logs')
DISC_LOGS = os.path.join(LOGS, 'discs')                  # one log per disc / movie
POSTERS = os.path.join(DATA, 'posters')
HOME    = os.path.join(DATA, 'home')
for d in (DATA, LOGS, DISC_LOGS, POSTERS, HOME):
    os.makedirs(d, exist_ok=True)
os.environ['HOME'] = HOME
HISTORY_FILE  = os.path.join(DATA, 'history.jsonl')
SETTINGS_FILE = os.path.join(DATA, 'settings.json')
RIPPED_FILE   = os.path.join(DATA, 'ripped-discs.txt')
DONE_TITLES   = os.path.join(DATA, 'done-titles.txt')
EARLY_FILED   = os.path.join(DATA, 'early-filed.txt')   # 'label|title id' of movies sent off to be filed before their disc finished
PC_LABELS     = os.path.join(APP_DIR, 'ripped-on-pc.txt')
# Format logos are trademarks, so none ship with Rip Station: put your own in logos/ next to the app (README, 'Logos').
LOGO_DIR      = os.environ.get('RS_LOGOS', os.path.join(APP_DIR, 'logos'))
LOGO_TYPES    = {'.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg'}
UA = 'RipStation/2.0 (personal home media tool)'

LOCK = threading.RLock()
EVENTS = collections.deque(maxlen=600)
CMDS = queue.Queue()
SORT_Q = queue.Queue()


def find_makemkv():
    for p in (os.environ.get('RS_MAKEMKV', ''), shutil.which('makemkvcon') or '',
              '/opt/makemkv/bin/makemkvcon', '/usr/bin/makemkvcon', '/usr/local/bin/makemkvcon'):
        if p and os.path.exists(p):
            return p
    return ''


MAKEMKV = find_makemkv()

# ---------------- small helpers ----------------
def now_str():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def fmt_time(sec):
    try:
        sec = float(sec)
    except Exception:
        return '--:--'
    if sec < 0 or sec != sec or sec == float('inf'):
        return '--:--'
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return ('%d:%02d:%02d' % (h, m, s)) if h else ('%02d:%02d' % (m, s))


def add_event(level, msg, src='rip'):
    t = time.localtime()
    e = {'t': time.strftime('%H:%M:%S', t), 'd': time.strftime('%Y-%m-%d', t), 'l': level, 's': src, 'm': str(msg)}
    with LOCK:
        EVENTS.append(e)
    try:
        with open(os.path.join(LOGS, 'rip-station-%s.log' % e['d']), 'a', encoding='utf-8') as f:
            f.write('%s %s [%-5s] [%-4s] %s\n' % (e['d'], e['t'], level.upper(), src, msg))
    except Exception:
        pass
    if not str(msg).startswith('MakeMKV: '):            # MakeMKV's own lines are already in the disc log
        job_log_write('[%-5s] %s' % (level.upper(), msg), src)
    try:
        print('%s [%s] [%s] %s' % (e['t'], level, src, msg), flush=True)
    except Exception:
        pass


# ---------------- one log per disc / movie ----------------
# Everything that happens to one disc (reading, ripping, MakeMKV's own messages, filing) also goes into its own
# file in data/logs/discs, named '<date> <time> <name>.log'. When a movie is filed the file is renamed to the
# movie's name. The id is the date-and-time stamp at the front, so links keep working after the rename.
JOB_LOGS = {}                    # 'rip' / 'copy' -> {'path': ..., 'id': ..., 'thread': ident}
JOB_LOG_LOCK = threading.Lock()
LOG_ID_RE = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}\.\d{2}\.\d{2}$')


def log_file_name(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', '-', str(name or 'disc')).strip(' .')[:120] or 'disc'


def job_log_path(log_id):
    if not log_id or not LOG_ID_RE.match(str(log_id)):
        return None
    hits = sorted(glob.glob(os.path.join(glob.escape(DISC_LOGS), glob.escape(log_id) + ' *.log')))
    return hits[0] if hits else None


def job_log_start(role, name):
    """Starts a new log for one disc. Returns its id."""
    with JOB_LOG_LOCK:
        stamp = time.strftime('%Y-%m-%d %H.%M.%S')
        while job_log_path(stamp):
            time.sleep(1)
            stamp = time.strftime('%Y-%m-%d %H.%M.%S')
        path = os.path.join(DISC_LOGS, '%s %s.log' % (stamp, log_file_name(name)))
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write('Rip Station %s - log for %s\nStarted %s\n\n' % (VERSION, name, now_str().replace('T', ' ')))
        except Exception:
            return None
        JOB_LOGS[role] = {'path': path, 'id': stamp, 'thread': threading.get_ident()}
        return stamp


def job_log_use(role, log_id, name):
    """Carries on writing to an existing disc log (filing after the rip); starts one if it is gone."""
    path = job_log_path(log_id)
    if not path:
        return job_log_start(role, name)
    JOB_LOGS[role] = {'path': path, 'id': log_id, 'thread': threading.get_ident()}
    return log_id


def job_log_end(role):
    JOB_LOGS.pop(role, None)


def job_log_id(role=None):
    """The current disc log id: the given role's, or the one this thread is writing."""
    if role:
        j = JOB_LOGS.get(role)
        return j and j['id']
    me = threading.get_ident()
    for j in list(JOB_LOGS.values()):
        if j['thread'] == me:
            return j['id']
    return None


def job_log_write(text, src='rip'):
    j = JOB_LOGS.get('copy' if src == 'copy' else 'rip' if src == 'rip' else '')
    if not j:
        return
    try:
        with open(j['path'], 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))
    except Exception:
        pass


def job_log_rename(role, name):
    """Renames the current disc log after the movie or show it became."""
    j = JOB_LOGS.get(role)
    if not j or not name:
        return
    with JOB_LOG_LOCK:
        new = os.path.join(DISC_LOGS, '%s %s.log' % (j['id'], log_file_name(name)))
        if new == j['path']:
            return
        try:
            os.replace(j['path'], new)
        except Exception:
            return
        # the ripping side may still be writing the same log (it ejects the disc after filing has started): it
        # follows the new name, or its last lines went to a second, nearly empty log the page showed instead
        for other in JOB_LOGS.values():
            if other['path'] == j['path']:
                other['path'] = new
        j['path'] = new


def disc_logs(n=200):
    out = []
    for p in sorted(glob.glob(os.path.join(glob.escape(DISC_LOGS), '*.log')), reverse=True)[:n]:
        leaf = os.path.basename(p)[:-4]
        try:
            size = os.path.getsize(p)
        except Exception:
            size = 0
        out.append({'id': leaf[:19], 'name': leaf[20:], 'bytes': size})
    return out


def add_history(kind, label, text, poster=None, log=None):
    row = {'t': now_str(), 'kind': kind, 'label': label, 'text': text, 'poster': poster}
    log = log or job_log_id()
    if log:
        row['log'] = log
    try:
        with open(HISTORY_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row) + '\n')
    except Exception:
        pass


def read_history(n=60):
    out = []
    try:
        with open(HISTORY_FILE, encoding='utf-8') as f:
            for line in f.readlines()[-n:]:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def get_settings():
    s = {'notify': 'all', 'homevideo': False}
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            s.update(json.load(f))
    except Exception:
        pass
    return s


def save_settings(s):
    tmp = SETTINGS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(s, f)
    os.replace(tmp, SETTINGS_FILE)


def notify(title, text, kind='important'):
    mode = get_settings().get('notify', 'all')
    if not NTFY or mode == 'off' or (mode == 'important' and kind != 'important'):
        return
    add_event('debug', 'Phone alert (%s): %s - %s' % (kind, title, text))
    def go():
        try:
            req = urllib.request.Request('https://ntfy.sh/' + NTFY, data=text.encode('utf-8'),
                                         headers={'Title': title.encode('ascii', 'replace').decode(), 'User-Agent': UA})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def http_json(url, timeout=8):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def safe_name(s):
    return re.sub(r'[^A-Za-z0-9 _.-]', '', s or '').strip() or 'disc'


def read_lines(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return [x.strip() for x in f if x.strip()]
    except Exception:
        return []


def append_line(path, line):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


PUID = int(os.environ.get('RS_PUID', '1000'))
PGID = int(os.environ.get('RS_PGID', '10'))


def own_like(path, ref=None):
    """Give new files/folders the NAS user's ownership (same as files copied over the network), so SMB and Jellyfin can use them."""
    try:
        os.chown(path, PUID, PGID)
        os.chmod(path, 0o770 if os.path.isdir(path) else 0o660)
    except Exception:
        pass


def make_dirs(path, share):
    """mkdir -p, giving every folder we create the share's owner."""
    todo = []
    p = path
    while p and not os.path.isdir(p):
        todo.append(p)
        p = os.path.dirname(p)
    os.makedirs(path, exist_ok=True)
    for d in todo:
        own_like(d, share)
    return todo


# ---------------- disc label parsing / naming (same rules as the PC version) ----------------
WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10}
SEASON_RE = re.compile(r'(?i)\b(?:season|series|book|volume|vol)\.?\s*([0-9]+|one|two|three|four|five|six|seven|eight|nine|ten)\b')


def to_num(s):
    if re.fullmatch(r'\d+', s):
        return int(s)
    return WORDS.get(s.lower())


def clean_name(s):
    s = re.sub(r'[_:]', ' ', s)
    s = re.sub(r'\s-\s|-\s|\s-', ' ', s)
    s = re.sub(r'[\\/*?"<>|]', '', s)
    s = re.sub(r'\s+', ' ', s).strip(' -.')
    if s and not re.search(r'[a-z]', s):
        s = re.sub(r"[A-Za-z]+('[A-Za-z]+)?", lambda m: m.group(0).capitalize(), s.lower())
    return s


# Disc labels that use a publisher's short code instead of the show's name. VIZ Media's Pokémon DVDs read
# 'VIZ_OI_Vol3' (Adventures on the Orange Islands, disc 3); the other codes follow the same pattern.
VIZ_POKEMON = {'IL': 1, 'OI': 2, 'JJ': 3, 'JLC': 4, 'MQ': 5}
VIZ_RE = re.compile(r'(?i)^VIZ\s+(%s)\s+VOL\.?\s*(\d{1,2})$' % '|'.join(VIZ_POKEMON))


# Some Pokémon season sets print only the season's name and a volume or disc number, with no 'Pokemon' at all:
# 'Black & White V1' is season 14, disc 1. The words must be exactly the season's name (a BW/DP prefix may be left out).
SEASON_ONLY_RE = re.compile(r'(?i)^(.*?\S)\s*\b(?:v|vol\.?|volume|d|dis[ck])\s*(\d{1,2})$')


def pokemon_season_only(label):
    m = SEASON_ONLY_RE.match(re.sub(r'[_\s]+', ' ', label or '').strip())
    if not m:
        return None
    want = set(w for w in _words(m.group(1)) if w not in _FILLER)
    if not want or 'pokemon' in want:
        return None
    for num, title in NAMED_SEASONS['pokemon']:
        have = [w for w in _words(title) if w not in _FILLER]
        if want == set(have) or want == set(w for w in have if w not in ('bw', 'dp')):
            return {'name': 'Pokemon', 'season': num, 'disc': int(m.group(2))}
    return None


LABEL_TAG_RE = re.compile(r'#[0-9A-Fa-f]{4}$')


def clean_label(label):
    """A disc label without the '#6CFA'-style tag some discs carry after their name
    ('Pokémon The Series_ XY Kalos D1#6CFA')."""
    return LABEL_TAG_RE.sub('', (label or '').strip()).strip()


# VIZ labels that name a Pokémon season set in their own words: words of the name -> season.
# 'Pokémon The Series_ XY Kalos D1' is disc 1 of the XY Kalos Quest set (season 18, checked against the box).
POKEMON_LABEL_NAMES = {('xy', 'kalos'): 18}
POKEMON_LABEL_RE = re.compile(r'(?i)^pok[eé]mon(?:\s+the\s+series)?\s*:?\s+(.*?\S)\s*\b(?:v|vol\.?|volume|d|dis[ck])\s*(\d{1,2})$')


# The VIZ Indigo League set (season 1) prints only 'Pokemon Disc 1': no season name or number. Every other set seen
# so far names its season, so a bare 'Pokemon Disc N' is Indigo League (Dec 11, 2026).
POKEMON_DISC_ONLY_RE = re.compile(r'(?i)^pok[eé]mon\s+(?:d|dis[ck])\s*(\d{1,2})$')


def label_alias(label):
    """{'name', 'season', 'disc'} for a label written in a publisher's code or with only a Pokémon season's name, or None."""
    label = clean_label(label)
    m = VIZ_RE.match(re.sub(r'[_\s]+', ' ', label).strip())
    if m:
        return {'name': 'Pokemon', 'season': VIZ_POKEMON[m.group(1).upper()], 'disc': int(m.group(2))}
    m = POKEMON_DISC_ONLY_RE.match(re.sub(r'[_\s]+', ' ', label).strip())
    if m:
        return {'name': 'Pokemon', 'season': 1, 'disc': int(m.group(1))}
    m = POKEMON_LABEL_RE.match(re.sub(r'[_\s]+', ' ', label).strip())
    if m:
        season = POKEMON_LABEL_NAMES.get(tuple(_words(m.group(1))))
        if season:
            return {'name': 'Pokemon', 'season': season, 'disc': int(m.group(2))}
    return pokemon_season_only(label)


def parse_label(label):
    label = clean_label(label)
    alias = label_alias(label)
    if alias:
        return alias
    l = label.replace('_', ' ')
    season = disc = None
    m = SEASON_RE.search(l)
    if m:
        season = to_num(m.group(1))
    m = re.search(r'(?i)\bS(\d{1,2})\s*D(\d{1,2})\b', l)
    if m:
        season, disc = int(m.group(1)), int(m.group(2))
    m = re.search(r'(?i)\bdis[ck]\s*(\d+)\b', l)
    if m:
        disc = int(m.group(1))
    name = re.split(r'(?i)\b(?:season|series|book|volume|vol|dis[ck])\b|\bS\d{1,2}\s*D\d{1,2}\b', l)[0]
    m = None if season is not None else SN_NAMED_RE.search(l)
    if m:                                   # 'Pokemon S8 Advanced Battle D1': season 8, disc 1, the season's name between
        return {'name': clean_name(m.group(1)), 'season': int(m.group(2)), 'disc': int(m.group(3)) if disc is None else disc}
    if season is None:
        named = named_season(l)
        if named:
            return {'name': clean_name(named[0]), 'season': named[1], 'disc': named[2] if disc is None else disc}
    return {'name': clean_name(name), 'season': season, 'disc': disc}


# 'Pokemon S8 Advanced Battle D1': S<n>, then words, then D<n> or Disc <n> at the end
SN_NAMED_RE = re.compile(r"(?i)^(.*?\S)\s+S(\d{1,2})\s+(?:[^\W\d][\w&'-]*\s+)+(?:d|dis[ck])\s*(\d{1,2})\s*$")


def get_season(label):
    label = clean_label(label)
    alias = label_alias(label)
    if alias:
        return alias['season']
    l = (label or '').replace('_', ' ')
    m = SEASON_RE.search(l)
    if m:
        return to_num(m.group(1))
    m = re.search(r'(?i)\bS(\d{1,2})\s*D\d{1,2}\b', l) or SN_NAMED_RE.search(l)
    if m:
        return int(m.group(2) if m.re is SN_NAMED_RE else m.group(1))
    named = named_season(l)
    return named[1] if named else None


# Some season sets print the season's name on the disc instead of its number ('Pokemon Johto Champions D1').
# Numbers follow TVmaze and Jellyfin (TMDB). Horizons is a show of its own there, so it isn't listed.
NAMED_SEASONS = {'pokemon': [
    (1, 'Indigo League'), (2, 'Adventures on the Orange Islands'), (3, 'The Johto Journeys'), (4, 'Johto League Champions'),
    (5, 'Master Quest'), (6, 'Advanced'), (7, 'Advanced Challenge'), (8, 'Advanced Battle'), (9, 'Battle Frontier'),
    (10, 'Diamond and Pearl'), (11, 'DP Battle Dimension'), (12, 'DP Galactic Battles'), (13, 'DP Sinnoh League Victors'),
    (14, 'Black and White'), (15, 'BW Rival Destinies'), (16, 'BW Adventures in Unova and Beyond'), (17, 'XY'),
    (18, 'XY Kalos Quest'), (19, 'XYZ'), (20, 'Sun and Moon'), (21, 'Sun and Moon Ultra Adventures'),
    (22, 'Sun and Moon Ultra Legends'), (23, 'Journeys'), (24, 'Master Journeys'), (25, 'Ultimate Journeys')]}
_FILLER = {'the', 'and', 'on', 'in', 'of', 'a', 'series', 'tv', 'set', 'collection', 'complete'}


def _words(s):
    return [w for w in (fold(x) for x in re.split(r"[\s&:,.+'-]+", s or '')) if w]


def named_season(label):
    """(show name as written, season, disc) for a label that names its season, like 'Pokemon Johto Champions D1'
    (season 4, disc 1), or None. Every word after the show's name must be in the season's name; the closest one wins."""
    l = (label or '').replace('_', ' ')
    disc = None
    m = re.search(r'(?i)\b(?:d|dis[ck])\s*(\d{1,2})\s*$', l.strip())
    if m:
        disc = int(m.group(1))
        l = l.strip()[:m.start()]
    raw = l.split()
    for show, seasons in NAMED_SEASONS.items():
        for cut in range(1, len(raw)):
            if fold(''.join(raw[:cut])) != show:
                continue
            want = [w for w in _words(' '.join(raw[cut:])) if w not in _FILLER]
            if not want:
                break
            best = None
            for num, title in seasons:
                have = [w for w in _words(title) if w not in _FILLER]
                if all(w in have for w in want):
                    extra = len(have) - len(set(want))
                    if best is None or extra < best[0]:
                        best = (extra, num)
            if best:
                return ' '.join(raw[:cut]), best[1], disc
            break
    return None


# '[tmdbid-754]' at the end of a movie folder tells Jellyfin exactly which film it is (no guessing by name)
ID_TAG_RE = re.compile(r'\s*\[(?:tmdbid|imdbid|tvdbid)-[^\]]*\]', re.I)


def norm(s):
    """Folder-matching key: lower-case letters and digits, accents removed ('Pokémon' == 'Pokemon'), no (year)."""
    import unicodedata
    s = unicodedata.normalize('NFKD', re.sub(r'\(\d{4}\)', '', ID_TAG_RE.sub('', s or '')))
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in s if not unicodedata.combining(c)).lower())


def find_folder(root, name, year=None):
    """An existing, non-empty folder for this movie/show (ignoring case, punctuation and a (year)).
    With a year, a folder marked with a different year is a different film (a remake) and doesn't count."""
    if not os.path.isdir(root):
        raise RuntimeError("Can't reach %s on the NAS" % root)
    n = norm(name)
    for d in sorted(os.listdir(root)):
        full = os.path.join(root, d)
        if d.startswith('.') or d.startswith('#') or not os.path.isdir(full) or norm(d) != n:
            continue
        m = re.search(r'\((\d{4})\)\s*$', ID_TAG_RE.sub('', d))
        if year and m and int(m.group(1)) != int(year):
            continue
        for _r, _d, files in os.walk(full):
            if files:
                return d
    return None


# ---------------- reading the disc & choosing titles ----------------
def parse_duration(v):
    try:
        parts = [float(x) for x in v.split(':')]
        while len(parts) < 3:
            parts.insert(0, 0.0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except Exception:
        return 0.0


def parse_info(lines):
    titles = {}
    name = None
    for line in lines:
        m = re.match(r'^CINFO:2,\d+,"(.*)"$', line)
        if m:
            name = m.group(1)
            continue
        m = re.match(r'^SINFO:(\d+),(\d+),(\d+),\d+,"(.*)"$', line)
        if m:
            tid, sid, a, v = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
            t = titles.setdefault(tid, {'id': tid, 'dur': 0.0, 'chapters': 0, 'segs': [], 'bytes': 0.0, 'file': ''})
            t.setdefault('streams', {}).setdefault(sid, {})[a] = v
            continue
        m = re.match(r'^TINFO:(\d+),(\d+),\d+,"(.*)"$', line)
        if not m:
            continue
        tid, a, v = int(m.group(1)), int(m.group(2)), m.group(3)
        t = titles.setdefault(tid, {'id': tid, 'dur': 0.0, 'chapters': 0, 'segs': [], 'bytes': 0.0, 'file': ''})
        if a == 9:
            t['dur'] = parse_duration(v)
        elif a == 8:
            try: t['chapters'] = int(v)
            except Exception: pass
        elif a == 11:
            try: t['bytes'] = float(v)
            except Exception: pass
        elif a == 26:
            t['segs'] = [x.strip() for x in v.split(',') if x.strip()]
        elif a == 27:
            t['file'] = v
        elif a == 16:
            t['src'] = v                     # the playlist it plays on a Blu-ray: '00000.mpls'
    for t in titles.values():
        st = t.pop('streams', {})
        t['streams'] = [st[k] for k in sorted(st)]
    return {'name': name, 'titles': [titles[k] for k in sorted(titles)]}


# ---------------- video and audio formats (shown on the page while a disc rips) ----------------
# First from what MakeMKV reports about the disc, then, once the first part of the ripped file is written,
# exactly from the file itself (ffprobe), which also tells HDR10 and Dolby Vision apart.
LANGS = {'eng': 'English', 'fra': 'French', 'fre': 'French', 'spa': 'Spanish', 'deu': 'German', 'ger': 'German',
         'ita': 'Italian', 'jpn': 'Japanese', 'por': 'Portuguese', 'heb': 'Hebrew', 'rus': 'Russian', 'chi': 'Chinese',
         'zho': 'Chinese', 'kor': 'Korean', 'nld': 'Dutch', 'dut': 'Dutch', 'pol': 'Polish', 'tur': 'Turkish',
         'cze': 'Czech', 'ces': 'Czech', 'hun': 'Hungarian', 'tha': 'Thai', 'ara': 'Arabic', 'hin': 'Hindi',
         'swe': 'Swedish', 'dan': 'Danish', 'nor': 'Norwegian', 'fin': 'Finnish', 'gre': 'Greek', 'ell': 'Greek'}
CHANNELS = {1: 'mono', 2: 'stereo', 3: '2.1', 6: '5.1', 7: '6.1', 8: '7.1'}


def res_name(w, h):
    try:
        w, h = int(w), int(h)
    except Exception:
        return ''
    if h >= 2000 or w >= 3800: return '4K'
    if h >= 1000 or w >= 1900: return '1080p'
    if h >= 700: return '720p'
    if h > 0: return 'SD %dp' % h
    return ''


def video_codec(text):
    t = text.upper()
    if 'HEVC' in t or 'H265' in t or 'H.265' in t or 'MPEGH' in t: return 'HEVC'
    if 'AVC' in t or 'H264' in t or 'H.264' in t or 'MPEG4' in t: return 'H.264'
    if 'VC1' in t or 'VC-1' in t: return 'VC-1'
    if 'MPEG2' in t or 'MPEG-2' in t: return 'MPEG-2'
    if 'AV1' in t: return 'AV1'
    return ''


def audio_codec(text):
    t = text.upper()
    atmos = 'ATMOS' in t
    if 'TRUEHD' in t or 'MLP' in t: return 'Dolby TrueHD' + (' Atmos' if atmos else '')
    if 'DTS:X' in t or 'DTS-X' in t: return 'DTS:X'
    if 'DTS-HD MA' in t or 'DTS-HD MASTER' in t or 'DTSHD-MA' in t: return 'DTS-HD MA'
    if 'DTS-HD HRA' in t or 'DTS-HD HI' in t or 'DTS-HD HIGH' in t: return 'DTS-HD High Res'
    if 'DTS' in t: return 'DTS'
    if 'E-AC3' in t or 'EAC3' in t or 'DD+' in t or 'DIGITAL PLUS' in t: return 'Dolby Digital Plus' + (' Atmos' if atmos else '')
    if 'AC3' in t or 'AC-3' in t or 'DOLBY DIGITAL' in t: return 'Dolby Digital'
    if 'LPCM' in t or 'PCM' in t: return 'PCM'
    if 'FLAC' in t: return 'FLAC'
    if 'AAC' in t: return 'AAC'
    if 'MP2' in t or 'MPEG AUDIO' in t: return 'MPEG audio'
    return ''


LOSSLESS = ('Dolby TrueHD', 'DTS-HD MA', 'DTS:X', 'PCM', 'FLAC')


def disc_formats(streams):
    """What MakeMKV says about one title's streams -> {'video': [...], 'audio': [...], 'subs': n, 'from': 'disc'}."""
    video, audio, subs = [], [], 0
    vtext = ''
    extra_video = []
    for st in streams or []:
        kind = (st.get(1) or '').lower()
        text = ' '.join(str(st.get(k, '')) for k in (2, 5, 6, 7, 30))
        if kind.startswith('video'):
            vtext += ' ' + ' '.join(str(v) for v in st.values())
            if video:
                extra_video.append(st)
                continue
            w, _, h = (st.get(19) or '').partition('x')
            fps = (st.get(21) or '').split(' ')[0]
            video = [x for x in (res_name(w, h), video_codec(text) + (' 10-bit' if 'MAIN10' in text.upper() or '10-BIT' in text.upper() else ''),
                                 '', (fps + ' fps') if fps else '') if x is not None]
        elif kind.startswith('audio'):
            codec = audio_codec(text) or (st.get(6) or st.get(7) or 'Audio')
            try:
                ch = CHANNELS.get(int(st.get(14) or 0), '')
            except Exception:
                ch = ''
            ch = re.sub(r'\(.*?\)', '', st.get(40) or '').strip() or ch
            lang = st.get(4) or LANGS.get((st.get(3) or '').lower(), st.get(3) or '')
            audio.append(' '.join(x for x in (codec, ch) if x) + ((' · ' + lang) if lang else ''))
        elif kind.startswith('sub'):
            subs += 1
    if video:
        u = vtext.upper()
        hdr = []
        # Dolby Vision on an Ultra HD Blu-ray is a second, 1080p HEVC picture layer (the enhancement layer)
        el = video[0] == '4K' and any(video_codec(' '.join(str(st.get(k, '')) for k in (5, 6, 7))) == 'HEVC'
                                      and (st.get(19) or '').startswith('1920x') for st in extra_video)
        # MakeMKV joins the two layers and names them by codec tag: 'MpegH HEVC Main10@L5.1 (dvhe.07.06 BL+MEL+RPU)'
        dv = re.search(r'\bDV(?:HE|H1)\.(\d+)', u)
        if dv: hdr.append('Dolby Vision profile %d' % int(dv.group(1)))
        elif 'DOLBY VISION' in u or 'DOVI' in u or el: hdr.append('Dolby Vision')
        if 'HDR10+' in u: hdr.append('HDR10+')
        elif 'HDR' in u or 'SMPTE 2084' in u or 'PQ' in u.split(): hdr.append('HDR10')
        elif video[0] == '4K' and video[1] == 'HEVC 10-bit':
            hdr.append('HDR10')    # every HDR Ultra HD Blu-ray carries HDR10; the finished file confirms it
        video[2] = ' + '.join(hdr)
        video = [x for x in video if x]
    return {'video': video, 'audio': audio, 'subs': subs, 'from': 'disc'}


def file_formats(path, timeout=40):
    """Exact formats from the start of a ripped file (it can still be growing). None if ffprobe can't tell."""
    exe = shutil.which('ffprobe')
    if not exe or not os.path.exists(path):
        return None
    try:
        out = subprocess.run([exe, '-v', 'error', '-show_streams', '-of', 'json', path],
                             capture_output=True, text=True, timeout=timeout).stdout
        streams = json.loads(out or '{}').get('streams') or []
    except Exception:
        return None
    f = formats_from_probe(streams)
    if f and any('HDR10' in v and 'HDR10+' not in v for v in f['video']):
        try:
            frames = subprocess.run([exe, '-v', 'error', '-select_streams', 'v:0', '-read_intervals', '%+#3', '-show_frames',
                                     '-show_entries', 'frame=side_data_list', '-of', 'json', path],
                                    capture_output=True, text=True, timeout=timeout).stdout
            if frames_have_hdr10plus(frames):
                mark_hdr10plus(f)
        except Exception:
            pass
    return f


def frames_have_hdr10plus(text):
    """HDR10+ is not in the file's header: it rides on the picture frames (SMPTE 2094-40 metadata)."""
    return 'SMPTE2094-40' in text or 'SMPTE 2094-40' in text or 'HDR10+' in text


def mark_hdr10plus(f):
    f['video'] = [v.replace('HDR10', 'HDR10+') if 'HDR10' in v and 'HDR10+' not in v else v for v in f['video']]
    return f


def formats_from_probe(streams):
    video, audio, subs = [], [], 0
    for st in streams:
        kind = st.get('codec_type')
        tags = st.get('tags') or {}
        if kind == 'video' and not video and (st.get('disposition') or {}).get('attached_pic') != 1:
            codec = {'hevc': 'HEVC', 'h264': 'H.264', 'vc1': 'VC-1', 'mpeg2video': 'MPEG-2', 'av1': 'AV1'}.get(st.get('codec_name'), (st.get('codec_name') or '').upper())
            if '10' in (st.get('pix_fmt') or '') or str(st.get('bits_per_raw_sample') or '') == '10':
                codec += ' 10-bit'
            hdr = []
            for sd in st.get('side_data_list') or []:
                if 'DOVI' in (sd.get('side_data_type') or '').upper() or 'dv_profile' in sd:
                    hdr.append('Dolby Vision' + (' profile %s' % sd['dv_profile'] if sd.get('dv_profile') is not None else ''))
            tr = st.get('color_transfer') or ''
            if tr == 'smpte2084': hdr.append('HDR10')
            elif tr == 'arib-std-b67': hdr.append('HLG')
            fps = ''
            try:
                n, _, dnm = (st.get('r_frame_rate') or st.get('avg_frame_rate') or '').partition('/')
                f = float(n) / float(dnm or 1)
                fps = ('%.3f' % f).rstrip('0').rstrip('.') + ' fps' if f > 0 else ''
            except Exception:
                pass
            video = [x for x in (res_name(st.get('width'), st.get('height')), codec, ' + '.join(hdr) or ('SDR' if tr else ''), fps) if x]
        elif kind == 'audio':
            name = st.get('codec_name') or ''
            prof = st.get('profile') or ''
            if name == 'truehd': codec = 'Dolby TrueHD' + (' Atmos' if 'ATMOS' in prof.upper() else '')
            elif name == 'dts': codec = audio_codec(prof) or 'DTS'
            elif name == 'eac3': codec = 'Dolby Digital Plus' + (' Atmos' if 'ATMOS' in prof.upper() else '')
            elif name == 'ac3': codec = 'Dolby Digital'
            elif name.startswith('pcm'): codec = 'PCM'
            else: codec = name.upper()
            ch = CHANNELS.get(st.get('channels') or 0, '%s ch' % st.get('channels') if st.get('channels') else '')
            lang = LANGS.get((tags.get('language') or '').lower(), tags.get('language') or '')
            if lang == 'und': lang = ''
            title = tags.get('title') or ''
            extra = ' (commentary)' if 'COMMENT' in title.upper() else ''
            audio.append(' '.join(x for x in (codec, ch) if x) + ((' · ' + lang) if lang else '') + extra)
        elif kind == 'subtitle':
            subs += 1
    if not video and not audio:
        return None
    return {'video': video, 'audio': audio, 'subs': subs, 'from': 'file'}


def formats_line(f):
    if not f:
        return ''
    a = f.get('audio') or []
    return 'Video: %s | Audio: %s%s' % (', '.join(f.get('video') or []) or 'unknown', a[0] if a else 'none',
                                       (' (+%d more)' % (len(a) - 1)) if len(a) > 1 else '')


def probe_ok(f, disc):
    """A probe of a file still being written can see only part of it: trust it only if it found the picture and
    at least as many audio tracks as the disc lists."""
    if not f or not f.get('video'):
        return False
    want = len((disc or {}).get('audio') or [])
    return len(f.get('audio') or []) >= want


def apply_probe(path, d, tid, disc_f, final=False):
    f = file_formats(path)
    if probe_ok(f, disc_f):
        if S.get('disc') is d:
            d['formats'] = f
        add_event('info', 'Title #%d formats%s: %s' % (tid, ' (finished file)' if final else '', formats_line(f)))
        return True
    job_log_write('[DEBUG] Format check of the %s file was incomplete (%s), keeping the disc info'
                  % ('finished' if final else 'growing', formats_line(f) or 'nothing readable'))
    return False


def start_probe(path, d, tid, disc_f, state):
    """Reads the exact formats from a title's file while it is still being ripped (in the background)."""
    def go():
        state['ok'] = apply_probe(path, d, tid, disc_f)
        state['busy'] = False
    state['busy'] = True
    threading.Thread(target=go, daemon=True, name='probe').start()


def picture_height(title):
    """The height of a title's picture (2160, 1080, 480...) from MakeMKV's stream info, or 0 if unknown."""
    for st in title.get('streams') or []:
        if st.get(1) == 'Video':
            m = re.search(r'x(\d{3,4})', str(st.get(19) or ''))
            return int(m.group(1)) if m else 0
    return 0


def made_of(long_title, episodes):
    """True if a long title can be the 'Play All' of these episodes, not a film that only happens to be about as long
    as them together. The Hunger Games: Catching Fire 4K (146 min) was taken for the Play All of its 136 min of
    1080p extras, so the disc was ripped as a TV show. A real Play All has the same picture size as the episodes
    and is built from their video."""
    h = picture_height(long_title)
    hs = set(picture_height(e) for e in episodes) - {0}
    if h and hs and h not in hs:
        return False                       # a 4K film is never the Play All of 1080p extras
    eps = [e for e in episodes if e.get('segs')]
    if long_title.get('segs') and eps:
        inside = sum(1 for e in eps if all(s in long_title['segs'] for s in e['segs']))
        return inside * 2 >= len(eps)
    return True


# Some TV DVDs (the Pokémon season sets) have no title per episode: the whole disc is one long title and the
# episodes are only chapters of it. Those are ripped as one file and cut into episodes at the chapter marks.
EP_SPLIT_MIN, EP_SPLIT_MAX, EP_SPLIT_TYPICAL = 18 * 60, 32 * 60, 22 * 60


def one_long_title(disc):
    """The long title of a TV season disc whose episodes are only chapters of it, or None."""
    if get_season(disc.get('name')) is None:
        return None
    longs = [x for x in disc['titles'] if x['dur'] >= 2 * EP_SPLIT_MIN and x['chapters'] >= 4]
    return sorted(longs, key=lambda x: (-x['dur'], x['id']))[0] if longs else None


def episode_blocks(disc):
    """Titles of a TV season disc that each hold several episodes, or None. 'Pokemon Orange Islands Disc 2' has three
    videos of 4, 3 and 4 episodes (1:27, 1:05, 1:27): every title is a whole number (2 or more) of episodes of one
    length, and not all the same number, so they are not simply long episodes. A Play All (the sum of the others) is
    left out."""
    if get_season(disc.get('name')) is None:
        return None
    t = [x for x in disc['titles'] if x['dur'] >= 600]
    if len(t) >= 3:
        longest = max(t, key=lambda x: x['dur'])
        rest = sum(x['dur'] for x in t if x is not longest)
        if abs(longest['dur'] - rest) <= 0.03 * rest:
            t = [x for x in t if x is not longest]
    if len(t) < 2 or any(x['dur'] < 2 * EP_SPLIT_MIN or x['chapters'] < 4 for x in t):
        return None
    for unit in range(EP_SPLIT_MIN, EP_SPLIT_MAX + 1, 5):
        ks = [round(x['dur'] / unit) for x in t]
        if all(k >= 2 and abs(x['dur'] - k * unit) <= 0.04 * x['dur'] for k, x in zip(ks, t)) and len(set(ks)) > 1:
            return sorted(t, key=lambda x: x['id'])
    # All the same length ('VIZ_OI_Vol3': four videos of 3 episodes each) looks just like a disc of long episodes,
    # so it only counts when this show's episodes already on the NAS are a whole fraction of that length.
    ep = known_episode_secs(parse_label(disc.get('name') or '')['name'])
    if ep and EP_SPLIT_MIN <= ep <= EP_SPLIT_MAX:
        ks = [round(x['dur'] / ep) for x in t]
        if all(k >= 2 and abs(x['dur'] - k * ep) <= 0.08 * x['dur'] for k, x in zip(ks, t)):
            return sorted(t, key=lambda x: x['id'])
    # A Pokémon season disc never has 45-minute episodes, so equal videos that are each a whole number of 20-24 minute
    # episodes are blocks even when the NAS has no episodes to compare with ('Pokemon Disc 1': three 65-min videos).
    if is_pokemon(parse_label(disc.get('name') or '')['name']):
        for unit in range(20 * 60, 24 * 60 + 1, 5):
            ks = [round(x['dur'] / unit) for x in t]
            if all(k >= 2 and abs(x['dur'] - k * unit) <= 0.04 * x['dur'] for k, x in zip(ks, t)):
                return sorted(t, key=lambda x: x['id'])
    return None


_EP_SECS = {}


def known_episode_secs(show):
    """Typical length in seconds of this show's episodes already in TV Shows (the middle of up to 5 DVD/Blu-ray
    episode files, upscaled copies left out), or None when there are none."""
    if not show:
        return None
    key = fold(show)
    if key in _EP_SECS:
        return _EP_SECS[key]
    out = None
    try:
        folder = find_folder(TV, show)
        if folder:
            files = []
            for root, _dirs, names in os.walk(os.path.join(TV, folder)):
                files += [os.path.join(root, n) for n in names if n.lower().endswith('.mkv') and 'upscale' not in n.lower()
                          and re.search(r'(?i)S\d+E\d+', n)]
            durs = []
            for f in sorted(files)[:5]:
                info = video_info(f, 30)
                if info and info[2]:
                    durs.append(info[2])
            if durs:
                out = sorted(durs)[len(durs) // 2]
    except Exception:
        out = None
    _EP_SECS[key] = out
    return out


def episode_groups(starts, total):
    """Cuts a video into episodes of about the same length at its chapter marks. `starts` are the chapters' start
    times in seconds, `total` the length. Returns the 0-based chapter each episode starts at, or None when no even
    split into episodes of 18-32 minutes fits."""
    m = len(starts)
    if m < 2 or total <= 0:
        return None
    bounds = [float(x) for x in starts] + [float(total)]
    best = None
    inf = float('inf')
    for n in range(max(2, int(total // EP_SPLIT_MAX)), int(total // EP_SPLIT_MIN) + 1):
        if n > m:
            break
        target = total / n
        cost = [[inf] * (m + 1) for _ in range(n + 1)]
        back = [[0] * (m + 1) for _ in range(n + 1)]
        cost[0][0] = 0.0
        for k in range(1, n + 1):
            for j in range(k, m + 1):
                for i in range(k - 1, j):
                    if cost[k - 1][i] == inf:
                        continue
                    c = cost[k - 1][i] + (bounds[j] - bounds[i] - target) ** 2
                    if c < cost[k][j]:
                        cost[k][j], back[k][j] = c, i
        if cost[n][m] == inf:
            continue
        cuts, j = [], m
        for k in range(n, 0, -1):
            j = back[k][j]
            cuts.append(j)
        cuts.reverse()
        edges = cuts + [m]
        durs = [bounds[edges[x + 1]] - bounds[edges[x]] for x in range(n)]
        if min(durs) < EP_SPLIT_MIN or max(durs) > EP_SPLIT_MAX:
            continue
        worst = max(abs(x - target) for x in durs) / target
        if worst > 0.12:
            continue
        score = (round(worst, 2), abs(target - EP_SPLIT_TYPICAL))
        if best is None or score < best[0]:
            best = (score, cuts)
    return best[1] if best else None


def chapter_starts(path, timeout=120):
    """([chapter start times in seconds], length in seconds) of a ripped file, from ffprobe."""
    exe = shutil.which('ffprobe')
    if not exe:
        return [], 0.0
    out = subprocess.run([exe, '-v', 'error', '-show_chapters', '-show_entries', 'format=duration', '-of', 'json', path],
                         capture_output=True, text=True, timeout=timeout).stdout
    j = json.loads(out or '{}')
    starts = [float(c['start_time']) for c in j.get('chapters') or []]
    return starts, float((j.get('format') or {}).get('duration') or 0)


def split_episodes(stage, f, label, status=None):
    """Cuts one ripped title that holds a whole disc of episodes into one file per episode, at the chapter marks
    (mkvmerge, no re-encode). Returns the episode files in order as [{'name', 'dur', 'id'}]."""
    src = os.path.join(stage, f['name'])
    starts, total = chapter_starts(src)
    groups = episode_groups(starts, total or f['dur'])
    if not groups:
        raise RuntimeError("This disc holds its episodes as one long video, and its %d chapter marks don't split into "
                           "episodes of the same length. The video is kept in the work folder." % len(starts))
    if not shutil.which('mkvmerge'):
        raise RuntimeError('mkvmerge is missing, so the episodes on this disc could not be cut apart.')
    tag = '%s_ep%s' % (label, '' if not f.get('id') else '%d' % f['id'])
    base = os.path.join(stage, tag + '.mkv')
    cmd = ['mkvmerge', '-o', base]
    if len(groups) > 1:
        cmd += ['--split', 'chapters:' + ','.join(str(g + 1) for g in groups[1:])]
    cmd.append(src)
    (S if status is None else status)['message'] = 'Cutting the episodes apart'
    rc, out = run_proc(cmd, 3600)
    parts = sorted(x for x in os.listdir(stage) if re.match(re.escape(tag) + r'-\d{3}\.mkv$', x))
    if rc not in (0, 1) or len(parts) != len(groups):
        for x in parts:
            try: os.remove(os.path.join(stage, x))
            except Exception: pass
        raise RuntimeError("Couldn't cut this disc's episodes apart (mkvmerge exit %s): %s" % (rc, (out or '').strip()[-300:]))
    bounds = [starts[g] for g in groups] + [total or f['dur']]
    made = [{'name': x, 'dur': round(bounds[n + 1] - bounds[n], 1), 'id': f['id'] * 100 + n + 1} for n, x in enumerate(parts)]
    size_in = os.path.getsize(src)
    size_out = sum(os.path.getsize(os.path.join(stage, x['name'])) for x in made)
    if size_out < 0.95 * size_in:
        raise RuntimeError('Cutting the episodes apart lost data (%.1f of %.1f GB) - the whole video is kept.' % (size_out / 2**30, size_in / 2**30))
    os.remove(src)
    add_event('ok', "Cut a %d-min video of the disc into %d episodes at its chapter marks (%s)"
              % (round((total or f['dur']) / 60), len(made), ', '.join('%d min' % round(x['dur'] / 60) for x in made)))
    return made


def clip_segs(t):
    """True when a title's segments are Blu-ray clip files (unique on the disc), not DVD cell numbers."""
    return bool(t.get('segs')) and all(re.fullmatch(r'\d{5}', s) for s in t['segs'])


# Some Blu-rays hold several films ('Pokémon Movies 1-3 Collection'): each film is its own title, and one long
# title plays them all back to back. That long one used to be ripped as one 228-minute movie.
MOVIE_SET_MIN = 45 * 60


FILMS_RANGE_RE = re.compile(r'(?i)(?:\bm|\bmovies?\s*|\bfilms?\s*|\bvol(?:umes?|s)?\.?\s*)(\d{1,2})\s*(?:-|–|&|\+|\band\b|\bto\b)\s*m?(\d{1,2})\b')
FILMS_WORDS_RE = re.compile(r'(?i)\b(?:double|triple)[ _-]feature\b|\b(?:[2-6]|two|three|four|five|six)[ _-](?:movies?|films?)\b')


def films_on_label(name):
    """How many films a disc's name says it holds: 'Pokemon Diamond and Pearl M10-11' -> 2, 'Movies 1-3 Collection'
    -> 3, 'Double Feature' -> 0 (several, number unknown). None when the name doesn't say."""
    name = str(name or '').replace('_', ' ')
    m = FILMS_RANGE_RE.search(name)
    if m:
        n = int(m.group(2)) - int(m.group(1)) + 1
        if 2 <= n <= 6:
            return n
    return 0 if FILMS_WORDS_RE.search(name) else None


def movie_set(disc):
    """The films of a disc that holds several, in the order the disc plays them, or None.
    1. Titles of 45 minutes or more whose video is all inside the disc's longest title, share none of it with each
       other, and together make up (almost) all of the longest title (Pokémon Movies 1-3: a title plays all three).
       A single film with two cuts never qualifies: its cuts share their video.
    2. No title plays them all ('Pokemon Diamond and Pearl M10-11': just a 90 and a 96-min film): two long titles
       that share no video look exactly like two cuts of one film stored apart, so they only count as films when the
       disc's name says it holds several ('M10-11', 'Movies 1-3', 'Double Feature')."""
    t = [x for x in disc.get('titles') or [] if x.get('segs')]
    films = play_all_films(t)
    if films:
        return films
    want = films_on_label(disc.get('name'))
    if want is None:
        return None
    longs, used = [], set()
    for x in sorted(t, key=lambda x: (-x['dur'], x['id'])):
        if x['dur'] >= MOVIE_SET_MIN and used.isdisjoint(x['segs']):
            longs.append(x)
            used.update(x['segs'])
    if want:
        longs = longs[:want] if len(longs) >= want else []
    if len(longs) < 2:
        return None
    return sorted(longs, key=lambda x: x['id'])


def title_height(t):
    """The picture height of a title's video from MakeMKV's disc info (1080 for a Blu-ray, 480 for a DVD), 0 if unknown."""
    for st in t.get('streams') or []:
        if str(st.get(1) or st.get('1') or '').lower().startswith('video'):
            m = re.search(r'x(\d+)', str(st.get(19) or st.get('19') or ''))
            return int(m.group(1)) if m else 0
    return 0


def season_label_films(disc):
    """Films on a Blu-ray whose name reads like a TV season's, or None. Disc 10 of VIZ's Pokémon 24-Movie Collection
    calls itself 'POKEMON BLACK AND WHITE DISC 1' (Black & White is a TV season) but holds the two Victini films,
    96 minutes each; they were taken for blocks of four episodes. A Blu-ray (TV seasons here are DVDs) with two or
    more separate titles of an hour or more and nothing episode-length is a movie disc."""
    if get_season(disc.get('name')) is None:
        return None
    t = [x for x in disc.get('titles') or [] if x['dur'] >= 600]
    if not t or not all(title_height(x) >= 720 for x in t):
        return None
    if any(900 <= x['dur'] < 3600 for x in t):
        return None
    films = play_all_films(t)
    if films:
        return films
    longs, used = [], set()
    for x in sorted(t, key=lambda x: (-x['dur'], x['id'])):
        if x['dur'] >= 3600 and used.isdisjoint(x['segs']):
            longs.append(x)
            used.update(x['segs'])
    return sorted(longs, key=lambda x: x['id']) if len(longs) >= 2 else None


def play_all_films(t):
    """Case 1 of movie_set: the films a 'play them all' title is made of, or None."""
    if len(t) < 3:
        return None
    main = max(t, key=lambda x: (x['dur'], -x['id']))
    segs = main['segs']
    if len(segs) < 2:
        return None
    parts = [x for x in t if x is not main and x['dur'] >= MOVIE_SET_MIN and x['dur'] <= 0.75 * main['dur']
             and all(s in segs for s in x['segs'])]
    films, used = [], set()
    for x in sorted(parts, key=lambda x: (-x['dur'], x['id'])):
        if used.isdisjoint(x['segs']):
            films.append(x)
            used.update(x['segs'])
    if len(films) < 2:
        return None
    total = sum(x['dur'] for x in films)
    if not 0.9 * main['dur'] <= total <= 1.02 * main['dur']:
        return None
    return sorted(films, key=lambda x: min(segs.index(s) for s in x['segs']))


# Tom and Jerry: The Golden Era Anthology (1940-1958) is six Blu-rays: discs 1-5 hold the 114 cartoon shorts in the
# order they came out, disc 6 the extras. A short is 6-10 minutes, too short to count as an episode or a movie, so
# a disc used to be ripped as one long 'play all' movie. Now each short is ripped on its own and filed as an episode
# of the TV show 'Tom and Jerry', one season per year, and the extras go in the show's Specials. TMDB has no listing
# for the old shorts, so Rip Station writes the names next to each file (.nfo) for Jellyfin to read.
# The list is Wikipedia's, in release order (Dec 20, 2026).
TOM_AND_JERRY = [
    (1940, ['Puss Gets the Boot']),
    (1941, ['The Midnight Snack', 'The Night Before Christmas']),
    (1942, ['Fraidy Cat', 'Dog Trouble', "Puss n' Toots", 'The Bowling Alley-Cat', 'Fine Feathered Friend']),
    (1943, ["Sufferin' Cats!", 'The Lonesome Mouse', 'The Yankee Doodle Mouse', 'Baby Puss']),
    (1944, ['The Zoot Cat', 'The Million Dollar Cat', 'The Bodyguard', "Puttin' on the Dog", 'Mouse Trouble']),
    (1945, ['The Mouse Comes to Dinner', 'Mouse in Manhattan', 'Tee for Two', 'Flirty Birdy', 'Quiet Please!']),
    (1946, ['Springtime for Thomas', 'The Milky Waif', 'Trap Happy', 'Solid Serenade']),
    (1947, ["Cat Fishin'", 'Part Time Pal', 'The Cat Concerto', 'Dr. Jekyll and Mr. Mouse', 'Salt Water Tabby', 'A Mouse in the House', 'The Invisible Mouse']),
    (1948, ['Kitty Foiled', 'The Truce Hurts', "Old Rockin' Chair Tom", 'Professor Tom', 'Mouse Cleaning']),
    (1949, ['Polka-Dot Puss', 'The Little Orphan', 'Hatch Up Your Troubles', 'Heavenly Puss', 'The Cat and the Mermouse', 'Love That Pup', "Jerry's Diary", 'Tennis Chumps']),
    (1950, ['Little Quacker', 'Saturday Evening Puss', 'Texas Tom', 'Jerry and the Lion', 'Safety Second', 'The Hollywood Bowl', 'The Framed Cat', 'Cue Ball Cat']),
    (1951, ['Casanova Cat', 'Jerry and the Goldfish', "Jerry's Cousin", 'Sleepy-Time Tom', 'His Mouse Friday', 'Slicked-up Pup', 'Nit-Witty Kitty', 'Cat Napping']),
    (1952, ['The Flying Cat', 'The Duck Doctor', 'The Two Mouseketeers', 'Smitten Kitten', 'Triplet Trouble', 'Little Runaway', 'Fit to Be Tied', 'Push-Button Kitty', 'Cruise Cat', 'The Dog House']),
    (1953, ['The Missing Mouse', 'Jerry and Jumbo', 'Johann Mouse', "That's My Pup!", 'Just Ducky', 'Two Little Indians', 'Life with Tom']),
    (1954, ['Puppy Tale', 'Posse Cat', 'Hic-cup Pup', 'Little School Mouse', 'Baby Butch', 'Mice Follies', 'Neapolitan Mouse', 'Downhearted Duckling', 'Pet Peeve', 'Touché, Pussy Cat!']),
    (1955, ['Southbound Duckling', 'Pup on a Picnic', 'Mouse for Sale', 'Designs on Jerry', 'Tom and Chérie', 'Smarty Cat', 'Pecos Pest', "That's My Mommy"]),
    (1956, ['The Flying Sorceress', 'The Egg and Jerry', 'Busy Buddies', 'Muscle Beach Tom', 'Down Beat Bear', 'Blue Cat Blues', 'Barbecue Brawl']),
    (1957, ['Tops with Pops', 'Timid Tabby', "Feedin' the Kiddie", 'Mucho Mouse', "Tom's Photo Finish"]),
    (1958, ['Happy Go Ducky', 'Royal Cat Nap', 'The Vanishing Duck', 'Robin Hoodwinked', 'Tot Watchers']),
]
SHORTS_SHOW = 'Tom and Jerry'
SHORTS_FOLDER = 'Tom and Jerry (1940)'
SHORT_MIN, SHORT_MAX = 4 * 60, 13 * 60          # a cartoon short on these discs
SHORTS_DISC_MIN = 8                             # a disc of shorts holds about 23


def shorts_list():
    """[(year, episode number in that year, title)] for all 114 shorts, in release order."""
    return [(y, n, t) for y, ts in TOM_AND_JERRY for n, t in enumerate(ts, 1)]


def is_shorts_disc_name(name):
    f = fold(name)
    return ('tomandjerry' in f or 'tomjerry' in f or ('goldenera' in f and 'anthology' in f)) and not re.search(r'movie|film', f)


def shorts_filed():
    """How many of the 114 shorts are already in TV Shows (by their place in the list: the next one is this number)."""
    folder = find_folder(TV, SHORTS_SHOW, 1940) or SHORTS_FOLDER
    eps = season_episodes(os.path.join(TV, folder))
    last = 0
    for i, (y, n, _t) in enumerate(shorts_list(), 1):
        if n in eps.get(y, ()):
            last = i
    return last


def specials_filed():
    folder = find_folder(TV, SHORTS_SHOW, 1940) or SHORTS_FOLDER
    return max(season_episodes(os.path.join(TV, folder)).get(0, set()) or {0})


def unique_titles(titles):
    """Leaves out a title that plays exactly the same Blu-ray clips as an earlier one."""
    seen, out = set(), []
    for x in sorted(titles, key=lambda x: x['id']):
        key = tuple(x['segs']) if clip_segs(x) else None
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(x)
    return out


def silent(title):
    """A title with video but no sound track: a menu background or a picture reel, not a cartoon (disc 1's #0)."""
    kinds = [(st.get(1) or '').lower() for st in title.get('streams') or []]
    return bool(kinds) and not any(k.startswith('audio') for k in kinds)


def extras_disc(name):
    """The anthology's disc 6 holds the extras, though 8 of them are as short as a cartoon (Dec 21, 2026).
    Also any disc once all 114 shorts are on the NAS."""
    m = re.search(r'(?:disc|(?:^|[^a-z])d)[\s_-]*(\d+)\s*$', str(name or ''), re.I)
    if m:
        return int(m.group(1)) == 6
    return shorts_filed() >= len(shorts_list())


def shorts_plan(disc):
    """For a Tom and Jerry Golden Era disc: {'type': 'TV show', 'titles': [...], 'shorts': 'shorts' or 'specials'},
    else None. A disc with 8 or more titles of a short's length is a disc of shorts (in the order a 'play all' title
    plays them, else by title number); any other one is the extras disc: every title but the 'play all' ones."""
    if not is_shorts_disc_name(disc.get('name')):
        return None
    t = [x for x in disc['titles'] if x['dur'] >= 120]
    shorts = unique_titles([x for x in t if SHORT_MIN <= x['dur'] <= SHORT_MAX and not silent(x)])
    long_ones = [x for x in t if x['dur'] > SHORT_MAX and len(x['segs']) >= 3]
    if len(shorts) >= SHORTS_DISC_MIN and not extras_disc(disc.get('name')):
        pa = max(long_ones, key=lambda x: x['dur'])['segs'] if long_ones else []
        in_pa = [x for x in shorts if clip_segs(x) and any(s in pa for s in x['segs'])]
        if len(in_pa) >= SHORTS_DISC_MIN:
            shorts = in_pa                      # a short that the 'play all' leaves out is another version of one
        def place(x):
            pos = [pa.index(s) for s in x['segs'] if s in pa] if clip_segs(x) else []
            return (min(pos) if pos else 10**6, x['id'])
        return {'type': 'TV show', 'titles': sorted(shorts, key=place), 'coverage': None, 'shorts': 'shorts'}
    parts = unique_titles([x for x in t if not silent(x)])
    # a title made of the others back to back is a 'play all': its parts are ripped on their own
    extras = [x for x in parts if not (len(parts) >= 3 and x['dur'] > SHORT_MAX and clip_segs(x)
                                       and made_of(x, [y for y in parts if y is not x]))]
    if not extras:
        return None
    return {'type': 'TV show', 'titles': extras, 'coverage': None, 'shorts': 'specials'}


def shorts_names(kind, count, start=None):
    """[(season, episode, title)] for the next `count` titles of a shorts or extras disc."""
    if kind == 'specials':
        first = (specials_filed() if start is None else start) + 1
        return [(0, first + k, 'Special Feature %d' % (first + k)) for k in range(count)]
    first = shorts_filed() if start is None else start
    return shorts_list()[first:first + count]


def nfo_text(tag, fields):
    from xml.sax.saxutils import escape
    body = ''.join('  <%s>%s</%s>\n' % (k, escape(str(v)), k) for k, v in fields if v is not None)
    return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<%s>\n%s  <lockdata>true</lockdata>\n</%s>\n' % (tag, body, tag)


def write_nfo(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    own_like(path, TV)


def file_shorts(stage, meta, files, job):
    """Files a Tom and Jerry disc: 'Tom and Jerry (1940)/Season 1947/Tom and Jerry - S1947E03 - The Cat Concerto.mkv',
    extras in 'Season 00' (Jellyfin's Specials). Each gets an .nfo with its name and the show gets a tvshow.nfo, so Jellyfin shows
    the right names and doesn't look the show up online (where it would find a newer Tom and Jerry series)."""
    kind = meta.get('shorts')
    names = shorts_names(kind, len(files))
    if len(names) < len(files):
        raise RuntimeError('This disc has %d shorts but only %d of the 114 Tom and Jerry shorts are not on the NAS yet. '
                           'Were the discs ripped in order?' % (len(files), len(names)))
    folder = find_folder(TV, SHORTS_SHOW, 1940) or SHORTS_FOLDER
    show_dir = os.path.join(TV, folder)
    make_dirs(show_dir, TV)
    if not os.path.exists(os.path.join(show_dir, 'tvshow.nfo')):
        write_nfo(os.path.join(show_dir, 'tvshow.nfo'), nfo_text('tvshow', [
            ('title', SHORTS_SHOW), ('year', 1940), ('premiered', '1940-02-10'), ('genre', 'Animation'),
            ('studio', 'Metro-Goldwyn-Mayer'),
            ('plot', 'The original Tom and Jerry cartoons by William Hanna and Joseph Barbera, 1940-1958.')]))
    for f, (season, ep, title) in zip(files, names):
        sdir = os.path.join(show_dir, 'Season %02d' % season)
        base = '%s - S%02dE%02d - %s' % (SHORTS_SHOW, season, ep, fs_name(title))
        dest = os.path.join(sdir, base + '.mkv')
        if os.path.exists(dest):
            raise RuntimeError('Already on the NAS: ' + os.path.relpath(dest, TV))
        move_verified(os.path.join(stage, f['name']), dest, TV, job)
        write_nfo(os.path.join(sdir, base + '.nfo'), nfo_text('episodedetails', [
            ('title', title), ('showtitle', SHORTS_SHOW), ('season', season), ('episode', ep),
            ('year', season or None)]))
    if kind == 'specials':
        return '%s: added %d special features' % (SHORTS_SHOW, len(files))
    first, last = shorts_list().index(names[0]) + 1, shorts_list().index(names[len(files) - 1]) + 1
    return '%s: added shorts %d-%d of 114, %s (%d) to %s (%d)' % (
        SHORTS_SHOW, first, last, names[0][2], names[0][0], names[len(files) - 1][2], names[len(files) - 1][0])


def choose_titles(disc, force=None):
    """What to rip. force is what you said the disc is on the page ('movie', 'movies' or 'tv'), else None."""
    if force in ('movie', 'movies'):
        return forced_movie_plan(disc, force)
    if not force:
        plan = shorts_plan(disc)
        if plan:                            # Tom and Jerry: each cartoon short (or extra) on its own
            return plan
    t = disc['titles']
    films = None if force else season_label_films(disc)
    if films:                               # a movie disc whose name reads like a TV season's
        return {'type': 'Movie', 'titles': films, 'coverage': None, 'movies': True}
    blocks = episode_blocks(disc)
    if blocks:                              # videos of several episodes each: rip them all and cut each one up
        return {'type': 'TV show', 'titles': blocks, 'coverage': None, 'split': True}
    ep_like = [x for x in t if 900 <= x['dur'] <= 4200]
    kept = []          # [title, order]
    pa = []
    play_all_t = None
    if ep_like:
        srt = sorted(ep_like, key=lambda x: x['dur'])
        median = srt[(len(srt) - 1) // 2]['dur']
        cands = [x for x in ep_like if 0.5 * median <= x['dur'] <= 1.6 * median]
        # A "Play All" title strings the episodes together. Real episodes share video with it;
        # bonus features don't. Its segment order is also the true episode order.
        pas = sorted([x for x in t if x['dur'] >= 2.5 * median and len(x['segs']) >= 3], key=lambda x: -x['dur'])
        if pas:
            play_all_t = pas[0]
            pa = list(play_all_t['segs'])
            # two-part episodes can be stored as one double-length title; allow those when part of the Play All
            cands = [x for x in ep_like if 0.5 * median <= x['dur'] <= 2.3 * median]
            in_pa = [x for x in cands if any(s in pa for s in x['segs'])]
            if in_pa:
                cands = in_pa
        with_ch = [x for x in cands if x['chapters'] >= 2]      # bonus features usually have no chapters
        if with_ch:
            cands = with_ch

        parent = {c['id']: c['id'] for c in cands}
        def root(x):
            while parent[x] != x:
                x = parent[x]
            return x
        # Pair an episode with its alternate cuts only when one title's segments contain the
        # other's (e.g. intro + episode vs episode) and their lengths are within 2 minutes.
        # Only Blu-ray clip numbers ('00800') name the same video on the whole disc. A DVD's segments are cell
        # numbers counted again in each title set, so 11 Orange Islands episodes all read '1-3' or '1-4' and were
        # taken for 2 episodes with alternate cuts.
        for i in range(len(cands)):
            for j in range(i + 1, len(cands)):
                x, y = cands[i], cands[j]
                if not clip_segs(x) or not clip_segs(y) or abs(x['dur'] - y['dur']) > 120:
                    continue
                x_in_y = all(s in y['segs'] for s in x['segs'])
                y_in_x = all(s in x['segs'] for s in y['segs'])
                if x_in_y or y_in_x:
                    a, b = root(x['id']), root(y['id'])
                    if a != b:
                        parent[b] = a
        groups = collections.OrderedDict()
        for c in cands:
            groups.setdefault(root(c['id']), []).append(c)
        # segments used by only one group identify that episode inside the Play All
        freq = collections.Counter()
        for g in groups.values():
            for s in set(s for c in g for s in c['segs']):
                freq[s] += 1
        for g in groups.values():
            # longest cut (ties within a few seconds: more chapters, more segments, then the lower title number)
            best = sorted(g, key=lambda c: (-round(c['dur'] / 5), -c['chapters'], -len(c['segs']), c['id']))[0]
            order = 100000 + min(c['id'] for c in g)
            if pa:
                pos = sorted(pa.index(s) for c in g for s in c['segs'] if freq[s] == 1 and s in pa)
                if pos:
                    order = pos[0]
            kept.append([best, order])
        kept.sort(key=lambda k: k[1])

        # Safety net: every part of the Play All must be covered by a picked title.
        if pa:
            covered = set(s for k in kept for s in k[0]['segs'])
            for s in pa:
                if s in covered:
                    continue
                fills = sorted([x for x in t if x['id'] != play_all_t['id'] and x['dur'] >= 600 and s in x['segs']],
                               key=lambda x: (-x['chapters'], -x['dur']))
                if fills:
                    kept.append([fills[0], pa.index(s)])
                    covered.update(fills[0]['segs'])
            kept.sort(key=lambda k: k[1])

    total = sum(k[0]['dur'] for k in kept)
    long_ones = [x for x in t if x['dur'] > 4200]
    play_all = [x for x in long_ones if total > 0 and 0.85 * total <= x['dur'] <= 1.1 * total
                and made_of(x, [k[0] for k in kept])]
    if get_season(disc.get('name')) is not None or (len(kept) >= 3 and len(long_ones) == len(play_all)):
        if not kept:
            whole = one_long_title(disc)
            if whole:                       # no title per episode: rip the one long title and cut it up afterwards
                return {'type': 'TV show', 'titles': [whole], 'coverage': None, 'split': True}
            return None
        cov = None
        if play_all_t and play_all_t['dur'] > 0:
            cov = total / play_all_t['dur']
        return {'type': 'TV show', 'titles': [k[0] for k in kept], 'coverage': cov}
    if force == 'tv':
        return None                         # you said it's a TV show, but no episodes could be found
    if not t:
        return None
    main = sorted(t, key=lambda x: -x['dur'])[0]
    if main['dur'] < 3600:
        return None
    films = movie_set(disc)
    if films:                               # several films on one disc: rip each one as its own movie
        return {'type': 'Movie', 'titles': films, 'coverage': None, 'movies': True}
    return one_movie_plan(disc)


def one_movie_plan(disc):
    """The disc as one movie: its longest title, or a cut of it with better sound."""
    t = disc['titles']
    if not t:
        return None
    main = sorted(t, key=lambda x: -x['dur'])[0]
    # Two cuts of the same movie (theatrical / extended): take the one with the best sound; if the sound is the
    # same, the longest one. Fast & Furious 6 has DTS:X only on the theatrical cut, its extended cut is DTS 5.1.
    cuts = [x for x in t if x['dur'] >= 0.75 * main['dur'] and x.get('streams')]
    if len(cuts) > 1:
        best = sorted(cuts, key=lambda x: (-title_sound(x), -round(x['dur'] / 5), x['id']))[0]
        if title_sound(best) > title_sound(main):
            add_event('info', 'Two versions of the movie on the disc: picked the %d-min one (%s) over the %d-min one (%s) '
                              'for its better sound' % (round(best['dur'] / 60), best_audio(best), round(main['dur'] / 60), best_audio(main)))
            main = best
    return {'type': 'Movie', 'titles': [main], 'coverage': None}


def forced_movie_plan(disc, force):
    """You said on the page that the disc is one movie ('movie') or several ('movies')."""
    if force == 'movies':
        t = [x for x in disc.get('titles') or [] if x.get('segs')]
        films = play_all_films(t)
        if not films:
            longs, used = [], set()
            for x in sorted(t, key=lambda x: (-x['dur'], x['id'])):
                if x['dur'] >= MOVIE_SET_MIN and used.isdisjoint(x['segs']):
                    longs.append(x)
                    used.update(x['segs'])
            films = sorted(longs, key=lambda x: x['id']) if len(longs) >= 2 else None
        if films:
            return {'type': 'Movie', 'titles': films, 'coverage': None, 'movies': True}
        add_event('warn', 'You said this disc holds several movies, but it has only one long title - ripping it as one movie')
    return one_movie_plan(disc)


# What you told Rip Station a disc is, when it guessed wrong ('Change what this disc is' on the page), by the
# disc's label: {'POKEMON BLACK AND WHITE DISC 1': {'kind': 'movies'}} or {'...': {'kind': 'tv', 'show': 'Pokemon',
# 'season': 14, 'disc': 1}}. Used every time that disc goes in, until you set it back to automatic.
KINDS_FILE = os.path.join(DATA, 'disc-kinds.json')


def kinds_load():
    try:
        with open(KINDS_FILE, encoding='utf-8') as f:
            k = json.load(f)
        return k if isinstance(k, dict) else {}
    except Exception:
        return {}


def disc_kind(vol):
    k = kinds_load().get(vol or '')
    return k if isinstance(k, dict) and k.get('kind') in ('movie', 'movies', 'tv') else None


def kind_text(k):
    if not k:
        return 'automatic'
    if k['kind'] == 'tv':
        return '%s season %d, disc %d' % (k['show'], k['season'], k['disc'])
    return 'one movie' if k['kind'] == 'movie' else 'several movies'


def set_disc_kind(arg):
    """'set-kind' from the page: {'kind': 'auto'|'movie'|'movies'|'tv', 'show', 'season', 'disc'} for the disc in
    the drive. Saved for that disc, and a rip already going is stopped and started over with it. Returns an error."""
    try:
        a = json.loads(arg) if isinstance(arg, str) else dict(arg or {})
    except Exception:
        return 'That made no sense.'
    vol = S.get('volume')
    if not vol:
        return 'There is no disc in the drive.'
    kind = a.get('kind')
    if kind == 'tv':
        show = re.sub(r'\s+', ' ', str(a.get('show') or '')).strip()
        try:
            season, disc = int(a.get('season')), int(a.get('disc') or 1)
        except Exception:
            return 'Enter the season and disc numbers.'
        if not show or not (0 <= season <= 99) or not (1 <= disc <= 99):
            return 'Enter the show name, the season (0-99) and the disc number (1-99).'
        new = {'kind': 'tv', 'show': show, 'season': season, 'disc': disc}
    elif kind in ('movie', 'movies'):
        new = {'kind': kind}
    elif kind == 'auto':
        new = None
    else:
        return 'Pick what the disc is.'
    k = kinds_load()
    if new:
        k[vol] = new
    else:
        k.pop(vol, None)
    tmp = KINDS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(k, f, indent=1)
    os.replace(tmp, KINDS_FILE)
    add_event('info', "You set '%s' to: %s - reading it again" % (vol, kind_text(new)))
    if S.get('phase') in ('ripping', 'reading', 'deciding'):
        stop_now(False)
    R.force = True                           # read the disc again (also after it was stopped or failed)
    return ''


SOUND_RANK = (('Dolby TrueHD Atmos', 9), ('DTS:X', 9), ('Dolby TrueHD', 8), ('DTS-HD MA', 8), ('PCM', 8), ('FLAC', 8),
              ('Dolby Digital Plus Atmos', 7), ('DTS-HD High Res', 6), ('Dolby Digital Plus', 5), ('DTS', 4), ('Dolby Digital', 3))


def sound_rank(track):
    for name, rank in SOUND_RANK:
        if track.startswith(name):
            return rank
    return 1


def best_audio(title):
    audio = [a for a in disc_formats(title.get('streams'))['audio'] if 'commentary' not in a.lower()]
    return max(audio, key=sound_rank).split(' · ')[0] if audio else 'no sound'


def title_sound(title):
    """How good the best sound track of a title is, from MakeMKV's disc info (higher is better)."""
    audio = disc_formats(title.get('streams'))['audio']
    return max([sound_rank(a) for a in audio if 'commentary' not in a.lower()] or [0])


# ---------------- the disc drive ----------------
CDROMEJECT, CDROM_LOCKDOOR, CDROM_DRIVE_STATUS, CDSL_CURRENT, CDS_DISC_OK = 0x5309, 0x5329, 0x5326, 0x7fffffff, 4
CDROM_DISC_STATUS, CDS_AUDIO, CDS_MIXED = 0x5327, 100, 105


def drive_present():
    return bool(FAKE_DISC) or os.path.exists(DRIVE)


def drive_ready(timeout=120, settle=15):
    """After a failed read the drive keeps recovering for a while, and MakeMKV started too soon says
    'Failed to open disc'. Waits until the drive reports the disc ready again, then a little more."""
    if FAKE_DISC:
        return True
    t0 = time.time()
    while time.time() - t0 < timeout and not R.cancel:
        try:
            fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
            try:
                st = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
            finally:
                os.close(fd)
        except Exception:
            st = -1
        if st == CDS_DISC_OK:
            slept = 0
            while slept < settle and not R.cancel:
                time.sleep(1); slept += 1
                poll_cmds_during_rip()
            return True
        time.sleep(2)
        poll_cmds_during_rip()
    return False


def could_not_open(lines):
    return any('Failed to open disc' in l for l in lines[-12:])


def disc_label_via_makemkv():
    try:
        out = subprocess.run([MAKEMKV, '-r', '--cache=1', 'info', 'disc:9999'], capture_output=True, text=True,
                             errors='replace', timeout=60).stdout
        for line in out.splitlines():
            m = re.match(r'^DRV:\d+,\d+,\d+,\d+,"[^"]*","([^"]*)","([^"]*)"', line)
            if m and m.group(2) == DRIVE and m.group(1):
                return m.group(1)
    except Exception:
        pass
    return ''


def get_disc_id():
    """'LABEL|size' when a readable disc is in the drive, else None."""
    if FAKE_DISC:
        try:
            with open(FAKE_DISC) as f:
                lab = f.read().strip()
            return (lab + '|fake') if lab else None
        except Exception:
            return None
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
    except Exception:
        return None
    try:
        st = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
    except Exception:
        st = -1
    finally:
        os.close(fd)
    if st != CDS_DISC_OK:
        get_disc_id.last = None
        return None
    size = ''
    try:
        with open('/sys/block/%s/size' % os.path.basename(DRIVE)) as f:
            size = f.read().strip()
    except Exception:
        pass
    # The same disc has stayed in since the last look (the tray never opened): answer from memory instead of
    # reading the disc again, so a resting drive can spin down.
    last = get_disc_id.last
    if last and last[0] == size and time.time() - last[2] < 6 * 3600:
        return last[1]
    label = ''
    try:
        raw = subprocess.run(['blkid', DRIVE], capture_output=True, text=True, timeout=20).stdout
        m = re.search(r'\bLABEL="([^"]*)"', raw)
        label = clean_label(m.group(1)) if m else ''
    except Exception:
        pass
    if not label:
        key = 'size:' + size
        if get_disc_id.cache.get('key') != key:
            get_disc_id.cache = {'key': key, 'label': disc_label_via_makemkv()}
        label = get_disc_id.cache.get('label') or 'DISC'
    did = '%s|%s' % (label, size)
    get_disc_id.last = (size, did, time.time())
    return did


get_disc_id.cache = {}
get_disc_id.last = None


def spin_down():
    """Stops the disc motor (SCSI START STOP UNIT). The next read spins it up again by itself."""
    if FAKE_DISC:
        return
    try:
        ok, why = scsi([0x1B, 1, 0, 0, 0, 0])          # immediate, start=0: stop spinning
        add_event('debug', 'Drive spun down to rest' if ok else 'Drive did not spin down: %s' % why)
    except Exception as e:
        add_event('debug', 'Drive did not spin down: %s' % e)


def eject():
    if FAKE_DISC:
        try: os.remove(FAKE_DISC)
        except Exception: pass
        return
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try:
            try: fcntl.ioctl(fd, CDROM_LOCKDOOR, 0)
            except Exception: pass
            fcntl.ioctl(fd, CDROMEJECT, 0)
        finally:
            os.close(fd)
        return
    except Exception:
        pass
    try:
        subprocess.run(['eject', DRIVE], timeout=30)
    except Exception:
        pass


# ---------------- MakeMKV ----------------
KEY_STATE = {'checked': 0, 'note': ''}
MK_ONLINE = os.environ.get('RS_MAKEMKV_ONLINE', '') == '1'
MK_READY = os.path.join(DATA, 'makemkv-ready')     # exists once a disc has been opened in LibreDrive mode
MK_ONLINE_LAST = os.path.join(DATA, 'makemkv-online-read')   # when a disc was last read with MakeMKV online
MK_ONLINE_EVERY = 0                # every disc (fresh key data each time); was 24 h


def online_due(now=None):
    """MakeMKV fetches fresh key data for new 4K discs ('Downloading latest HK') only when it has internet access.
    It was kept offline from Nov 11 on, so its data went stale and The Hunger Games: Catching Fire 4K wouldn't open
    on the NAS while the same drive opened it fine on the PC. Now every disc gets internet access."""
    try:
        last = os.path.getmtime(MK_ONLINE_LAST)
    except OSError:
        return True
    return (now or time.time()) - last >= MK_ONLINE_EVERY


def makemkv_online():
    return 'app_UpdateEnable = "1"' in read_lines(os.path.join(HOME, '.MakeMKV', 'settings.conf'))


def ensure_key(online=False):
    """MakeMKV on Linux needs a key. Use the one given in settings, else the free public beta key (renewed monthly).
    online=True gives MakeMKV internet access for the next read (a disc that wouldn't open is tried again that way)."""
    conf_dir = os.path.join(HOME, '.MakeMKV')
    conf = os.path.join(conf_dir, 'settings.conf')
    os.makedirs(conf_dir, exist_ok=True)
    lines = read_lines(conf)
    cur = ''
    for l in lines:
        m = re.match(r'^app_Key\s*=\s*"([^"]*)"', l)
        if m:
            cur = m.group(1)
    key = MK_KEY
    if not key and not (cur and time.time() - KEY_STATE['checked'] < 12 * 3600):
        KEY_STATE['checked'] = time.time()
        try:
            req = urllib.request.Request('https://forum.makemkv.com/forum/viewtopic.php?f=5&t=1053', headers={'User-Agent': 'Mozilla/5.0'})
            html = urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'replace')
            m = re.search(r'T-[A-Za-z0-9@_]{60,70}', html)
            if m:
                key = m.group(0)
        except Exception as e:
            KEY_STATE['note'] = 'could not fetch the MakeMKV beta key (%s)' % e
            add_event('debug', KEY_STATE['note'])
    changed = False
    if key and key != cur:
        lines = [l for l in lines if not l.startswith('app_Key')]
        lines.append('app_Key = "%s"' % key)
        changed = True
        add_event('debug', 'MakeMKV key updated')
    # MakeMKV's own online lookups (update check, extra key file) once hung for many minutes on the NAS, so it was
    # kept offline. But it needs internet for fresh key data, so every disc now gets it (MK_ONLINE_EVERY = 0).
    # The stuck-read watchdog stops a lookup that hangs.
    due = online or online_due()
    want_online = '1' if (MK_ONLINE or not os.path.exists(MK_READY) or due) else '0'
    have = ''
    for l in lines:
        m = re.match(r'^app_UpdateEnable\s*=\s*"([^"]*)"', l)
        if m:
            have = m.group(1)
    if have != want_online:
        lines = [l for l in lines if not l.startswith('app_UpdateEnable')]
        lines.append('app_UpdateEnable = "%s"' % want_online)
        changed = True
        add_event('debug', 'MakeMKV internet access set to ' + ('on' if want_online == '1' else 'off'))
    if changed:
        with open(conf, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')


# ---------------- talking to the drive directly (SCSI commands through the Linux sg interface) ----------------

SG_IO = 0x2285
SG_DXFER_NONE, SG_DXFER_TO_DEV, SG_DXFER_FROM_DEV = -1, -2, -3


class SgIoHdr(ctypes.Structure):
    _fields_ = [('interface_id', ctypes.c_int), ('dxfer_direction', ctypes.c_int), ('cmd_len', ctypes.c_ubyte),
                ('mx_sb_len', ctypes.c_ubyte), ('iovec_count', ctypes.c_ushort), ('dxfer_len', ctypes.c_uint),
                ('dxferp', ctypes.c_void_p), ('cmdp', ctypes.c_void_p), ('sbp', ctypes.c_void_p),
                ('timeout', ctypes.c_uint), ('flags', ctypes.c_uint), ('pack_id', ctypes.c_int),
                ('usr_ptr', ctypes.c_void_p), ('status', ctypes.c_ubyte), ('masked_status', ctypes.c_ubyte),
                ('msg_status', ctypes.c_ubyte), ('sb_len_wr', ctypes.c_ubyte), ('host_status', ctypes.c_ushort),
                ('driver_status', ctypes.c_ushort), ('resid', ctypes.c_int), ('duration', ctypes.c_uint),
                ('info', ctypes.c_uint)]


def scsi(cdb, data_in=0, data_out=None, timeout_ms=15000, dev=None):
    """Sends one SCSI command to the drive. Returns (ok, data bytes, sense text)."""
    fd = os.open(dev or DRIVE, os.O_RDWR | os.O_NONBLOCK)
    try:
        cdb_buf = (ctypes.c_ubyte * len(cdb)).from_buffer_copy(bytes(cdb))
        sense = (ctypes.c_ubyte * 32)()
        h = SgIoHdr()
        h.interface_id = ord('S')
        if data_out is not None:
            buf = (ctypes.c_ubyte * len(data_out)).from_buffer_copy(bytes(data_out))
            h.dxfer_direction, h.dxfer_len = SG_DXFER_TO_DEV, len(data_out)
        elif data_in:
            buf = (ctypes.c_ubyte * data_in)()
            h.dxfer_direction, h.dxfer_len = SG_DXFER_FROM_DEV, data_in
        else:
            buf = None
            h.dxfer_direction, h.dxfer_len = SG_DXFER_NONE, 0
        h.dxferp = ctypes.cast(buf, ctypes.c_void_p) if buf is not None else None
        h.cmd_len = len(cdb)
        h.cmdp = ctypes.cast(cdb_buf, ctypes.c_void_p)
        h.mx_sb_len = len(sense)
        h.sbp = ctypes.cast(sense, ctypes.c_void_p)
        h.timeout = timeout_ms
        fcntl.ioctl(fd, SG_IO, h)
        ok = h.status == 0 and h.host_status == 0 and (h.driver_status & 0x0f) == 0
        sk = ''
        if h.sb_len_wr >= 14:
            sk = 'sense %x/%02x/%02x' % (sense[2] & 0x0f, sense[12], sense[13])
        data = bytes(buf)[:max(0, h.dxfer_len - h.resid)] if (buf is not None and data_in) else b''
        return ok, data, sk or ('status %d host %d driver %d' % (h.status, h.host_status, h.driver_status) if not ok else '')
    finally:
        os.close(fd)


def drive_identity():
    """Vendor, model, firmware, firmware date and serial number of the drive - the parts of MakeMKV's drive id."""
    out = {}
    try:
        ok, d, _ = scsi([0x12, 0, 0, 0, 96, 0], data_in=96)
        if ok and len(d) >= 36:
            out['vendor'] = d[8:16].decode('ascii', 'replace').strip()
            out['product'] = d[16:32].decode('ascii', 'replace').strip()
            out['rev'] = d[32:36].decode('ascii', 'replace').strip()
            out['extra'] = d[36:56].decode('ascii', 'replace').strip('\x00 ')
        ok, d, _ = scsi([0x12, 1, 0x80, 0, 64, 0], data_in=64)
        if ok and len(d) >= 4:
            out['serial'] = d[4:4 + d[3]].decode('ascii', 'replace').strip()
    except Exception as e:
        out['error'] = str(e)
    return out


def set_streaming(kbps):
    """SET STREAMING - the command Blu-ray drives actually obey for read speed (MakeMKV uses it too).
    kbps None = back to the drive's own default."""
    last_lba = 0xFFFFFFFF
    try:
        ok, d, _ = scsi([0x25] + [0] * 9, data_in=8)
        if ok and len(d) >= 4:
            last_lba = struct.unpack('>I', d[:4])[0]
    except Exception:
        pass
    desc = bytearray(28)
    if kbps:
        struct.pack_into('>IIIIII', desc, 4, 0, last_lba, int(kbps), 1000, int(kbps), 1000)
    else:
        desc[0] = 0x04                                   # RDD: restore the drive's default speeds
        struct.pack_into('>II', desc, 4, 0, last_lba)
    cdb = [0xB6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 28, 0]
    ok, _, why = scsi(cdb, data_out=bytes(desc))
    return ok, why


# ---------------- careful reading (discs the drive struggles with) ----------------
# A player shrugs off a spot it can't read perfectly; a rip needs every byte exact (MakeMKV checks each block against
# the disc's own checksums - "HashCheck" errors). Reading slower is the usual cure. Normal discs rip at full speed;
# when a title fails, the next tries read slowly, and a disc that failed once is read slowly from the start next time.
CAREFUL_FILE = os.path.join(DATA, 'careful-discs.txt')
CAREFUL_SPEEDS = (9, 6)          # MB/s - roughly 2x and 1.3x Blu-ray speed (full speed is about 20-35 MB/s)
CDROM_SELECT_SPEED = 0x5322
SPEED_STATE = {'cur': None, 'orig': {}}


def careful_disc(did):
    return did in set(read_lines(CAREFUL_FILE))


def mark_careful(did):
    if not careful_disc(did):
        append_line(CAREFUL_FILE, did)


def set_read_speed(mbps):
    """Asks for a gentler read speed (mbps in MB/s) or back to full speed (None)."""
    if SPEED_STATE['cur'] == mbps:
        return
    SPEED_STATE['cur'] = mbps
    how = []
    # 1. MakeMKV's own speed control: one speed_<drive id> line per drive in its settings
    conf = os.path.join(HOME, '.MakeMKV', 'settings.conf')
    try:
        lines = read_lines(conf)
        out, changed = [], False
        for l in lines:
            m = re.match(r'^(speed_\S+)\s*=\s*"([^"]*)"', l)
            if m:
                k = m.group(1)
                SPEED_STATE['orig'].setdefault(k, m.group(2))
                v = ('0=%d' % mbps) if mbps else SPEED_STATE['orig'][k]
                nl = '%s = "%s"' % (k, v)
                changed |= nl != l
                out.append(nl)
                how.append('MakeMKV')
            elif l.startswith('io_ErrorRetryCount'):
                changed = True
            else:
                out.append(l)
        if mbps and not any(l.startswith('speed_') for l in out):
            ident = drive_identity()
            add_event('debug', 'Drive identity: %s' % ident)
            parts = [ident.get(k, '') for k in ('vendor', 'product', 'rev', 'extra', 'serial')]
            if ident.get('vendor') and ident.get('product'):
                k = 'speed_' + '_'.join(re.sub(r'\s+', '_', p.strip()) for p in parts if p.strip())
                SPEED_STATE['orig'].setdefault(k, '')
                out.append('%s = "0=%d"' % (k, mbps))
                how.append('MakeMKV (new drive entry)')
        if mbps:
            out.append('io_ErrorRetryCount = "16"')
            changed = True
        if changed:
            os.makedirs(os.path.dirname(conf), exist_ok=True)
            with open(conf, 'w', encoding='utf-8') as f:
                f.write('\n'.join(out) + '\n')
    except Exception as e:
        add_event('debug', 'Could not change MakeMKV read settings: %s' % e)
    # 2. tell the drive directly: SET STREAMING (what Blu-ray drives obey), plus the older CD-ROM speed call
    try:
        ok, why = set_streaming(mbps * 1024 if mbps else None)
        if ok:
            how.append('drive streaming speed')
        else:
            add_event('debug', 'The drive refused SET STREAMING: %s' % why)
    except Exception as e:
        add_event('debug', 'SET STREAMING failed: %s' % e)
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, CDROM_SELECT_SPEED, int(mbps * 1024 / 177) if mbps else 0)
            how.append('drive speed')
        finally:
            os.close(fd)
    except OSError as e:
        add_event('debug', 'The drive did not take a speed setting: %s' % e)
    if mbps:
        add_event('info', 'Reading carefully: about %d MB/s, more retries on a bad spot (%s)' % (mbps, ', '.join(how) or 'retries only'))
    else:
        add_event('debug', 'Read speed back to normal')


class Cancelled(Exception):
    pass


class RipState:
    cancel = False
    eject_after = False
    stuck = False
    quit = False
    force = False
    proc = None
    cur_row = None
    verbose = False
    decision = None
    op = ''
    method = 1          # the method chosen for this disc on the page (1: straight from the disc, 2: from a copy)
    switch = False      # set when the method was switched on the page while a title rips


R = RipState()


class SwitchMethod(Exception):
    pass


class GapRefused(RuntimeError):
    pass





def run_makemkv(args, on_progress=None, minlen=MIN_LEN):
    """Runs makemkvcon in robot mode. Returns (lines, exit code, seconds)."""
    lines = []
    t0 = time.time()
    R.op = ''
    cmd = [MAKEMKV, '-r', '--progress=-same', '--minlength=' + minlen] + args
    job_log_write('[MKV  ] Running: makemkvcon ' + ' '.join(cmd[1:]))
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', bufsize=1)
    R.proc = p
    last = 0.0
    beat = {'t': time.time(), 'stalled': False, 'prog': None, 'prog_t': time.time()}
    prog_limit = PROG_STALL_INFO if args and args[0] == 'info' else PROG_STALL_MKV
    def watchdog():
        while p.poll() is None:
            time.sleep(5)
            if time.time() - beat['t'] > STALL_SECS:
                beat['stalled'] = True
                add_event('warn', 'MakeMKV has been silent for %d minutes - stopping it' % (STALL_SECS // 60))
                try: p.kill()
                except Exception: pass
                return
            if time.time() - beat['prog_t'] > prog_limit:
                beat['stalled'] = True
                add_event('warn', 'The disc read has been stuck at the same point for %s - giving up on it' % fmt_time(prog_limit))
                try: p.kill()
                except Exception: pass
                return
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        for raw in p.stdout:
            beat['t'] = time.time()
            l = raw.rstrip('\r\n')
            m = re.match(r'^PRGV:(\d+),(\d+),(\d+)', l)
            if m:
                if m.group(2) != beat['prog']:
                    beat['prog'], beat['prog_t'] = m.group(2), time.time()
                if on_progress and time.time() - last >= 0.5:
                    last = time.time()
                    mx = max(1.0, float(m.group(3)))
                    on_progress(float(m.group(1)) / mx, float(m.group(2)) / mx, time.time() - t0)
                continue
            mt = re.match(r'^PRGT:\d+,\d+,"(.*)"', l)
            if mt:
                R.op = mt.group(1)                       # what MakeMKV is doing overall: 'Saving to MKV file', ...
                job_log_write('[MKV  ] ' + R.op)
                continue
            if re.match(r'^PRGC:', l):
                continue
            lines.append(l)
            mm = re.match(r'^MSG:\d+,\d+,\d+,"((?:[^"\\]|\\.)*)"', l)
            if mm:
                job_log_write('[MKV  ] ' + mm.group(1))
            if R.verbose:
                mm = re.match(r'^MSG:\d+,\d+,\d+,"((?:[^"\\]|\\.)*)"', l)
                if mm:
                    add_event('debug', 'MakeMKV: ' + mm.group(1))
        p.wait()
    finally:
        R.proc = None
        if p.poll() is None:
            try: p.kill()
            except Exception: pass
    job_log_write('[MKV  ] MakeMKV finished (exit code %s) after %s' % (p.returncode, fmt_time(time.time() - t0)))
    try:
        with open(os.path.join(DATA, 'last-makemkv-%s.txt' % args[0]), 'w', encoding='utf-8') as f:
            f.write(' '.join(cmd) + '\n' + '\n'.join(lines) + '\n[exit %s]\n' % p.returncode)
    except Exception:
        pass
    if beat['stalled']:
        lines.append('MSG:0,0,0,"The drive got stuck reading this disc","x"')
        R.stuck = True
    if args and args[0] == 'info' and any('Using LibreDrive mode' in l for l in lines) and makemkv_online():
        try:                                 # a disc was read with internet access: the daily refresh is done
            with open(MK_ONLINE_LAST, 'w') as f:
                f.write(now_str())
        except Exception:
            pass
    if any('Using LibreDrive mode' in l for l in lines) and not os.path.exists(MK_READY):
        try:
            with open(MK_READY, 'w') as f:
                f.write(now_str())
        except Exception:
            pass
    return lines, p.returncode, time.time() - t0


def run_proc(cmd, timeout, text=True):
    """Runs a helper command that the Stop button can kill. Returns (exit code, output); (None, '') on timeout/stop."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=text, errors='replace' if text else None)
    except Exception as e:
        return None, str(e)
    R.proc = p
    t0 = time.time()
    try:
        while p.poll() is None:
            if R.cancel or time.time() - t0 > timeout:
                try: p.kill()
                except Exception: pass
                try: p.wait(timeout=5)
                except Exception: pass
                return None, ''
            time.sleep(0.2)
        out = p.stdout.read() if p.stdout else ''
        return p.returncode, out
    finally:
        if R.proc is p:
            R.proc = None


def kill_makemkv():
    p = R.proc
    if p and p.poll() is None:
        try: p.kill()
        except Exception: pass


def last_messages(lines, n=4):
    out = []
    for l in lines:
        m = re.match(r'^MSG:\d+,\d+,\d+,"((?:[^"\\]|\\.)*)"', l)
        if m:
            out.append(m.group(1))
    return out[-n:]


# ---------------- posters & episode names ----------------
def wiki_poster(name, hint):
    try:
        q = urllib.parse.quote('%s %s' % (name, hint))
        r = http_json('https://en.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch=%s&gsrlimit=4'
                      '&prop=pageimages&piprop=thumbnail&pithumbsize=600&pilicense=any&format=json' % q, timeout=12)
        pages = sorted((r.get('query', {}).get('pages', {}) or {}).values(), key=lambda p: p.get('index', 99))
        for pg in pages:
            src = (pg.get('thumbnail') or {}).get('source')
            if src:
                return src
        add_event('debug', 'Wikipedia had no picture for "%s %s" (%d results)' % (name, hint, len(pages)))
    except Exception as e:
        add_event('debug', 'Wikipedia lookup failed for "%s": %s' % (name, e))
    return None


ON_DISC_DAYS = 45      # a film that came out in cinemas less than this long ago can't be on a Blu-ray yet


def result_date(x):
    """A search result's release date as a date, or None."""
    import datetime
    try:
        return datetime.date(*[int(v) for v in str(x.get('PremiereDate') or '')[:10].split('-')])
    except Exception:
        return None


def on_disc_yet(x, today=None):
    """False for a film that isn't out yet, or came out so recently that no disc of it exists."""
    import datetime
    today = today or datetime.date.today()
    d = result_date(x)
    if d:
        return (today - d).days >= ON_DISC_DAYS
    y = x.get('ProductionYear')
    return not y or int(y) < today.year


def pick_result(results, name, year=None, today=None):
    """The film search result that is this disc's film. Search sites put the newest, most popular film first,
    so 'The Hunger Games' used to come back as 'The Hunger Games: Sunrise on the Reaping', still in cinemas.
    Now: only films old enough to be on disc; the same title wins over one that only starts the same;
    the right year wins when the year is known."""
    ok = [x for x in (results or []) if isinstance(x, dict) and on_disc_yet(x, today)]
    want = _title_key(name)
    same = [x for x in ok if _title_key(x.get('Name')) == want]
    if year:
        for x in same + ok:
            if x.get('ProductionYear') == int(year):
                return x
    if same:
        return same[0]
    return ok[0] if ok else None


def jf_movie_search(name, year=None, timeout=20):
    """Jellyfin's own film search (TMDB behind it). [] when Jellyfin isn't connected."""
    tok = jf_conf().get('token')
    if not tok:
        return []
    info = {'Name': name}
    if year:
        info['Year'] = int(year)
    r = jf_req('/Items/RemoteSearch/Movie', 'POST', {'SearchInfo': info}, token=tok, timeout=timeout)
    return r if isinstance(r, list) else []


def jf_remote_poster(name):
    """A large poster through Jellyfin's own film search (Wikipedia only has small ones). None if not connected."""
    try:
        look, yr = split_year(paren_edition(name)[0])
        x = pick_result(jf_movie_search(look, yr), look, yr)
        if x and x.get('ImageUrl'):
            add_event('debug', 'Poster: matched "%s" to %s (%s)' % (name, x.get('Name'), x.get('ProductionYear') or '?'))
            return x['ImageUrl'].replace('/t/p/original/', '/t/p/w780/')
    except Exception as e:
        add_event('debug', 'Jellyfin poster search failed for "%s": %s' % (name, e))
    return None


def tv_poster_url(name, season=None):
    """TVmaze picture for a show: that season's own poster when the disc is a season set and TVmaze has one,
    else the show's poster."""
    r = http_json('https://api.tvmaze.com/singlesearch/shows?q=' + urllib.parse.quote(name))
    if season is not None and r.get('id'):
        try:
            for x in http_json('https://api.tvmaze.com/shows/%d/seasons' % int(r['id'])) or []:
                img = x.get('image') or {}
                if x.get('number') == season and (img.get('original') or img.get('medium')):
                    add_event('debug', 'Poster: season %d of %s (%s)' % (season, r.get('name') or name, x.get('name') or '?'))
                    return img.get('original') or img.get('medium')
        except Exception as e:
            add_event('debug', 'Season poster lookup failed for %s season %s: %s' % (name, season, e))
    img = r.get('image') or {}
    return img.get('original') or img.get('medium')


def pokemon_disc_poster(season):
    """A Pokémon season disc shows that season set's DVD cover (the one in Library > TV Shows), kept as
    data/posters/pokemon-season-NN.jpg. None when the cover can't be had."""
    try:
        found = season_cover_file(int(season))
    except Exception:
        found = None
    if not found:
        return None
    leaf = 'pokemon-season-%02d.jpg' % int(season)
    try:
        shutil.copyfile(found[0], os.path.join(POSTERS, leaf))
        return leaf
    except Exception as e:
        add_event('debug', 'Could not keep the Pokémon season %s cover as a poster: %s' % (season, e))
        return None


def get_poster(name, kind, label, season=None):
    if kind == 'TV show' and norm(name) == 'pokemon' and season is not None:
        leaf = pokemon_disc_poster(season)
        if leaf:
            return leaf
    # A TV season disc is kept under its show and season, so a picture found while the disc was
    # still taken for a movie (a "Black & White V2" movie poster) is not shown for it.
    key = '%s season %s' % (name, season) if kind == 'TV show' and name and season is not None else label
    leaf = safe_name(key) + '.jpg'
    path = os.path.join(POSTERS, leaf)
    if os.path.exists(path):
        return leaf
    if not name:
        return None
    url = None
    if kind == 'TV show':
        try:
            url = tv_poster_url(name, season)
        except Exception:
            pass
        if not url:
            url = wiki_poster(name, 'TV series')
    else:
        url = jf_remote_poster(name) or wiki_poster(name, 'film')
    if not url:
        add_event('debug', 'No poster found for ' + name)
        return None
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        data = urllib.request.urlopen(req, timeout=20).read()
        if len(data) > 1000:
            with open(path, 'wb') as f:
                f.write(data)
            add_event('debug', 'Poster saved for ' + name)
            return leaf
    except Exception as e:
        add_event('debug', 'Poster download failed for %s: %s' % (name, e))
    return None


def _title_key(s):
    s = (s or '').lower().replace('&', ' and ')
    s = re.sub(r'^\s*the\s+', '', s)
    return re.sub(r'[^a-z0-9]', '', s)


def wiki_runtimes(titles):
    """{Wikipedia page title: running time in minutes}, read from the films' infoboxes."""
    out = {}
    if not titles:
        return out
    try:
        r = http_json('https://en.wikipedia.org/w/api.php?action=query&prop=revisions&rvprop=content&rvslots=main'
                      '&rvsection=0&formatversion=2&format=json&titles=%s' % urllib.parse.quote('|'.join(titles)), timeout=12)
        for pg in (r.get('query') or {}).get('pages') or []:
            rev = (pg.get('revisions') or [{}])[0]
            text = ((rev.get('slots') or {}).get('main') or {}).get('content') or rev.get('content') or ''
            m = re.search(r'\|\s*(?:runtime|running[ _]time)\s*=\s*([^\n]*)', text, re.I)
            mm = m and re.search(r'(\d{2,3})(?:\s|&nbsp;|\{\{nbsp\}\})*min', m.group(1), re.I)
            if mm:
                out[pg.get('title')] = int(mm.group(1))
    except Exception as e:
        add_event('debug', 'Running-time lookup failed: %s' % e)
    return out


def pick_by_runtime(cands, dur_secs, runtimes):
    """The (title, year) whose Wikipedia running time is closest to the ripped film's length, or None."""
    if not dur_secs:
        return None
    mins = dur_secs / 60.0
    scored = sorted((abs(runtimes[t] - mins), t, y) for t, y in cands if t in runtimes)
    if not scored:
        return None
    best = scored[0]
    # The film itself is never much shorter than its theatrical cut; extended cuts run longer.
    if runtimes[best[1]] > mins + 15:
        return None
    return best[1], best[2]


def movie_year(name, dur_secs=None):
    """The release year of a film, looked up on Wikipedia. None when the match isn't clear.
    Films not out yet are skipped. When the same title exists from different years (a remake),
    the one whose running time matches the ripped film (dur_secs) wins."""
    if not name:
        return None
    if os.environ.get('RS_FAKE_YEAR'):
        return int(os.environ['RS_FAKE_YEAR'])
    try:
        q = urllib.parse.quote('%s film' % name)
        r = http_json('https://en.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch=%s&gsrlimit=20'
                      '&prop=description&format=json' % q, timeout=12)
        pages = sorted((r.get('query', {}).get('pages', {}) or {}).values(), key=lambda p: p.get('index', 99))
        want = _title_key(name)
        this_year = time.localtime().tm_year
        cands = []                                   # (page title, year), best search match first
        for pg in pages:
            title = pg.get('title') or ''
            base = re.sub(r'\s*\([^)]*\)\s*$', '', title)
            if _title_key(base) != want:
                continue
            desc = pg.get('description') or ''
            year = None
            m = re.search(r'\((\d{4})(?: [^)]*)? film\)$', title)
            if m:
                year = int(m.group(1))
            else:
                m = re.search(r'\b(19\d{2}|20\d{2})\b[^.]*\bfilm\b', desc)
                if m and 'film' in desc.lower():
                    year = int(m.group(1))
            if not year:
                continue
            if year > this_year or re.match(r'(?i)\s*(upcoming|unreleased|planned)\b', desc):
                add_event('debug', 'Skipped "%s" - not released yet' % title)
                continue
            if year not in [y for _, y in cands]:
                cands.append((title, year))
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0][1]
        picked = pick_by_runtime(cands, dur_secs, wiki_runtimes([t for t, _ in cands]))
        if picked:
            add_event('debug', '"%s" exists from %s - picked %d by running time (%d min ripped)'
                      % (name, ', '.join(str(y) for _, y in cands), picked[1], round((dur_secs or 0) / 60)))
            return picked[1]
        add_event('warn', '"%s" exists from %s - running time didn\'t settle it, using %d. Check the year in Jellyfin.'
                  % (name, ', '.join(str(y) for _, y in cands), cands[0][1]))
        return cands[0][1]
    except Exception as e:
        add_event('debug', 'Year lookup failed for "%s": %s' % (name, e))
    return None


# ---------------- "Not this movie?": you pick the film a disc holds ----------------
# The page searches for films (Jellyfin's film search, or Wikipedia when Jellyfin isn't connected) and you pick one.
# The pick names the folder and file ('Name (Year)'), sets the year and the poster, and is remembered for the disc's
# label, so the same disc ripped again is recognized the same way.
PICKS_FILE = os.path.join(DATA, 'movie-picks.json')
PICK_HOSTS = ('image.tmdb.org', 'upload.wikimedia.org')


def title_name(s):
    """A film's title as a folder name: 'The Hunger Games: Mockingjay – Part 1' -> 'The Hunger Games - Mockingjay - Part 1'."""
    s = (s or '').replace('–', '-').replace('—', '-').replace('’', "'")
    s = re.sub(r'\s*:\s*', ' - ', s)
    s = re.sub(r'(?<=\w)/(?=\w)', ' ', s)                       # 'Face/Off' -> 'Face Off', not 'FaceOff'
    s = re.sub(r'[\\/*?"<>|\x00-\x1f]', '', s)
    return re.sub(r'\s+', ' ', s).strip(' -.')


def id_tag(pick):
    """' [tmdbid-754]' for a film you picked on the page, so Jellyfin can't match it to a look-alike title. '' otherwise."""
    t = re.sub(r'\D', '', str((pick or {}).get('tmdb') or ''))[:12]
    return ' [tmdbid-%s]' % t if t and pick.get('name') else ''


def picks_load():
    try:
        with open(PICKS_FILE, encoding='utf-8') as f:
            p = json.load(f)
        return p if isinstance(p, dict) else {}
    except Exception:
        return {}


def picks_remember(label, pick):
    p = picks_load()
    p[label] = pick
    tmp = PICKS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(p, f, indent=1)
    os.replace(tmp, PICKS_FILE)


def film_key(label, n):
    """Where the pick for film n of a disc that holds several is remembered."""
    return '%s #%d' % (label, n)


def film_label(n, pick):
    """How film n of a several-film disc is shown in its row on the page."""
    if pick and pick.get('name'):
        return pick['name'] + (' (%d)' % pick['year'] if pick.get('year') else '')
    return 'Movie %d' % n


def saved_pick(label):
    """The film you picked for this disc label before, if any (its poster only if the file is still there)."""
    p = picks_load().get(label)
    if not isinstance(p, dict) or not p.get('name'):
        return None
    p = dict(p)
    if p.get('poster') and not os.path.isfile(os.path.join(POSTERS, p['poster'])):
        p['poster'] = None
    return p


def _wiki_film_search(q, year=None):
    r = http_json('https://en.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch=%s&gsrlimit=15'
                  '&prop=description|pageimages&piprop=thumbnail&pithumbsize=500&pilicense=any&format=json'
                  % urllib.parse.quote('%s %s film' % (q, year or '')), timeout=12)
    out = []
    for pg in sorted((r.get('query', {}).get('pages', {}) or {}).values(), key=lambda p: p.get('index', 99)):
        title, desc = pg.get('title') or '', pg.get('description') or ''
        m = re.search(r'\((\d{4})(?: [^)]*)? film\)$', title) or re.search(r'\b(19\d{2}|20\d{2})\b[^.]*\bfilm\b', desc)
        if not m or 'film' not in (title + ' ' + desc).lower():
            continue
        if re.search(r'(?i)\b(series|soundtrack|novel|franchise|character|actor|actress|director)\b', desc) and 'film' not in title:
            continue
        img = (pg.get('thumbnail') or {}).get('source')
        out.append({'name': re.sub(r'\s*\([^)]*\)\s*$', '', title), 'year': int(m.group(1)), 'poster': img, 'big': img,
                    'tmdb': '', 'about': desc[:220], 'soon': int(m.group(1)) > time.localtime().tm_year})
    return out


def movie_search(q):
    """Films matching what you typed, for the 'Not this movie?' list: [{name, year, poster, big, tmdb, about, soon}]."""
    q = re.sub(r'\s+', ' ', (q or '').replace('_', ' ')).strip()[:120]
    if not q:
        return {'results': [], 'source': ''}
    look, yr = split_year(q)
    m = re.match(r'^(.*\S)\s+((?:19|20)\d{2})$', look)         # 'The Hunger Games 2012' works too
    if not yr and m:
        look, yr = m.group(1), int(m.group(2))
    out, source = [], ''
    try:
        found = jf_movie_search(look, yr)
        if yr and not found:
            found = jf_movie_search(look)
        for x in found[:16]:
            url = x.get('ImageUrl') or ''
            out.append({'name': x.get('Name') or '', 'year': x.get('ProductionYear'),
                        'poster': url.replace('/t/p/original/', '/t/p/w185/') or None,
                        'big': url.replace('/t/p/original/', '/t/p/w780/') or None,
                        'tmdb': str((x.get('ProviderIds') or {}).get('Tmdb') or ''),
                        'about': re.sub(r'\s+', ' ', x.get('Overview') or '')[:220], 'soon': not on_disc_yet(x)})
        source = 'jellyfin' if jf_conf().get('token') else ''
    except Exception as e:
        add_event('debug', 'Jellyfin film search failed for "%s": %s' % (q, e))
    if not out:
        try:
            out, source = _wiki_film_search(look, yr), 'wikipedia'
        except Exception as e:
            add_event('debug', 'Wikipedia film search failed for "%s": %s' % (q, e))
    out.sort(key=lambda x: bool(x.get('soon')))                 # films not on disc yet go to the bottom
    return {'results': [x for x in out if x['name']], 'source': source}


def pick_poster(url, label, tag):
    """Saves the poster of the film you picked under a new file name (the page caches posters by name)."""
    try:
        u = urllib.parse.urlparse(url or '')
        if u.scheme != 'https' or u.hostname not in PICK_HOSTS:
            return None
        leaf = '%s ~%s.jpg' % (safe_name(label), safe_name(str(tag))[:40])
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        data = urllib.request.urlopen(req, timeout=20).read()
        if len(data) > 1000:
            with open(os.path.join(POSTERS, leaf), 'wb') as f:
                f.write(data)
            return leaf
    except Exception as e:
        add_event('debug', 'Poster download failed for your pick: %s' % e)
    return None


def set_pick(arg):
    """'set-movie' from the page: {target: 'disc' or a work-folder id, name, year, poster, tmdb}. Returns an error text or ''."""
    try:
        a = json.loads(arg or '{}')
    except Exception:
        return 'That pick could not be read.'
    name = title_name(str(a.get('name') or ''))[:150]
    if not name or not re.search(r'[A-Za-z0-9]', name):
        return 'Type the name of the movie.'
    try:
        year = int(a.get('year') or 0) or None
    except Exception:
        year = None
    if year and not 1888 <= year <= time.localtime().tm_year + 1:
        year = None
    pick = {'name': name, 'year': year, 'tmdb': re.sub(r'\D', '', str(a.get('tmdb') or ''))[:12], 'poster': None, 'by': 'you'}
    shown = name + (' (%d)' % year if year else '')
    target = str(a.get('target') or 'disc')
    try:
        part = int(a.get('part') or 0)            # film n of a disc that holds several
    except Exception:
        part = 0

    if target == 'disc':
        d = S.get('disc')
        if not d or S.get('phase') not in ('reading', 'deciding', 'ripping'):
            return 'There is no disc being ripped right now.'
        if d.get('kind') and d['kind'] != 'Movie':
            return 'Only movie discs can be changed this way.'
        label = d.get('label') or d.get('name') or 'disc'
        if d.get('films') or part:
            films = d.get('films') or []
            if not 1 <= part <= len(films):
                return 'That movie is not on this disc.'
            pick['poster'] = pick_poster(a.get('poster'), film_key(label, part), pick['tmdb'] or '%s %s' % (name, year or ''))
            films[part - 1]['pick'] = pick
            rows = d.get('titles') or []
            if part <= len(rows):
                rows[part - 1]['label'] = film_label(part, pick)
            picks_remember(film_key(label, part), pick)
            add_event('ok', 'Movie %d on this disc is now %s - your pick.' % (part, shown))
            return ''
        pick['poster'] = pick_poster(a.get('poster'), label, pick['tmdb'] or '%s %s' % (name, year or ''))
        d['pick'] = pick
        if pick['poster']:
            d['poster'] = pick['poster']
        picks_remember(label, pick)
        add_event('ok', "This disc is now %s - your pick. It will be filed under that name." % shown)
        return ''

    stage = next((s for s in stage_dirs() if os.path.basename(s) == os.path.basename(target)), None)
    meta = read_job(stage) if stage else None
    if not meta:
        return 'That disc is no longer waiting to be filed.'
    if meta.get('mode') or meta.get('kind') != 'Movie':
        return 'Only movie discs can be changed this way.'
    if C.get('job') and (C['job'].get('stage') == stage):
        return 'That disc is being filed right now.'
    if 'films' in meta:
        n = len(meta.get('files') or [])
        if not 1 <= part <= n:
            return 'Pick which movie on the disc this is.'
        pick['poster'] = pick_poster(a.get('poster'), film_key(meta['label'], part), pick['tmdb'] or '%s %s' % (name, year or ''))
        meta['films'][str(part)] = pick
        meta.pop('error', None)
        _save_job(stage, meta)
        picks_remember(film_key(meta['label'], part), pick)
        add_event('ok', "Movie %d of '%s' is now %s - your pick." % (part, meta['label'], shown), 'copy')
        if len(meta['films']) >= n and stage not in set(SORT_Q.queue):
            add_event('info', "Every movie of '%s' is picked - filing them" % meta['label'], 'copy')
            SORT_Q.put(stage)
        return ''
    pick['poster'] = pick_poster(a.get('poster'), meta['label'], pick['tmdb'] or '%s %s' % (name, year or ''))
    meta['pick'] = pick
    meta['name'] = name
    if year:
        meta['year'] = year
    else:
        meta.pop('year', None)
    if pick['poster']:
        meta['poster'] = pick['poster']
    meta.pop('error', None)
    _save_job(stage, meta)
    picks_remember(meta['label'], pick)
    pend = two_load()
    if pend and pend.get('stage') == stage:
        pend.update(pick=pick, name=name, year=year)
        two_save(pend)
    add_event('ok', "'%s' is now %s - your pick." % (meta['label'], shown), 'copy')
    if not meta.get('held') and stage not in set(SORT_Q.queue):
        add_event('info', "Filing '%s' again with the new name" % meta['label'], 'copy')
        SORT_Q.put(stage)
    return ''


def get_episode_names(show):
    out = {}
    if not show:
        return out
    try:
        r = http_json('https://api.tvmaze.com/singlesearch/shows?q=%s&embed=episodes' % urllib.parse.quote(show))
        for e in (r.get('_embedded') or {}).get('episodes') or []:
            if e.get('number'):
                out['%d|%d' % (int(e['season']), int(e['number']))] = str(e.get('name') or '')
    except Exception:
        pass
    return out


# ---------------- where things are on the NAS ----------------
def season_dir_state(show_name, season):
    """(show folder name or None, highest episode number already in that season)."""
    folder = find_folder(TV, show_name)
    max_ep = 0
    if folder:
        sd = os.path.join(TV, folder, 'Season %02d' % season)
        if os.path.isdir(sd):
            for f in os.listdir(sd):
                if not f.lower().endswith('.mkv'):
                    continue
                m = re.search(r'(?i)S\d+E(\d+)(?:-E?(\d+))?', f)
                if m:
                    max_ep = max(max_ep, int(m.group(2) or m.group(1)))
    return folder, max_ep



# VIZ's Indigo League set (season 1, 9 discs, 78 episodes) leaves out 18, 35, 38 and 65 and puts 52-57 out of order, so
# its discs can't be numbered by counting on from the last episode on the NAS. Episode numbers are TVmaze's (= Jellyfin's).
# Disc 7 is labelled 'Pokemon Disc 8' (Dec 12, 2026), so a disc is matched by its episode count, not only its label.
POKEMON_DISC_EPISODES = {1: {
    1: list(range(1, 10)), 2: list(range(10, 18)) + [19], 3: list(range(20, 28)), 4: list(range(28, 35)) + [36, 37],
    5: list(range(39, 48)), 6: [48, 49, 50, 51, 54, 55, 56, 57], 7: [52, 53] + list(range(58, 65)),
    8: list(range(66, 74)), 9: list(range(74, 83))}}


def season_eps_on_nas(show_name, season):
    """Episode numbers already in that season's folder on the NAS."""
    folder = find_folder(TV, show_name)
    have = set()
    if folder:
        sd = os.path.join(TV, folder, 'Season %02d' % season)
        if os.path.isdir(sd):
            for f in os.listdir(sd):
                m = re.search(r'(?i)S\d+E(\d+)(?:-E?(\d+))?', f) if f.lower().endswith('.mkv') else None
                if m:
                    have.update(range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1))
    return have


def set_disc_episodes(show_name, season, disc, count, have=None):
    """(disc number, [episode numbers]) for a season set whose discs aren't in plain episode order, or None.
    The labelled disc if it holds `count` episodes none of which are on the NAS yet, else the first such disc."""
    sets = POKEMON_DISC_EPISODES.get(season) if is_pokemon(show_name) else None
    if not sets:
        return None
    if have is None:
        have = season_eps_on_nas(show_name, season)
    free = [n for n in sorted(sets) if len(sets[n]) == count and not have & set(sets[n])]
    if disc in free:
        return disc, sets[disc]
    return (free[0], sets[free[0]]) if free else None

def episode_parts(durs):
    """How many episodes each title holds (multi-part titles are 2x, 3x, 4x the shortest one)."""
    base = min(durs) if durs else 0
    out = []
    for du in durs:
        n = 1
        if len(durs) >= 2 and base >= 600:
            n = int(max(1, round(du / base)))
        out.append(n)
    return out


def share_for(kind):
    if kind in HOME_KINDS:
        return HOMEV
    return TV if kind == 'TV show' else MOVIES


SHARE_NAMES = {MOVIES: 'Movies', TV: 'TV Shows', HOMEV: 'Home Stuff'}


def stage_path(kind, label):
    return os.path.join(share_for(kind), STAGE_DIR, label)


# ---------------- state shown in the window ----------------
S = {'role': 'rip', 'phase': 'starting', 'auto': True, 'drive': DRIVE, 'volume': None, 'idle': None, 'message': '',
     'disc': None, 'decision': None, 'error': None, 'discsDone': 0, 'beat': ''}
C = {'role': 'copy', 'phase': 'idle', 'job': None, 'queue': [], 'review': [], 'leftovers': [],
     'nas': {'movies': None, 'tv': None, 'home': None}, 'error': None, 'beat': ''}
WORKERS = {'rip': {'alive': False, 'crash': ''}, 'copy': {'alive': False, 'crash': ''}}
EP = {'ctx': None, 'last': 0.0}


def ep_list_text(eps):
    """'52-53, 58-64' for [52, 53, 58, ..., 64]."""
    runs = []
    for e in sorted(eps):
        if runs and e == runs[-1][1] + 1:
            runs[-1][1] = e
        else:
            runs.append([e, e])
    return ', '.join('%d-%d' % (a, b) if b > a else '%d' % a for a, b in runs)


def set_episodes():
    """Works out which episodes the titles on this disc are: continue after the last episode on the NAS."""
    ctx = EP['ctx']
    d = S.get('disc')
    if not ctx or not d:
        return
    try:
        start = None
        if is_pokemon(ctx['show']) and ctx['season'] in POKEMON_DISC_EPISODES and not (SORT_Q.qsize() or C.get('job')):
            got = set_disc_episodes(ctx['show'], ctx['season'], ctx['disc'], sum(ctx['parts']))
            if got:
                eps = list(got[1])
                for row, n in zip(ctx['rows'], ctx['parts']):
                    mine, eps = eps[:n], eps[n:]
                    names = [x for x in (ctx['names'].get('%d|%d' % (ctx['season'], e)) for e in mine) if x]
                    row['ep'] = ', '.join(('S%02dE%02d' % (ctx['season'], e)) if k == 0 else 'E%02d' % e for k, e in enumerate(mine))
                    row['epName'] = ' / '.join(names)
                d['epRange'] = 'Episodes %s' % ep_list_text(got[1])
                d['discNo'] = got[0]                      # the page shows 'season 1, disc 7' even if the label says 8
                d['epNote'] = ('This is disc %d of the set (its label says disc %s).' % (got[0], ctx['disc'])) if got[0] != ctx['disc'] else ''
                add_event('info', 'This disc holds season %d %s' % (ctx['season'], d['epRange'].lower()))
                EP['ctx'] = None
                return
        if ctx['disc'] == 1:
            start = 1
        else:
            if SORT_Q.qsize() or C.get('job'):
                d['epNote'] = 'Episode numbers show up once the previous disc has been filed.'
                return
            _folder, max_ep = season_dir_state(ctx['show'], ctx['season'])
            if max_ep > 0:
                start = max_ep + 1
            elif not ctx['disc']:
                start = 1
            else:
                d['epNote'] = 'Earlier episodes of this season are not on the NAS yet, so episode numbers are unknown.'
                EP['ctx'] = None
                return
        ep = start
        for row, n in zip(ctx['rows'], ctx['parts']):
            names = [ctx['names'].get('%d|%d' % (ctx['season'], ep + k)) for k in range(n)]
            names = [x for x in names if x]
            row['ep'] = ('S%02dE%02d-E%02d' % (ctx['season'], ep, ep + n - 1)) if n >= 2 else ('S%02dE%02d' % (ctx['season'], ep))
            row['epName'] = ' / '.join(names)
            ep += n
        d['epRange'] = ('Episodes %d-%d' % (start, ep - 1)) if ep - 1 > start else ('Episode %d' % start)
        d['epNote'] = ''
        add_event('info', 'This disc holds season %d %s' % (ctx['season'], d['epRange'].lower()))
        EP['ctx'] = None
    except Exception:
        pass


def poll_cmds_during_rip():
    """Called often while MakeMKV runs."""
    while True:
        try:
            c = CMDS.get_nowait()
        except queue.Empty:
            break
        if c == 'cancel':
            R.cancel = True
        elif c == 'eject':
            R.cancel = True
            R.eject_after = True
        elif c == 'pause':
            S['auto'] = False
            add_event('info', 'Auto-rip paused (this disc will finish)')
        elif c == 'start':
            S['auto'] = True
            add_event('info', 'Auto-rip turned on')
        elif c == 'decide-yes':
            R.decision = 'yes'
        elif c == 'decide-no':
            R.decision = 'no'
    if R.cancel:
        kill_makemkv()
    if EP['ctx'] and time.time() - EP['last'] >= 15:
        EP['last'] = time.time()
        set_episodes()


def title_done(name, size):
    return ('%s|%d' % (name, size)) in read_lines(DONE_TITLES)


def playlist_clips(mpls):
    """The video files ('00102') a Blu-ray playlist plays, angles and extra paths included. Empty if it can't be read."""
    try:
        with open(mpls, 'rb') as f:
            data = f.read()
    except Exception:
        return []
    if data[:4] != b'MPLS':
        return []
    out = []
    for c in re.findall(rb'(\d{5})M2TS', data):
        c = c.decode()
        if c not in out:
            out.append(c)
    return out


def drive_index():
    """MakeMKV's number for our drive (its backup only takes 'disc:N', not 'dev:/dev/sr0'). 0 if it can't tell."""
    try:
        out = subprocess.run([MAKEMKV, '-r', '--cache=1', 'info', 'disc:9999'], capture_output=True, text=True,
                             errors='replace', timeout=60).stdout
        for line in out.splitlines():
            m = re.match(r'^DRV:(\d+),\d+,\d+,\d+,"[^"]*","[^"]*","([^"]*)"', line)
            if m and m.group(2) == DRIVE:
                return int(m.group(1))
    except Exception:
        pass
    return 0


def get_discatt(work):
    """Lets MakeMKV write its small disc key file (discatt.dat) for the disc in the drive, by starting a backup that
    isn't unlocked and stopping it as soon as the file is there. Returns the file's path in work, or None."""
    tmp = work + '-key'
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    found = {'p': None}
    stop = threading.Event()
    def watch():
        while not stop.is_set():
            for root, _dirs, names in os.walk(tmp):
                if 'discatt.dat' in names:
                    p = os.path.join(root, 'discatt.dat')
                    try:
                        if os.path.getsize(p) > 0:
                            time.sleep(2)                    # let MakeMKV finish writing it
                            found['p'] = p
                            pr = R.proc
                            if pr and pr.poll() is None:
                                pr.kill()
                            return
                    except Exception:
                        pass
            stop.wait(1)
    th = threading.Thread(target=watch, daemon=True)
    th.start()
    try:
        lines, _code, _secs = run_makemkv(['backup', 'disc:%d' % drive_index(), tmp])
        if not found['p'] and not os.path.exists(os.path.join(tmp, 'discatt.dat')):
            add_event('warn', 'MakeMKV: %s' % ' | '.join(last_messages(lines)))
    finally:
        stop.set()
        th.join(5)
    if not found['p'] and os.path.exists(os.path.join(tmp, 'discatt.dat')):
        found['p'] = os.path.join(tmp, 'discatt.dat')
    out = None
    if found['p']:
        os.makedirs(work, exist_ok=True)
        out = os.path.join(work, 'discatt.dat')
        shutil.copyfile(found['p'], out)
    shutil.rmtree(tmp, ignore_errors=True)
    return out


# ---------------- damaged discs: copying around the spots the drive can't read ----------------
# A hand-run script, disc_copy.py (Dec 2026), saved Revenge of the Sith and A New Hope, 4K discs with one unreadable spot each that
# made the drive drop out and MakeMKV give up. Method 2 copies the same way: every piece is checked against the disc's
# own checksums, a bad spot is jumped over in growing steps and then worked back to from its far side, and what was
# copied is remembered, so it carries on after the drive drops out, after Stop, or when the disc goes in again.
SALV_UNIT = 96 * 2048                    # the disc stores one checksum per 192 KB of video
SALV_BLOCK = SALV_UNIT * 10              # about 2 MB, copied and remembered as one piece
S_TODO, S_DONE, S_BAD, S_SKIP = 0, 1, 2, 4   # S_BAD: failed to read; S_SKIP: jumped over, tried again at the end
SALV_JUMP = 512                          # jump at most this many pieces (about 1 GB)
SALV_READ_SECS = 240                     # one read that takes longer than this: the drive hangs
SALV_SPIN_SECS = 240                     # how long a drive that was just plugged in gets to read the disc
SALV_RETRY_SECS = 15                     # and how often it's tried in that time
SALV_WAIT_HOURS = 12                     # how long to wait for the drive to be plugged in again
SALV_KEEP_DAYS = 14                      # an unfinished copy is cleaned up after this long
SALV_ASK_SECS = 30                       # ask before filing a movie that misses more than this
SALV_NOTE = 'Copy kept: put the disc in again within %d days and it carries on from there.' % SALV_KEEP_DAYS


def content_hashes(aacs, clip, size):
    """The disc's own checksums (the last 8 bytes of a SHA-256) for each 192 KB of a video file, from
    AACS/ContentHash*.tbl. None when the disc has none that cover the whole file."""
    out = [None] * (size // SALV_UNIT)
    try:
        for i in (0, 1):
            p = os.path.join(aacs, 'ContentHash%03d.tbl' % i)
            if i and not os.path.exists(p):
                break                                            # a single-layer disc has one table
            with open(p, 'rb') as fh:
                tbl = fh.read()
            entries, p, last = [], 0, -1
            while p + 12 <= len(tbl):
                start, num, off = struct.unpack('>III', tbl[p:p + 12])
                if start <= last or num > 99999 or start > last + 10 ** 6:
                    break
                entries.append((start, num, off))
                last = start
                p += 12
            if not entries:
                continue
            first, total = entries[0][0], (len(tbl) - p) // 8
            for n, (start, num, off) in enumerate(entries):
                if num != clip:
                    continue
                end = entries[n + 1][0] if n + 1 < len(entries) else first + total
                for k in range(end - start):
                    q = p + (start - first + k) * 8
                    if off + k < len(out):
                        out[off + k] = tbl[q:q + 8]
    except OSError:
        return None
    return None if None in out else out


class SpotReader:
    """Reads pieces of a file on the disc in a thread of its own, so the page and its buttons keep working while the
    drive struggles, and a read that never comes back doesn't hold up everything."""
    def __init__(self, path):
        self.path = path
        self.q = queue.Queue()
        self.dead = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        fd = None
        while True:
            job = self.q.get()
            if job is None:
                break
            pos, n, fresh, box, done = job
            try:
                if fd is None:
                    fd = os.open(self.path, os.O_RDONLY)
                    self._advise(fd, 0, 0, 'POSIX_FADV_RANDOM')  # no reading ahead into a bad spot
                if fresh:                                        # read the disc again, not the NAS's memory of it
                    self._advise(fd, pos, n, 'POSIX_FADV_DONTNEED')
                buf = b''
                while len(buf) < n:
                    x = disc_pread(fd, n - len(buf), pos + len(buf))
                    if not x:
                        raise OSError(5, 'short read')
                    buf += x
                box.append(buf)
            except OSError as e:
                box.append(e)
            done.set()
        if fd is not None:
            try: os.close(fd)
            except OSError: pass

    @staticmethod
    def _advise(fd, pos, n, what):
        try:
            os.posix_fadvise(fd, pos, n, getattr(os, what))
        except (AttributeError, OSError):
            pass

    def read(self, pos, n, tick, fresh=False):
        if self.dead:
            raise OSError(5, 'the drive stopped answering')
        box, done = [], threading.Event()
        self.q.put((pos, n, fresh, box, done))
        t0 = time.time()
        while not done.wait(1):
            tick()
            if time.time() - t0 > SALV_READ_SECS:
                self.dead = True
                raise OSError(5, 'the drive stopped answering')
        if isinstance(box[0], OSError):
            raise box[0]
        return box[0]

    def close(self):
        self.q.put(None)


disc_pread = os.pread


def salvage_map(mapfile, dst, size):
    """What is already copied of a video file, one byte per piece. All S_TODO for a new copy."""
    blocks = (size + SALV_BLOCK - 1) // SALV_BLOCK
    try:
        if os.path.getsize(dst) == size:
            with open(mapfile, 'rb') as fh:
                old = fh.read()
            if len(old) == blocks:
                return bytearray(old)
    except OSError:
        pass
    return bytearray(blocks)


def salvage_clip(src, dst, mapfile, hashes, size, tick, trust=False):
    """Copies one video file off a disc that may be damaged, as far as it can be read. Returns
    'done'    every piece was tried (the map says which ones can't be read),
    'dropped' the drive stopped reading the disc,
    'locked'  nothing matches the disc's checksums (a 4K disc's lock is on); not said when trust is set.
    tick(copied bytes of this file) is called all the time; it may raise to stop the copy."""
    state = salvage_map(mapfile, dst, size)
    blocks = len(state)

    def good(pos, data):
        return hashes is None or all(hashlib.sha256(data[i:i + SALV_UNIT]).digest()[-8:] == hashes[(pos + i) // SALV_UNIT]
                                     for i in range(0, len(data) - SALV_UNIT + 1, SALV_UNIT))

    def have():
        return min(size, state.count(S_DONE) * SALV_BLOCK)

    # the last tenth first (a bad spot is often near the end), then the rest, then the jumped-over parts from the far side back
    tail = blocks * 9 // 10
    todo = [b for b in list(range(tail, blocks)) + list(range(tail)) if state[b] == S_TODO]
    if not todo and S_SKIP not in state:
        return 'done'

    def failed(b):
        if state[b] == S_SKIP:                       # coming back from the far side: all between here and the bad spot is bad
            while b >= 0 and state[b] == S_SKIP:
                state[b] = S_BAD
                b -= 1
            return
        state[b] = S_BAD
        lo = b
        while lo > 0 and state[lo - 1] in (S_BAD, S_SKIP):
            lo -= 1
        for i in range(b + 1, min(blocks, b + 1 + min(SALV_JUMP, max(2, 2 * (b - lo + 1))))):
            if state[i] == S_TODO:
                state[i] = S_SKIP

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.makedirs(os.path.dirname(mapfile), exist_ok=True)
    out = open(dst, 'r+b' if os.path.exists(dst) else 'w+b')
    out.truncate(size)

    def save():
        out.flush()
        os.fsync(out.fileno())                       # the video first, then the note that it's there
        with open(mapfile + '.new', 'wb') as fh:
            fh.write(state)
        os.replace(mapfile + '.new', mapfile)

    reader = SpotReader(src)
    known = next((b for b in range(blocks - 1) if state[b] == S_DONE), None)    # a piece that reads fine
    verified = 0

    def read_good(b, tries=1, fresh=False):
        """The piece's bytes, or why it couldn't be read."""
        pos, want, why = b * SALV_BLOCK, min(SALV_BLOCK, size - b * SALV_BLOCK), ''
        for n in range(tries):
            try:
                x = reader.read(pos, want, lambda: tick(have()), fresh or n > 0)
                if good(pos, x):
                    return x, ''
                why = 'checksum mismatch'
            except OSError as e:
                why = e.strerror or str(e)
        return None, why

    def one(b):
        nonlocal verified, known
        x, why = read_good(b, 2)
        if x is None:
            if why == 'checksum mismatch' and not verified and not trust:
                return 'locked'
            failed(b)
            save()
            job_log_write("[INFO ] Can't read %s at %.2f of %.2f GB (%s)" % (os.path.basename(src), b * SALV_BLOCK / 2**30, size / 2**30, why))
            if reader.dead or not os.path.exists(src) or (known is not None and read_good(known, 1, True)[0] is None):
                return 'dropped'                     # even a piece that was fine before doesn't read any more
            return ''
        out.seek(b * SALV_BLOCK)
        out.write(x)
        state[b] = S_DONE
        verified += 1
        if known is None and b < blocks - 1:
            known = b
        if verified % 100 == 0:
            save()
        tick(have())
        return ''

    try:
        for b in todo:
            if state[b] == S_TODO:
                r = one(b)
                if r:
                    return r
        for b in range(blocks - 1, -1, -1):
            if state[b] == S_SKIP:
                r = one(b)
                if r:
                    return r
        return 'done'
    finally:
        try:
            save()
        finally:
            out.close()
            reader.close()


def playlist_items(mpls):
    """The pieces of video a Blu-ray playlist plays, in order: [(file number, start, end)] in seconds on the file's own clock."""
    try:
        with open(mpls, 'rb') as fh:
            d = fh.read()
        o = struct.unpack('>I', d[8:12])[0]
        n = struct.unpack('>H', d[o + 6:o + 8])[0]
        q, out = o + 10, []
        for _ in range(n):
            ln = struct.unpack('>H', d[q:q + 2])[0]
            a, b = struct.unpack('>II', d[q + 14:q + 22])
            out.append((d[q + 2:q + 7].decode(), a / 45000.0, b / 45000.0))
            q += 2 + ln
        return out
    except Exception:
        return []


def clip_times(clpi):
    """Where each full picture of a video file is, from its CLIPINF file: [(byte, seconds)]. Empty if it can't tell."""
    try:
        with open(clpi, 'rb') as fh:
            d = fh.read()
        cpi = struct.unpack('>I', d[16:20])[0]
        if not struct.unpack('>I', d[cpi:cpi + 4])[0]:
            return []
        base = cpi + 6                                           # the table of pictures; its first entry is the main video
        if not d[base + 1]:
            return []
        bits = int.from_bytes(d[base + 4:base + 10], 'big')
        coarse, fine = (bits >> 18) & 0xffff, bits & 0x3ffff
        top = base + struct.unpack('>I', d[base + 10:base + 14])[0]
        ftop = top + struct.unpack('>I', d[top:top + 4])[0]
        cs = []
        for i in range(coarse):
            a, spn = struct.unpack('>II', d[top + 4 + i * 8:top + 12 + i * 8])
            cs.append((a >> 14, a & 0x3fff, spn))
        out = []
        for i, (first, pts, spn) in enumerate(cs):
            for j in range(first, cs[i + 1][0] if i + 1 < coarse else fine):
                v = struct.unpack('>I', d[ftop + j * 4:ftop + j * 4 + 4])[0]
                out.append((((spn & ~0x1ffff) + (v & 0x1ffff)) * 192,
                            (((pts & ~1) << 18) + (((v >> 17) & 0x7ff) << 8)) / 45000.0))
        return out
    except Exception:
        return []


def film_gaps(work, src, bad):
    """Which parts of the movie are missing: [(start, end)] in seconds from its beginning. bad: {file number: [(from, to)]}
    in bytes. The picture is back at the first full picture after the bad spot. None when the disc doesn't tell."""
    items = playlist_items(os.path.join(work, 'BDMV', 'PLAYLIST', src))
    gaps, at = [], 0.0
    for clip, a, b in items:
        spots = bad.get(clip)
        if spots:
            times = clip_times(os.path.join(work, 'BDMV', 'CLIPINF', clip + '.clpi'))
            if not times:
                return None
            for x, y in spots:
                s = max([t for p, t in times if p <= x] or [a])
                e = min([t for p, t in times if p >= y] or [b])
                s, e = max(s, a), min(e, b)
                if e > s:
                    gaps.append((at + s - a, at + e - a))
        at += b - a
    if not items:
        return None
    out = []
    for g in sorted(gaps):
        if out and g[0] <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], g[1]))
        else:
            out.append(g)
    return out


def clock(sec):
    sec = int(sec + 0.05)                            # the disc keeps its times in steps of 6 ms
    return '%d:%02d:%02d' % (sec // 3600, sec % 3600 // 60, sec % 60)


def gap_text(gaps):
    """'about 3 seconds are missing at 1:05:23', for the page, the log and the phone."""
    secs = max(1, round(sum(b - a for a, b in gaps)))
    much = '%d second%s' % (secs, '' if secs == 1 else 's') if secs < 120 else '%d minutes' % round(secs / 60)
    where = ', '.join(clock(a) for a, _b in gaps[:4]) + (' and %d more places' % (len(gaps) - 4) if len(gaps) > 4 else '')
    return 'about %s %s missing at %s' % (much, 'is' if much == '1 second' else 'are', where)


# ---- getting the drive back after it dropped out ----
def drive_status():
    if FAKE_DISC or FAKE_MOUNT:
        return CDS_DISC_OK
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try:
            return fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
        finally:
            os.close(fd)
    except OSError:
        return -1


def make_node(path, dev_file, kind):
    """Makes a device file the container doesn't have: it only gets the ones that were there when it started, and a
    drive that's plugged in again may come back under another name."""
    with open(dev_file) as f:
        major, minor = [int(x) for x in f.read().split(':')]
    dev = os.makedev(major, minor)
    try:
        if os.stat(path).st_rdev == dev:
            return
        os.remove(path)
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.mknod(path, 0o660 | kind, dev)


def find_drive():
    """After the drive was plugged in again: finds it, also when it's now sr1 instead of sr0. True when it's there."""
    global DRIVE
    if FAKE_DISC or FAKE_MOUNT or not DRIVE.startswith('/dev/sr'):
        return drive_present()
    try:
        names = sorted(x for x in os.listdir('/sys/block') if x.startswith('sr'))
        if not names:
            return False
        name = os.path.basename(DRIVE)
        if name not in names:
            name = names[0]
        make_node('/dev/' + name, '/sys/block/%s/dev' % name, stat.S_IFBLK)
        sgs = '/sys/block/%s/device/scsi_generic' % name           # MakeMKV talks to the drive through its sg device
        for sg in (os.listdir(sgs) if os.path.isdir(sgs) else []):
            make_node('/dev/' + sg, '%s/%s/dev' % (sgs, sg), stat.S_IFCHR)
        if DRIVE != '/dev/' + name:
            add_event('info', 'The drive is now called %s' % name)
            DRIVE = S['drive'] = '/dev/' + name
        return True
    except OSError as e:
        add_event('debug', "Couldn't set up the drive again: %s" % e)
        return False


def drive_usb():
    """(the drive's own USB device in /sys, its number on the bus), or (None, None). The number changes at every plug-in."""
    try:
        p = os.path.realpath('/sys/block/%s/device' % os.path.basename(DRIVE))
        while p.startswith('/sys/') and len(p) > 6:
            if os.path.exists(os.path.join(p, 'devnum')):
                with open(os.path.join(p, 'devnum')) as f:
                    return p, f.read().strip()
            p = os.path.dirname(p)
    except OSError:
        pass
    return None, None


def usb_reset(dev):
    """Restarts the drive's USB connection without touching the cable. Only ever the drive itself, no other USB device."""
    if not dev or not os.path.isdir(dev):
        return False
    try:
        with open(os.path.join(dev, 'authorized'), 'w') as f:
            f.write('0')
        time.sleep(5)
    except OSError as e:
        add_event('debug', 'USB restart: %s' % e)
        return False
    finally:
        try:
            with open(os.path.join(dev, 'authorized'), 'w') as f:
                f.write('1')
        except OSError as e:
            add_event('debug', 'USB restart: %s' % e)
    return True


def same_disc(mnt, work):
    """True when the disc in the drive is the one work was copied from. None when work has nothing to compare yet."""
    for rel in (('AACS', 'Unit_Key_RO.inf'), ('AACS', 'ContentHash000.tbl'), ('BDMV', 'index.bdmv')):
        a, b = os.path.join(mnt, *rel), os.path.join(work, *rel)
        if os.path.exists(b):
            try:
                with open(a, 'rb') as x, open(b, 'rb') as y:
                    return x.read() == y.read()
            except OSError:
                return False
    return None


def reopen_disc(work, tick):
    """Has MakeMKV open the disc again, which keeps a 4K disc's lock off until the disc is ejected or the drive drops
    out, and mounts it. Returns the mount, or None when the disc doesn't read; the log then says which part failed."""
    R.stuck = False
    lines, _code, _secs = run_makemkv(['info', 'dev:' + DRIVE], lambda *_a: tick())
    R.stuck = False                                  # a drive that hangs here is dealt with here, not by ejecting
    if R.cancel:
        raise Cancelled()
    if not FAKE_MOUNT and not parse_info(lines)['titles']:
        # MakeMKV's own word on the drive: 0 = no disc seen (also while it's still spinning up), 2 = disc in, 3 = loading
        state = next((m.group(1) for m in (re.match(r'^DRV:\d+,(\d+),.*"%s"$' % re.escape(DRIVE), l) for l in lines) if m), 'not listed')
        add_event('debug', 'Opening the disc again failed: MakeMKV found no titles (drive state %s, status %s, USB number %s)'
                  % (state, drive_status(), drive_usb()[1]))
        return None
    mnt = mount_disc()
    if not mnt:
        add_event('debug', "Opening the disc again failed: MakeMKV reads it, but the disc's files don't open")
        return None
    if same_disc(mnt, work) is False:
        add_event('warn', 'The disc in the drive is not the one that was being copied. Put that one back in')
        return None
    return mnt


def recover_drive(work, tick, hands=False):
    """The drive dropped the disc: gets it back by waiting. If it's gone altogether its USB connection is restarted. A
    drive that locked up on a damaged spot still says the disc is ready but nothing opens, and only opening the tray
    frees it: not a USB restart, and not unplugging it with the disc left in (Blade Runner, Dec 29, 2026). So the tray
    is opened here, and someone is asked to push it back in. hands: go straight to that.
    While it waits it also tries by itself now and then, in case nothing was seen to change.
    Returns the mounted disc, or None after SALV_WAIT_HOURS."""
    def wait(secs):
        end = time.time() + secs
        while time.time() < end:
            tick()
            time.sleep(min(1, secs))

    def there():
        return find_drive() and drive_status() == CDS_DISC_OK

    def try_open(secs):
        end = time.time() + secs
        while True:
            if there():
                mnt = reopen_disc(work, tick)
                if mnt:
                    return mnt
                umount_disc(lazy=True)
            if time.time() >= end:
                return None
            wait(SALV_RETRY_SECS)

    umount_disc(lazy=True)
    if not hands:
        tick('Method 2: the drive dropped out, getting it back')
        add_event('warn', 'The drive dropped out. What was copied so far is kept; trying to get the drive back')
        wait(10)
        mnt = try_open(45)
        if mnt:
            add_event('ok', 'The drive is back')
            return mnt
        gone = not there()
        if gone:
            add_event('info', "Restarting the drive's USB connection")
        if gone and usb_reset(drive_usb()[0]):
            wait(10)
            mnt = try_open(SALV_SPIN_SECS)
            if mnt:
                add_event('ok', 'The drive is back after restarting its USB connection')
                return mnt

    def ask():
        """Opens the tray and says what to do. Returns what the page says while it waits."""
        tick('Method 2: the drive locked up, opening its tray')
        eject()
        wait(6)
        if find_drive() and drive_status() in (1, 2):        # empty or tray open; a drive that's gone says neither
            text = 'The drive locked up, so its tray was opened. Push it back in with the disc still in it. It carries on by itself.'
            add_event('warn', text)
            notify('Push the disc tray back in', text)
            return 'Method 2 is waiting for you: push the tray back in, with the disc in it'
        text = "The drive locked up and its tray didn't open. Unplug the drive from the NAS, plug it back in, take the disc out and put it in again. It carries on by itself."
        add_event('warn', text)
        notify('Replug the disc drive', text)
        return 'Method 2 is waiting for you: replug the drive, then take the disc out and put it in again'

    num = drive_usb()[1]
    end, asked, away, tries, since = time.time() + SALV_WAIT_HOURS * 3600, 0, False, 0, time.time()
    todo = None
    while time.time() < end:
        if not todo:
            asked += 1
            todo = ask()
        tick(todo)
        ok = there()
        if not ok or drive_usb()[1] != num:
            away = True
        mnt = None
        if ok and away:
            add_event('info', 'The disc is back in the drive. Waiting for the drive to read it')
            tick('Method 2: the disc is back in, waiting for the drive to read it (up to a few minutes)')
            wait(10)
            mnt = try_open(SALV_SPIN_SECS)
            away, num, since = False, drive_usb()[1], time.time()
            if not mnt and asked < 3:
                todo = None
        elif ok and time.time() - since >= (60 if tries < 10 and not hands else 600):
            tries, since = tries + 1, time.time()
            mnt = try_open(0)
        if mnt:
            add_event('ok', 'The drive is back, carrying on with the copy')
            return mnt
        wait(3)
    add_event('warn', "The drive didn't come back within %d hours" % SALV_WAIT_HOURS)
    return None


SALV_SMALL = ('AACS', 'BDMV/CLIPINF', 'BDMV/PLAYLIST', 'BDMV/index.bdmv', 'BDMV/MovieObject.bdmv')


def copy_small_files(mnt, work, tick):
    """Copies a Blu-ray's small files (keys, checksums, playlists), leaving out the ones that are already there."""
    for item in SALV_SMALL:
        top = os.path.join(mnt, *item.split('/'))
        files = [os.path.join(r, x) for r, _d, xs in os.walk(top) for x in xs] if os.path.isdir(top) else [top]
        for s in files:
            if not os.path.exists(s) and s == top:
                continue
            b = os.path.join(work, os.path.relpath(s, mnt))
            if os.path.exists(b) and os.path.getsize(b) == os.path.getsize(s):
                continue
            os.makedirs(os.path.dirname(b), exist_ok=True)
            shutil.copyfile(s, b + '.part')
            os.replace(b + '.part', b)
            tick()


def allocated(path):
    """How much room the files in a folder really take (a part-copied file has its full size from the start)."""
    n = 0
    for r, _d, xs in os.walk(path):
        for x in xs:
            try: n += os.stat(os.path.join(r, x)).st_blocks * 512
            except OSError: pass
    return n


def title_clips(mpls, t):
    """The video files a title needs: the ones MakeMKV lists for it when they're all in the playlist, else every one
    the playlist names (it may also name some this title doesn't use)."""
    clips = playlist_clips(mpls)
    segs = []
    for s in t.get('segs') or []:
        m = re.match(r'^(\d+)(?:-(\d+))?$', s)
        if not m:
            return clips
        segs += ['%05d' % n for n in range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1)]
    segs = list(dict.fromkeys(segs))
    return segs if segs and all(s in clips for s in segs) else clips


def salvage_disc(t, work, maps, show):
    """Method 2's first two steps for a Blu-ray: the disc key and the title's video files, around damaged spots and
    drive dropouts. Returns {file number: [(from, to)] unreadable bytes}, or None when it can't be done."""
    now = {'step': 'Method 2, step 1 of 3: getting the disc key', 'frac': 0, 'mbps': 0, 'eta': -1}
    def tick(step=None):
        if step:
            now.update(step=step, mbps=0, eta=-1)
        show(now['step'], now['frac'], now['mbps'], now['eta'])
        if R.cancel:
            raise Cancelled()

    tick()
    drive_ready()
    find_drive()
    mnt = mount_disc()
    if R.cancel:
        raise Cancelled()
    if mnt and same_disc(mnt, work) is False:                    # left from another disc with the same name
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(maps, ignore_errors=True)
    if os.path.isdir(maps):
        for x in os.listdir(maps):                               # the disc may have been cleaned: try its bad spots again
            p = os.path.join(maps, x)
            with open(p, 'rb') as fh:
                old = fh.read()
            with open(p, 'wb') as fh:
                fh.write(old.replace(bytes([S_BAD]), bytes([S_TODO])).replace(bytes([S_SKIP]), bytes([S_TODO])))
        add_event('info', 'Carrying on with the copy that was started earlier')
    clips, sizes, hashes, stuck, locked, nokey = [], {}, {}, 0, 0, 0
    speed = [time.time(), None]

    def copied():
        return sum(min(sizes[c], salvage_map(os.path.join(maps, c), os.path.join(work, 'BDMV', 'STREAM', c + '.m2ts'),
                                             sizes[c]).count(S_DONE) * SALV_BLOCK) for c in clips)

    while True:
        before = copied()
        result = 'dropped'
        if mnt:
            try:
                if not os.path.isdir(os.path.join(mnt, 'BDMV')):
                    add_event('warn', "Method 2: couldn't open the disc's files to copy them")
                    return None
                copy_small_files(mnt, work, tick)
                if not os.path.exists(os.path.join(work, 'discatt.dat')):
                    umount_disc()
                    got = get_discatt(work)
                    tick()
                    mnt = mount_disc()
                    if not got:
                        nokey += bool(mnt)
                        if nokey >= 2:                           # the disc opens fine: plugging the drive in again won't help
                            add_event('warn', "Method 2: MakeMKV didn't make the disc's key file, so the disc can't be copied")
                            return None
                        raise OSError(5, "MakeMKV didn't write the disc key file")
                    if not mnt:
                        raise OSError(5, "the disc doesn't open")
                if not clips:
                    clips = title_clips(os.path.join(work, 'BDMV', 'PLAYLIST', t['src']), t) if t['src'].lower().endswith('.mpls') \
                        else [os.path.splitext(t['src'])[0]]
                    sizes = {c: os.path.getsize(os.path.join(mnt, 'BDMV', 'STREAM', c + '.m2ts')) for c in clips}
                    if not clips:
                        add_event('warn', "Method 2: the disc doesn't say which video files title #%d uses" % t['id'])
                        return None
                    need = sum(sizes.values())
                    if shutil.disk_usage(work).free + allocated(work) < need * 2.1:
                        add_event('warn', 'Not enough free space on the NAS to copy the disc (need about %.0f GB)' % (need * 2.1 / 2**30))
                        return None
                    for c in clips:
                        hashes[c] = content_hashes(os.path.join(work, 'AACS'), int(c), sizes[c])
                    add_event('info', 'Copying video file %s from the disc (%.1f GB)%s' % (', '.join(c + '.m2ts' for c in clips), need / 2**30,
                              '' if all(h is not None for h in hashes.values()) else ", without checking it: the disc has no checksums for it"))
                    before = copied()
                total = max(1, sum(sizes.values()))
                speed[:] = [time.time(), None]
                now['step'] = 'copying'
                for c in clips:
                    other = copied() - min(sizes[c], salvage_map(os.path.join(maps, c), os.path.join(work, 'BDMV', 'STREAM', c + '.m2ts'),
                                                                 sizes[c]).count(S_DONE) * SALV_BLOCK)
                    def file_tick(have, other=other):
                        n = other + have
                        if speed[1] is None:
                            speed[1] = n
                        secs = time.time() - speed[0]
                        rate = (n - speed[1]) / secs if secs > 5 else 0
                        now.update(step='Method 2, step 2 of 3: copying the disc (%.1f of %.1f GB)' % (n / 2**30, total / 2**30),
                                   frac=n / total, mbps=round(rate / 2**20, 1), eta=round((total - n) / rate) if rate > 0 else -1)
                        tick()
                    result = salvage_clip(os.path.join(mnt, 'BDMV', 'STREAM', c + '.m2ts'), os.path.join(work, 'BDMV', 'STREAM', c + '.m2ts'),
                                          os.path.join(maps, c), hashes[c], sizes[c], file_tick, trust=locked > 0 and copied() > 0)
                    if result != 'done':
                        break
            except OSError as e:
                if e.errno in (errno.ENOSPC, errno.EDQUOT, errno.EROFS):    # it's the NAS, not the drive
                    add_event('warn', "Method 2: the copy can't be saved on the NAS (%s)" % e.strerror)
                    return None
                add_event('info', 'Method 2: the drive had trouble (%s)' % (e.strerror or e))
                result = 'dropped'
        if result == 'done':
            break
        if result == 'locked':
            locked += 1
            if locked > 2:
                add_event('warn', "Method 2: what the drive reads doesn't match the disc's own checksums. The disc's 4K lock stays on")
                return None
            add_event('info', "What the drive reads doesn't match the disc's checksums, so its lock is on - opening the disc in MakeMKV again")
            umount_disc()
            mnt = reopen_disc(work, tick)
            if mnt:
                continue
        if clips and not any(set(salvage_map(os.path.join(maps, c), os.path.join(work, 'BDMV', 'STREAM', c + '.m2ts'), sizes[c]))
                             & {S_TODO, S_SKIP} for c in clips):
            break                                                # it dropped on the last piece: the drive isn't needed any more
        # a drive that keeps dropping without copying anything more: a USB restart isn't enough, and in the end nothing is
        stuck = 0 if copied() > before else stuck + 1
        if stuck >= 6:
            add_event('warn', "Method 2: the drive keeps dropping out without getting any further")
            return None
        mnt = recover_drive(work, tick, hands=stuck >= 2)
        if not mnt:
            return None
    bad = {}
    for c in clips:
        state = salvage_map(os.path.join(maps, c), os.path.join(work, 'BDMV', 'STREAM', c + '.m2ts'), sizes[c])
        for b, x in enumerate(state):
            if x != S_DONE:
                spots = bad.setdefault(c, [])
                if spots and spots[-1][1] == b * SALV_BLOCK:
                    spots[-1] = (spots[-1][0], min(sizes[c], (b + 1) * SALV_BLOCK))
                else:
                    spots.append((b * SALV_BLOCK, min(sizes[c], (b + 1) * SALV_BLOCK)))
    return bad


def drop_copy(stage):
    for x in ('.discfiles', '.discfiles-map', '.discfiles-key'):
        shutil.rmtree(os.path.join(stage, x), ignore_errors=True)


def clear_old_copies():
    """Removes copies of discs that were never finished and not touched for SALV_KEEP_DAYS: up to 60 GB each."""
    for share in (MOVIES, TV):
        for m in glob.glob(os.path.join(glob.escape(os.path.join(share, STAGE_DIR)), '*', '.discfiles')):
            stage = os.path.dirname(m)
            maps = m + '-map'
            try:
                last = max([os.path.getmtime(m)] + [os.path.getmtime(os.path.join(maps, x)) for x in (os.listdir(maps) if os.path.isdir(maps) else [])])
                if time.time() - last > SALV_KEEP_DAYS * 86400:
                    drop_copy(stage)
                    add_event('info', "Removed the unfinished copy of '%s', not touched for %d days" % (os.path.basename(stage), SALV_KEEP_DAYS))
            except OSError:
                pass


def ask_about_gap(name, text):
    """A movie misses more than a little: files it or not is asked on the page. True to file it."""
    was = S.get('phase')
    R.decision = None
    S['decision'] = {'text': 'The disc is too damaged to copy all of it: %s. File the movie anyway?' % text, 'yes': 'File it anyway', 'no': "Don't file it"}
    S['phase'] = 'deciding'
    add_event('warn', 'Waiting for your decision: %s' % text)
    notify('Part of the movie is missing', '%s: %s. File it anyway? Waiting for you in Rip Station.' % (name, text))
    try:
        while R.decision is None and not R.cancel and not R.quit:
            time.sleep(0.5)
            poll_cmds_during_rip()
    finally:
        S['decision'] = None
        S['phase'] = was
    if R.cancel or R.quit:
        raise Cancelled()
    return R.decision == 'yes'



class DiscReadError(Exception):
    """The drive couldn't read the disc while Method 2 copied its files."""
    def __init__(self, done, total, err):
        super().__init__('%.1f of %.1f GB: %s' % (done / 2**30, total / 2**30, err))
        self.done, self.total = done, total


def copy_disc_files(src, work, show):
    """Copies a DVD's files the ordinary way into work. Returns the bytes copied."""
    todo = []
    for root, _dirs, names in os.walk(src):
        rel = os.path.relpath(root, src)
        for n in names:
            todo.append((os.path.join(root, n), os.path.join(work, rel, n)))
    total = max(1, sum(os.path.getsize(a) for a, _b in todo))
    done = 0
    t0 = time.time()
    for a, b in todo:
        os.makedirs(os.path.dirname(b), exist_ok=True)
        with open(a, 'rb') as fi, open(b, 'wb') as fo:
            while True:
                if R.cancel:
                    raise Cancelled()
                try:
                    buf = fi.read(CHUNK)
                except OSError as e:                             # the drive can't read this spot of the disc
                    raise DiscReadError(done, total, e.strerror or e)
                if not buf:
                    break
                fo.write(buf)
                done += len(buf)
                secs = time.time() - t0
                show('Method 2, step 2 of 3: copying the disc (%.1f of %.1f GB)' % (done / 2**30, total / 2**30), done / total,
                     round(done / 2**20 / secs, 1) if secs > 5 else 0, round((total - done) * secs / done) if secs > 5 else -1)
    return done


def rip_from_copy(t, stage, want_path, show):
    """Method 2, when Method 1 (ripping straight from the drive) fails: copy the disc's files and make the title from
    that copy, which needs no drive. A Blu-ray also needs MakeMKV's disc key file (discatt.dat) next to the copy, and
    is copied around the spots the drive can't read (salvage_disc). Returns the made file, or None. What's missing from
    the movie, if anything, is left in t['gap']. An unfinished Blu-ray copy is kept, to carry on from later."""
    work = os.path.join(stage, '.discfiles')
    maps = work + '-map'
    bd = str(t.get('src') or '').lower().endswith(('.mpls', '.m2ts'))
    t.pop('gap', None)
    done = False
    try:
        add_event('info', ("Method 2 for title #%d (picked on the page)" if R.method == 2 else "Method 1 didn't work for title #%d - trying Method 2")
                  % t['id'] + ": copying the disc's files and making it from the copy")
        if bd:
            os.makedirs(work, exist_ok=True)
            try:
                bad = salvage_disc(t, work, maps, show)
            finally:
                umount_disc()
            if bad is None:
                return None
            lost = sum(b - a for spots in bad.values() for a, b in spots)
        else:
            lost, bad = 0, {}
            shutil.rmtree(work, ignore_errors=True)
            show('Method 2: getting ready', 0)
            drive_ready()
            mnt = mount_disc()
            if not mnt or not os.path.isdir(os.path.join(mnt, 'VIDEO_TS')):
                add_event('warn', "Method 2: couldn't open the disc's files to copy them")
                return None
            try:
                need = path_size(mnt)
                if shutil.disk_usage(stage).free < need * 2.1:
                    add_event('warn', 'Not enough free space on the NAS to copy the disc (need about %.0f GB)' % (need * 2.1 / 2**30))
                    return None
                add_event('info', 'Copying all its files from the disc (%.1f GB)' % (need / 2**30))
                try:
                    copy_disc_files(mnt, work, show)
                except DiscReadError as e:
                    add_event('warn', "Method 2: the drive couldn't read the disc at %.1f of %.1f GB, the same as a plain file copy "
                                      "would get on a computer (%s)" % (e.done / 2**30, e.total / 2**30, e))
                    return None
            finally:
                umount_disc()
        gaps = film_gaps(work, t['src'], bad) if lost else []
        gone = sum(b - a for a, b in gaps or [])
        if lost:
            t['gap'] = gap_text(gaps) if gaps else '%.0f MB of the video is missing' % max(1, lost / 1e6)
            add_event('warn', "The drive can't read %.1f MB of this disc: %s. Everything else is copied" % (lost / 1e6, t['gap']))
        step3 = 'Method 2, step 3 of 3: making the movie from the copy'
        show(step3 + ' (reading the copy)', 0)
        lines, _code, _secs = run_makemkv(['info', 'file:' + work])
        found = parse_info(lines)['titles']
        same = [x for x in found if bd and x.get('src') == t['src']] or \
               sorted([x for x in found if abs(x['dur'] - t['dur']) <= 3], key=lambda x: abs(x['dur'] - t['dur']))
        if not same:
            add_event('warn', "The copy didn't show title #%d (%d min)" % (t['id'], round(t['dur'] / 60)))
            return None
        before = set(os.listdir(stage))
        expect = max(1.0, float(same[0].get('bytes') or t.get('bytes') or 1))
        def prog(cur, tot, secs):
            frac = max(0.0, min(1.0, tot))
            try:
                new = [x for x in os.listdir(stage) if x not in before and x.lower().endswith('.mkv')]
                size = os.path.getsize(os.path.join(stage, new[0])) if new else 0
            except Exception:
                size = 0
            show(step3 + (' (%.1f of %.1f GB)' % (size / 2**30, expect / 2**30) if size else ''), frac,
                 round(size / 2**20 / secs, 1) if secs > 5 and size else 0, round((1 - frac) * secs / frac) if frac > 0.01 else -1)
        lines, code, secs = run_makemkv(['mkv', 'file:' + work, str(same[0]['id']), stage], prog)
        new = [x for x in os.listdir(stage) if x not in before and x.lower().endswith('.mkv')]
        saved = any(re.search(r'Copy complete\. [1-9]\d* titles saved', l) for l in lines)
        if not new or not saved:
            for x in new:
                try: os.remove(os.path.join(stage, x))
                except Exception: pass
            add_event('warn', 'Method 2 failed too: %s' % ' | '.join(last_messages(lines)))
            return None
        if lost:
            try:
                short = t['dur'] - (chapter_starts(os.path.join(stage, new[0]))[1] or t['dur'])
            except Exception:
                short = 0
            if short > max(5.0, gone + 5, 0.02 * t['dur']):      # MakeMKV stopped at the gap instead of going past it
                gone = max(gone, short)
                t['gap'] = 'the movie is %d minutes shorter than on the disc' % max(1, round(short / 60))
            if gone > SALV_ASK_SECS or gaps is None:
                keep = False
                try:
                    keep = ask_about_gap(os.path.splitext(os.path.basename(want_path))[0], t['gap'])
                finally:
                    if not keep:
                        os.remove(os.path.join(stage, new[0]))
                if not keep:
                    raise GapRefused("Title %d wasn't kept, as you chose: %s. %s" % (t['id'], t['gap'], SALV_NOTE))
        os.replace(os.path.join(stage, new[0]), want_path)
        done = True
        add_event('ok', 'Title #%d made with Method 2, from a copy of the disc%s' % (t['id'], ' (%s)' % t['gap'] if lost else ''))
        return want_path
    finally:
        if done or not bd:
            drop_copy(stage)


M3_DIR = '.method3'          # Method 3 saves the whole disc here first, then keeps the titles that came out right
M3_EXTRA = 0.25              # skip Method 3 when it would also rip this much more than the picked titles (Play All, extras)


def m3_title_of(name, files):
    """The title id a file from MakeMKV's whole-disc run belongs to: by the file name MakeMKV listed for each title,
    else by the '_t07.mkv' at the end of its name. None if it's neither."""
    if name in files:
        return files[name]
    m = re.search(r'_t(\d+)\.mkv$', name, re.I)
    return int(m.group(1)) if m else None


def m3_skip_reason(disc, plan, home):
    """Why Method 3 isn't used for this disc, or '' when it is. It makes MakeMKV save every title on the disc in one
    run, so it only pays off when the picked titles are (nearly) all the disc holds."""
    if home:
        return 'family discs are ripped clip by clip'
    picked = plan['titles']
    if len(picked) < 2:
        return 'it has only one title to rip'
    ids = {t['id'] for t in picked}
    want = sum(t['bytes'] for t in picked) or 1.0
    extra = sum(t['bytes'] for t in disc['titles'] if t['id'] not in ids)
    if extra > M3_EXTRA * want:
        return 'it would also rip %.0f GB of other titles (a Play All or extras), which takes longer than it saves' % (extra / 2**30)
    return ''


def m3_complete(path, t, failed, cut_off_last):
    """True when a file from the whole-disc run holds the whole title: MakeMKV didn't report it as failed, it isn't
    the file being written when the run was cut off, it's about as big as the disc said, and it plays as long."""
    if t['id'] in failed or cut_off_last:
        return False
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if t.get('bytes') and size < 0.8 * t['bytes']:
        return False
    if t.get('dur') and shutil.which('ffprobe'):
        try:
            secs = chapter_starts(path)[1]
        except Exception:
            secs = 0
        if abs(secs - t['dur']) > max(5.0, 0.02 * t['dur']):
            return False
    return True


def rip_whole_disc(disc, plan, stage, rows, d, minlen, share, base_bytes, total_bytes):
    """Method 3: MakeMKV saves every title of the disc in one run, so it reads the disc once instead of once per
    title (about a minute per Tom and Jerry short, Dec 2026). Titles that came out whole move into the work folder
    and count as ripped; any other title is ripped on its own afterwards, the usual way. Returns {title id: seconds}."""
    sub = os.path.join(stage, M3_DIR)
    shutil.rmtree(sub, ignore_errors=True)
    make_dirs(sub, share)
    picked = {t['id']: (t, rows[n]) for n, t in enumerate(plan['titles'])}
    files = {t['file']: t['id'] for t in disc['titles'] if t.get('file')}
    seen = {}                                     # title id -> when its file appeared
    win = []
    t0 = time.time()
    d.update(method=3, prep=None)
    add_event('info', 'Method 3: saving all %d titles in one go, reading the disc once' % len(picked))

    def sizes():
        out = {}
        for x in os.listdir(sub):
            tid = m3_title_of(x, files) if x.lower().endswith('.mkv') else None
            if tid is not None:
                try: out[tid] = os.path.getsize(os.path.join(sub, x))
                except OSError: pass
        return out

    def prog(cur, tot, secs):
        try:
            have = sizes()
        except Exception:
            have = {}
        now = time.time()
        for tid in have:
            seen.setdefault(tid, now)
        current = max(have) if have else None
        done = 0.0
        for tid, (t, row) in picked.items():
            got = have.get(tid)
            if got is None:
                continue
            if tid == current:
                row.update(status='ripping', note='Method 3', pct=round(min(100.0, 100.0 * got / max(1.0, t['bytes'])), 2))
                done += min(got, t['bytes'])
            else:
                row.update(status='done', note='Method 3, checked at the end', pct=100, gb=round(got / 2**30, 1),
                           secs=round(now - seen[tid]))
                done += t['bytes']
        n_done = sum(1 for tid in have if tid in picked and tid != current)
        d['index'] = min(len(picked), n_done + 1)
        if not have:
            d['step'] = 'Method 3: scanning the disc once for all titles'
        else:
            d['step'] = 'Method 3: all titles in one go (%d of %d saved)' % (n_done, len(picked))
        all_frac = (base_bytes + done) / total_bytes
        d['pct'] = round(100 * min(1.0, all_frac), 2)
        total_written = sum(have.values())
        win.append((now, total_written, all_frac))
        while len(win) > 2 and now - win[0][0] > 25:
            win.pop(0)
        dt = now - win[0][0]
        if dt >= 5:
            mbps = round((total_written - win[0][1]) / 2**20 / dt, 1)
            if current in picked:
                picked[current][1]['mbps'] = mbps
            da = all_frac - win[0][2]
            d['eta'] = round((1 - all_frac) * dt / da) if da > 0 else -1
        poll_cmds_during_rip()

    try:
        lines, code, secs = run_makemkv(['mkv', 'dev:' + DRIVE, 'all', sub], prog, minlen)
    finally:
        d['step'] = None
    failed = set()
    for l in lines:
        m = re.search(r'Failed to save title (\d+)', l)
        if m:
            failed.add(int(m.group(1)))
    whole = any(re.search(r'Copy complete\. [1-9]\d* titles saved', l) for l in lines) and not R.cancel and not R.switch
    have = sizes()
    last = max(have) if have else None
    made = {}
    if not R.cancel:
        for tid, (t, row) in picked.items():
            name = next((x for x in os.listdir(sub) if m3_title_of(x, files) == tid), None)
            src = os.path.join(sub, name) if name else None
            if src and m3_complete(src, t, failed, cut_off_last=(not whole and tid == last)):
                want = '%s_t%02d.mkv' % (d.get('label') or disc['name'], tid)
                dst = os.path.join(stage, want)
                os.replace(src, dst)
                own_like(dst, share)
                append_line(DONE_TITLES, '%s|%d' % (want, os.path.getsize(dst)))
                try:
                    made[tid] = max(1.0, os.path.getmtime(dst) - seen.get(tid, t0))
                except OSError:
                    made[tid] = 1.0
            else:
                row.update(status='queued', pct=0, eta=-1, mbps=0,
                           note="Method 3 didn't get it whole - ripping it on its own next" if not R.switch else '')
    shutil.rmtree(sub, ignore_errors=True)
    if R.cancel:
        for t, row in picked.values():
            if row['status'] == 'ripping':
                row['status'] = 'cancelled'
        raise Cancelled()
    missed = len(picked) - len(made)
    if R.switch:
        add_event('info', 'Method 3 stopped on the page with %d of %d titles saved - the rest go one by one' % (len(made), len(picked)))
    elif missed:
        add_event('warn', 'Method 3 saved %d of %d titles in %s; the other %d will be ripped one by one (%s)'
                  % (len(made), len(picked), fmt_time(secs), missed, ' | '.join(last_messages(lines))))
    else:
        add_event('ok', 'Method 3 saved all %d titles in %s' % (len(made), fmt_time(secs)))
    return made


def file_early(stage, label, kind, d, made, share):
    """On a disc that holds several movies, sends each ripped movie that you've picked off to be filed right away,
    while the rest of the disc rips. It moves to a work folder of its own ('<disc> - movie N') with a job of its own,
    and leaves the list of made files. Movies not picked yet stay with the disc and wait for their pick as before.
    Returns how many were sent off."""
    picks = {f['n']: f.get('pick') for f in d.get('films') or []}
    sent = 0
    for m in list(made):
        n = m.get('film')
        pick = picks.get(n) or {}
        src = os.path.join(stage, m['name'])
        if not n or not pick.get('name') or not os.path.exists(src):
            continue
        sub_label = '%s - movie %d' % (label, n)
        sub = stage_path(kind, sub_label)
        make_dirs(sub, share)
        os.replace(src, os.path.join(sub, m['name']))
        job = {'label': sub_label, 'name': pick['name'], 'kind': kind, 'poster': pick.get('poster') or d.get('poster'),
               'files': [dict(m)], 'films': {str(n): pick}, 'ripped': now_str(), 'early': True, 'log': job_log_id('rip')}
        with open(os.path.join(sub, 'job.json'), 'w', encoding='utf-8') as fh:
            json.dump(job, fh)
        append_line(EARLY_FILED, '%s|%d' % (label, m['id']))
        made.remove(m)
        rows = d.get('titles') or []
        if 0 < n <= len(rows):
            rows[n - 1]['note'] = 'sent to be filed'
        add_event('ok', 'Movie %d (%s) is ripped - filing it now, while the rest of the disc rips' % (n, pick['name']))
        SORT_Q.put(sub)
        sent += 1
    return sent


def early_filed(label, tid):
    return ('%s|%d' % (label, tid)) in read_lines(EARLY_FILED)


def clear_partials(stage):
    """Removes part-written .mkv files left in a disc's work folder by a rip that was cut off (Rip Station restarted
    mid-rip). MakeMKV would otherwise stop and ask whether to overwrite one, and wait for an answer forever.
    Titles that finished are kept: they are listed in done-titles.txt."""
    gone = []
    for x in sorted(os.listdir(stage)):
        f = os.path.join(stage, x)
        if not x.lower().endswith('.mkv') or not os.path.isfile(f) or title_done(x, os.path.getsize(f)):
            continue
        try:
            os.remove(f)
            gone.append(x)
        except Exception:
            pass
    return gone


def disc_name(name, vol):
    """The name to go by for a disc: the name MakeMKV reads from it, or its volume label when only the label names a
    TV season. VIZ's XY disc 1 calls itself 'Pokemon The Series: XY Disc 1 ok' (a leftover word at the end), which
    names no season, so it was ripped as one 171-min movie; its label 'Pokemon The Series_ XY Disc 1' is season 17."""
    if get_season(name) is not None:
        return name
    if vol and name != vol and get_season(vol) is not None:
        return vol
    # XY disc 6 came in with no readable label ('DISC'), so only the name was left: drop the stray last word.
    words = (name or '').split()
    if len(words) > 2 and len(words[-1]) <= 3 and get_season(' '.join(words[:-1])) is not None:
        return ' '.join(words[:-1])
    return name


def rip_disc(disc_id, home=False, home_guess=False):
    """home_guess: the disc only looked like a home recording (no shop copy protection and no usable label). If the
    name MakeMKV reads from it names a TV season, it is ripped as that show instead."""
    t0 = time.time()
    minlen = HOME_MIN_LEN if home else MIN_LEN
    R.cancel = False
    R.decision = None
    R.cur_row = None
    # every disc starts with Method 1 unless it's switched on the page; Method 3, once picked, stays on for the next discs
    R.method, R.switch = (3 if get_settings().get('method3') else 1), False
    EP['ctx'] = None
    vol = disc_id.split('|')[0]
    add_event('info', 'Disc detected: ' + vol)
    S.update(phase='reading', message='Reading the disc', error=None, decision=None, idle=None)
    S['disc'] = {'name': vol, 'label': vol, 'kind': '', 'poster': None, 'started': now_str(), 'titles': [], 'pct': 0,
                 'eta': -1, 'readPct': 0, 'coverage': None, 'minutes': 0, 'gb': 0, 'index': 0, 'count': 0,
                 'show': '', 'season': None, 'discNo': None, 'epRange': '', 'epNote': '', 'twoDisc': 0}
    d = S['disc']
    if R.method == 3:
        d['want'] = 3
    ensure_key()

    R.verbose = False
    def read_prog(cur, tot, secs):
        d['readPct'] = round(100 * tot)
        poll_cmds_during_rip()
    lines, code, secs = run_makemkv(['info', 'dev:' + DRIVE], read_prog, minlen)
    if R.cancel:
        raise Cancelled()
    disc = parse_info(lines)
    if not disc['titles'] and not R.stuck:
        add_event('warn', 'First read of the disc failed (%s) - trying once more, letting MakeMKV fetch fresh key data'
                  % ' | '.join(last_messages(lines, 2)))
        time.sleep(15)                       # after a failed read the drive needs a moment before it answers again
        ensure_key(online=True)
        lines, code, secs = run_makemkv(['info', 'dev:' + DRIVE], read_prog, minlen)
        if R.cancel:
            raise Cancelled()
        disc = parse_info(lines)
    if not disc['titles']:
        why = ' | '.join(last_messages(lines))
        raise RuntimeError("MakeMKV couldn't read the disc. " + why)
    if not disc['name']:
        disc['name'] = vol
    better = disc_name(disc['name'], vol)
    if better != disc['name']:
        add_event('info', "The disc calls itself '%s', which names no season - going by '%s' instead" % (disc['name'], better))
        disc['name'] = better
    if home and home_guess and get_season(disc['name']) is not None:
        home = False
        add_event('info', "The disc is called '%s', a TV season, so it is ripped as a TV show, not a home video"
                  % disc['name'])
    add_event('info', "Read disc '%s': %d titles in %s" % (disc['name'], len(disc['titles']), fmt_time(secs)))
    told = disc_kind(vol)
    if told:                                 # you changed what this disc is on the page
        home = False
        if told['kind'] == 'tv':
            disc['name'] = '%s Season %d Disc %d' % (told['show'], told['season'], told['disc'])
        add_event('info', 'Going by what you set for this disc: ' + kind_text(told))
    d['told'] = kind_text(told) if told else ''

    plan = home_titles(disc) if home else choose_titles(disc, told and told['kind'])
    if not plan:
        if home:
            raise RuntimeError("No video clips were found on '%s'." % disc['name'])
        if told:
            raise RuntimeError("Couldn't find %s on '%s'. Change what this disc is, or set it back to automatic." % (
                'episodes' if told['kind'] == 'tv' else 'a movie', disc['name']))
        raise RuntimeError("Couldn't tell what to rip on '%s'. If this is a family disc, switch Family discs to 'every disc' at the top and press Try this disc again." % disc['name'])
    label = re.sub(r'[\\/:*?"<>|]', '-', disc['name']).strip()
    info = parse_label(label)
    kind = plan['type']
    ids = [t['id'] for t in plan['titles']]
    mins = round(sum(t['dur'] for t in plan['titles']) / 60)
    rows = []
    for t in plan['titles']:
        rows.append({'id': t['id'], 'minutes': round(t['dur'] / 60), 'gb': round(t['bytes'] / 2**30, 1), 'status': 'queued',
                     'pct': 0, 'eta': -1, 'secs': 0, 'mbps': 0, 'note': '', 'ep': '', 'epName': ''})
    d.update(name=disc['name'], label=label, kind=kind, titles=rows, minutes=mins, gb=round(sum(r['gb'] for r in rows), 1),
             count=len(rows), show=info['name'], season=info['season'], discNo=info['disc'],
             pokemon=(kind == 'TV show' and is_pokemon(info['name'])))   # the page shows a Poké Ball for these
    shorts = plan.get('shorts') if not home else None
    if shorts:                                 # Tom and Jerry: named from the list of shorts, not from TVmaze
        d.update(show=SHORTS_SHOW, season=None, discNo=None)
        busy = SORT_Q.qsize() or C.get('job')
        names = shorts_names(shorts, len(rows))
        for row, (season, ep, title) in zip(rows, names):
            row['ep'] = 'S%02dE%02d' % (season, ep)
            row['epName'] = title
        if shorts == 'specials':
            d['epRange'] = '%d special features' % len(rows)
        elif names:
            d['epRange'] = 'Shorts %d-%d of 114 (%d-%d)' % (shorts_list().index(names[0]) + 1, shorts_list().index(names[-1]) + 1,
                                                           names[0][0], names[-1][0])
        d['epNote'] = 'Names may change once the disc before this one has been filed.' if busy else ''
        add_event('info', 'A Tom and Jerry disc: %d %s, each ripped on its own' % (len(rows), 'extras' if shorts == 'specials' else 'cartoon shorts'))
    films = bool(plan.get('movies')) and not home
    d.pop('films', None)
    if films:                                  # several films on the disc: you pick each one, the disc gets no single pick
        d.pop('pick', None)
        d['films'] = []
        for n, row in enumerate(rows, 1):
            before = saved_pick(film_key(label, n))
            d['films'].append({'n': n, 'minutes': row['minutes'], 'pick': before})
            row['label'] = film_label(n, before)
        add_event('info', 'This disc holds %d movies, each its own title: ripping them one by one (%s)'
                  % (len(rows), ', '.join('%d min' % r['minutes'] for r in rows)))
    elif kind != 'Movie' or home:
        d.pop('pick', None)                    # a pick made while the disc was still being read, for a disc that isn't a film
    elif not d.get('pick'):
        before = saved_pick(label)             # you picked the film for this disc before
        if before:
            d['pick'] = before
            add_event('info', 'This disc was recognized as %s%s before, by your pick - using that again'
                      % (before['name'], ' (%d)' % before['year'] if before.get('year') else ''))
    try:
        d['formats'] = disc_formats(plan['titles'][0].get('streams'))
        if d['formats']['video'] or d['formats']['audio']:
            add_event('info', 'On the disc: ' + formats_line(d['formats']))
        for t in plan['titles']:
            for n, st in enumerate(t.get('streams') or []):
                job_log_write('[MKV  ] Title #%d stream %d: %s' % (t['id'], n, ' | '.join('%s=%s' % kv for kv in sorted(st.items()))))
    except Exception as e:
        add_event('debug', 'Could not read the formats from the disc info: %s' % e)
    for t in disc['titles']:
        job_log_write('[MKV  ] Title #%d: %s, %d chapters, segments %s' % (t['id'], '%d:%02d:%02d' % (t['dur'] // 3600, t['dur'] % 3600 // 60, t['dur'] % 60),
                                                                            t['chapters'], ','.join(t['segs']) or '-'))
    S['message'] = 'Picking titles'
    add_event('info', 'Picked %s: %d title(s) #%s, about %d min' % (kind, len(ids), ', #'.join(str(i) for i in ids), mins))
    if home or shorts:
        d['poster'] = None
    elif (d.get('pick') or {}).get('poster'):
        d['poster'] = d['pick']['poster']
    else:
        found = get_poster(info['name'], kind, label, info['season'] if kind == 'TV show' else None)
        if not (d.get('pick') or {}).get('poster'):      # you may have picked the film while this was looking
            d['poster'] = found
    if home:
        for n, row in enumerate(rows, 1):
            row['label'] = 'Clip %d' % n

    durs = [t['dur'] for t in plan['titles']]
    if kind == 'TV show' and not shorts:
        try:
            season = int(info['season'] or 1)
            parts = [max(1, round(x / EP_SPLIT_TYPICAL)) for x in durs] if plan.get('split') else episode_parts(durs)
            EP['ctx'] = {'show': info['name'], 'season': season, 'disc': info['disc'], 'rows': rows,
                         'parts': parts, 'names': get_episode_names(info['name'])}
            EP['last'] = time.time()
            set_episodes()
        except Exception:
            EP['ctx'] = None

    if plan['coverage'] is not None:
        pct = round(100 * plan['coverage'])
        d['coverage'] = pct
        if 0.93 <= plan['coverage'] <= 1.1:
            add_event('ok', "Picked episodes add up to the disc's Play All (%d%%)" % pct)
        else:
            S['phase'] = 'deciding'
            S['decision'] = {'text': "The picked episodes add up to only %d%% of this disc's Play All, so something may be missing. Rip these titles anyway?" % pct}
            add_event('warn', 'Waiting for your decision: picked episodes cover %d%% of the Play All' % pct)
            notify('Check this disc', "%s: the picked episodes don't match the Play All (%d%%). Waiting for you in Rip Station." % (disc['name'], pct))
            while R.decision is None and not R.cancel and not R.quit:
                time.sleep(0.5)
                poll_cmds_during_rip()
            S['decision'] = None
            if R.cancel:
                raise Cancelled()
            if R.decision != 'yes':
                eject()
                raise RuntimeError("Skipped '%s': title picks covered %d%% of the Play All." % (disc['name'], pct))

    share = share_for(kind)
    if not os.path.isdir(share):
        raise RuntimeError("Can't reach the %s folder on the NAS (%s)" % (SHARE_NAMES.get(share, share), share))
    # home discs often share a label (DVD_VIDEO...), so each one gets its own work folder
    two = (kind == 'Movie' and not home and not films and bool(get_settings().get('twodisc')))
    if two:
        pend = two_load()
        d['twoDisc'] = 2 if pend else 1
        add_event('info', 'Two-disc movies is on: this is disc %d%s' % (d['twoDisc'], " of '%s'" % movie_base(pend.get('name')) if pend else ''))
    if home:
        stage = stage_path(kind, '%s %s' % (safe_name(label), safe_name(disc_id.split('|')[-1])))
    elif two:
        stage = stage_path(kind, '%s [%s]' % (label, safe_name(disc_id.replace('|', ' '))))
    else:
        stage = stage_path(kind, label)
    make_dirs(stage, share)
    free = shutil.disk_usage(stage).free
    need = sum(t['bytes'] for t in plan['titles'])
    if need and free < need * 1.05:
        raise RuntimeError('Not enough free space on the NAS: need about %.0f GB, %.0f GB free.' % (need / 2**30, free / 2**30))

    ensure_key()
    S.update(phase='ripping', message='Ripping')
    notify('Ripping started', '%s: %s, %d title(s), about %d min of video.' % (disc['name'], kind, len(ids), mins), 'info')
    if films and not all(f['pick'] for f in d['films']):
        notify('Pick the movies', '%s holds %d movies. Pick each one in Rip Station so it is filed under the right name.'
               % (disc['name'], len(d['films'])))
    R.verbose = True
    careful = careful_disc(disc_id) or get_settings().get('readspeed') == 'careful'
    if careful:
        d['careful'] = True
        add_event('info', 'This disc gave read errors before - reading it slowly from the start' if careful_disc(disc_id)
                  else 'Careful reading is on - reading slowly from the start')
    total_bytes = max(1.0, sum(t['bytes'] for t in plan['titles']))
    done_bytes = 0.0
    made = []
    gaps = []                                     # what's missing from titles on a damaged disc
    filed_early = 0
    early_at = [0.0]
    def early():                                  # a movie of this disc that's ripped and picked: file it now
        nonlocal filed_early
        if not films:
            return
        early_at[0] = time.time()
        try:
            filed_early += file_early(stage, label, kind, d, made, share)
        except Exception as e:
            add_event('warn', "Couldn't send a finished movie off to be filed yet (%s) - it will be filed with the disc" % e)
    m3 = {}                                       # Method 3: title id -> seconds, for the titles its one run saved
    m3_tried = [False]
    def method3():
        m3_tried[0] = True
        R.switch = False
        why = m3_skip_reason(disc, plan, home)
        if not why and any((os.path.exists(os.path.join(stage, '%s_t%02d.mkv' % (label, t['id']))) and
                            title_done('%s_t%02d.mkv' % (label, t['id']), os.path.getsize(os.path.join(stage, '%s_t%02d.mkv' % (label, t['id'])))))
                           or (films and early_filed(label, t['id'])) for t in plan['titles']):
            why = 'some titles were already ripped on an earlier try, so the rest go one by one'
        if why:
            d['m3note'] = "Method 3 isn't used on this disc: " + why + '.'
            add_event('info', "Method 3 isn't used on this disc: " + why)
            return
        d['m3note'] = ''
        try:
            m3.update(rip_whole_disc(disc, plan, stage, rows, d, minlen, share, done_bytes, total_bytes))
        finally:
            d['method'] = None
        first = next((t for t in plan['titles'] if t['id'] in m3), None)
        if first:
            try:
                apply_probe(os.path.join(stage, '%s_t%02d.mkv' % (label, first['id'])), d, first['id'],
                            disc_formats(first.get('streams')), final=True)
            except Exception:
                pass
    if R.method == 3:
        method3()
    rip_t0 = time.time()
    for i, t in enumerate(plan['titles'], 1):
        row = rows[i - 1]
        d['index'] = i
        tid = t['id']
        disc_f = disc_formats(t.get('streams'))
        if i > 1 and t.get('streams'):
            d['formats'] = disc_f
        probed = {'ok': False, 'busy': False, 'next': 64 * 2**20}
        want = '%s_t%02d.mkv' % (label, tid)
        want_path = os.path.join(stage, want)
        expect = t['bytes']
        if films and not os.path.exists(want_path) and early_filed(label, tid):
            row.update(status='kept', pct=100, note='filed earlier')     # sent off to be filed on an earlier try of this disc
            add_event('ok', 'Title %d/%d (#%d) was ripped and filed earlier - skipped' % (i, len(ids), tid))
            filed_early += 1
            done_bytes += expect
            continue
        if tid in m3 and os.path.exists(want_path):             # saved by Method 3's one run
            size = os.path.getsize(want_path)
            row.update(status='done', pct=100, eta=0, note='Method 3', secs=round(m3[tid]), gb=round(size / 2**30, 1),
                       mbps=round(size / 2**20 / max(1.0, m3[tid]), 1))
            add_event('ok', 'Title %d/%d ripped with Method 3: %.1f GB' % (i, len(ids), size / 2**30))
            made.append({'name': want, 'dur': t['dur'], 'id': tid})
            if films:
                made[-1]['film'] = i
            done_bytes += expect
            early()
            continue
        # Resume: keep a complete rip of this title from an earlier try of this disc
        if os.path.exists(want_path) and title_done(want, os.path.getsize(want_path)):
            row.update(status='kept', pct=100, note='already ripped earlier', gb=round(os.path.getsize(want_path) / 2**30, 1))
            add_event('ok', 'Title %d/%d (#%d) was already ripped earlier - kept' % (i, len(ids), tid))
            made.append({'name': want, 'dur': t['dur'], 'id': tid})
            if films:
                made[-1]['film'] = i
            done_bytes += expect
            continue
        if os.path.exists(want_path):
            os.remove(want_path)
        for x in clear_partials(stage):
            add_event('info', 'Removed %s, left half-written by a rip that was cut off' % x)
        f = None
        R.switch = False
        maps = os.path.join(stage, '.discfiles-map')
        if R.method == 1 and d.get('want') != 1 and not home and len(ids) == 1 and os.path.isdir(maps) and os.listdir(maps):
            R.method = d['want'] = 2                    # Method 1 would only lock up the drive on the same spot again
            add_event('info', 'An unfinished Method 2 copy of this disc is here, so it carries on with Method 2')
        while True:
            if R.switch and R.method == 3:              # Method 3 was picked on the page before anything was ripped
                R.switch = False
                f = None
                if not m3_tried[0]:
                    method3()
                    R.switch = False                    # a pick of Method 1 during Method 3's run goes on from here
                    if tid in m3 and os.path.exists(want_path):
                        f, secs = want_path, m3[tid]
                        row['note'] = 'Method 3'
                        break
            if R.method != 2 or home:
                d['method'] = None if home else 1     # home recordings have no Method 2
                # Method 1 rips straight from the drive. Ripping again at a lower speed rarely helped (the drive doesn't
                # always take the speed it's given), so a title that fails goes to Method 2 instead: rip_from_copy below.
                speeds = [CAREFUL_SPEEDS[0]] if careful else [None]
                for attempt, spd in enumerate(speeds, 1):
                    row.update(status='ripping', pct=0, eta=-1, mbps=0)
                    set_read_speed(spd)
                    row['note'] = 'Method 1' + (', reading slowly' if spd else '')
                    add_event('info', 'Ripping title %d/%d (#%d, %d min) - Method 1: straight from the disc%s' % (i, len(ids), tid, row['minutes'],
                              ', reading slowly' if spd else ''))
                    before = set(os.listdir(stage))
                    win = []
                    def prog(cur, tot, secs, row=row, expect=expect, before=before, win=win):
                        try:
                            started = any(x not in before and x.lower().endswith('.mkv') for x in os.listdir(stage))
                        except Exception:
                            started = True
                        if not started:                          # no file yet: MakeMKV is still scanning the disc
                            d['prep'] = R.op or 'Getting ready'
                            row['pct'] = 0
                            d['pct'] = round(100 * done_bytes / total_bytes, 2)
                            poll_cmds_during_rip()
                            return
                        if d.get('prep'):
                            d['prep'] = None
                            win.clear()                          # the speed and time left start from here
                        frac = max(0.0, min(1.0, tot))
                        row['pct'] = round(100 * frac, 2)
                        row['secs'] = round(secs)
                        all_frac = (done_bytes + frac * expect) / total_bytes
                        d['pct'] = round(100 * all_frac, 2)
                        try:
                            new = [x for x in os.listdir(stage) if x not in before and x.lower().endswith('.mkv')]
                            size = os.path.getsize(os.path.join(stage, new[0])) if new else 0
                            if new and not probed['ok'] and not probed['busy'] and size >= probed['next']:
                                probed['next'] = size * 8                # try again later in the file if this one is incomplete
                                start_probe(os.path.join(stage, new[0]), d, tid, disc_f, probed)
                            now = time.time()
                            win.append((now, size, frac, all_frac))
                            while len(win) > 2 and now - win[0][0] > 25:
                                win.pop(0)
                            dt = now - win[0][0]
                            if dt >= 5:
                                row['mbps'] = round((size - win[0][1]) / 2**20 / dt, 1)
                                df, da = frac - win[0][2], all_frac - win[0][3]
                                row['eta'] = round((1 - frac) * dt / df) if df > 0 else -1
                                d['eta'] = round((1 - all_frac) * dt / da) if da > 0 else -1
                        except Exception:
                            pass
                        if films and time.time() - early_at[0] > 10:
                            early()                              # you may pick a movie while the next one rips
                        poll_cmds_during_rip()
                    if attempt > 1:
                        S['message'] = 'Letting the drive recover'
                        job_log_write('[INFO ] Waiting for the drive to be ready before try %d' % attempt)
                        drive_ready()
                        S['message'] = 'Ripping'
                    for opened in range(3):                      # 'Failed to open disc' is the drive not ready, not a failed try
                        lines, code, secs = run_makemkv(['mkv', 'dev:' + DRIVE, str(tid), stage], prog, minlen)
                        if R.cancel or not could_not_open(lines):
                            break
                        add_event('info', "The drive wasn't ready yet - waiting and starting try %d again" % attempt)
                        drive_ready(settle=30)
                    new = [x for x in os.listdir(stage) if x not in before and x.lower().endswith('.mkv')]
                    f = os.path.join(stage, new[0]) if new else None
                    if R.cancel:
                        if f:
                            try: os.remove(f)
                            except Exception: pass
                        row['status'] = 'cancelled'
                        set_read_speed(None)
                        raise Cancelled()
                    if R.switch:                                 # Method 2 or 3 was picked on the page: stop here and go to it
                        if f:
                            try: os.remove(f)
                            except Exception: pass
                        f = None
                        add_event('info', 'Switched to Method %d for title #%d' % (R.method, tid))
                        break
                    saved = any(re.search(r'Copy complete\. [1-9]\d* titles saved', l) for l in lines)
                    if f and (not saved or (expect > 0 and os.path.getsize(f) < 0.4 * expect)):
                        add_event('warn', 'Title #%d did not finish cleanly (%.1f GB written, %.1f GB on the disc) - discarding it' % (tid, os.path.getsize(f) / 2**30, expect / 2**30))
                        try: os.remove(f)
                        except Exception: pass
                        f = None
                    if not f:
                        add_event('warn', 'Title #%d try %d failed (exit %s): %s' % (tid, attempt, code, ' | '.join(last_messages(lines))))
                    else:
                        break
                set_read_speed(None)
                if R.switch and R.method == 3 and not R.cancel:
                    continue
            if not f and not home and not R.cancel:
                R.switch = False
                d['method'] = 2
                fb0 = time.time()
                def show(step, frac=None, mbps=0, eta=-1, row=row, expect=expect):
                    """What Method 2 is doing, on the page: the step, how far it is, its speed and time left."""
                    d['prep'] = None
                    d['step'] = step
                    row.update(status='ripping', note=step, mbps=mbps, eta=eta)
                    if frac is not None:
                        row['pct'] = round(100 * frac, 2)
                        d['pct'] = round(100 * (done_bytes + frac * expect) / total_bytes, 2)
                    d['eta'] = eta
                    poll_cmds_during_rip()
                    if R.switch and R.method in (1, 3):
                        raise SwitchMethod()
                try:
                    f = rip_from_copy(t, stage, want_path, show)     # read the disc's files the ordinary way instead
                except SwitchMethod:
                    f = None
                except GapRefused:
                    row['status'] = 'failed'
                    eject()
                    raise
                finally:
                    d['step'] = None
                secs = time.time() - fb0
                if not f and R.switch and R.method == 3 and not R.cancel:
                    continue
                if not f and R.switch and R.method == 1 and not R.cancel:
                    R.switch = False
                    add_event('info', 'Switched back to Method 1 for title #%d' % tid)
                    continue
            break
        d['method'] = None
        if not f:
            row['status'] = 'failed'
            mark_careful(disc_id)
            eject()
            raise RuntimeError("Title %d didn't rip with Method 1 (straight from the disc) or Method 2 (from a copy of the disc's files). "
                               "The drive can't read one spot of this disc. Clean it and try again; titles already ripped are kept." % tid
                               + (' ' + SALV_NOTE if os.path.isdir(os.path.join(stage, '.discfiles-map')) else ''))
        if os.path.basename(f) != want:
            os.replace(f, want_path)
            f = want_path
        own_like(f, share)
        size = os.path.getsize(f)
        append_line(DONE_TITLES, '%s|%d' % (want, size))
        drop_copy(stage)                         # a copy Method 2 began before Method 1 did it after all
        row.update(status='done', pct=100, eta=0, secs=round(secs), gb=round(size / 2**30, 1))
        if t.get('gap'):
            row['note'] = t['gap']
            gaps.append(t['gap'] if len(ids) == 1 else 'title %d: %s' % (i, t['gap']))
            notify('A small gap in the movie', '%s: the disc has a damaged spot, so %s. The rest is fine.' % (disc['name'], gaps[-1]))
        if not probed['ok']:
            try:
                probed['ok'] = apply_probe(f, d, tid, disc_f, final=True)
            except Exception:
                pass
        if secs > 1:
            row['mbps'] = round(size / 2**20 / secs, 1)
        add_event('ok', 'Title %d/%d ripped: %.1f GB in %s' % (i, len(ids), size / 2**30, fmt_time(secs)))
        made.append({'name': want, 'dur': t['dur'], 'id': tid})
        if films:
            made[-1]['film'] = i
        done_bytes += expect
        early()
    early()
    R.verbose = False
    if plan.get('split') and made:
        cut = []
        for n, one in enumerate(made):
            eps = split_episodes(stage, one, label)
            if n < len(rows):
                rows[n]['note'] = 'cut into %d episodes' % len(eps)
            cut += eps
        made = cut
    d.update(pct=100, eta=0)
    job = {'label': label, 'name': disc['name'], 'kind': kind, 'poster': d['poster'], 'files': made, 'ripped': now_str()}
    if home:
        job.update(mode='clips', discLabel=vol)
    elif films:
        job['films'] = {str(f['n']): f['pick'] for f in d['films'] if f.get('pick') and any(m.get('film') == f['n'] for m in made)}
    elif shorts:
        job['shorts'] = shorts
    elif kind == 'Movie':
        pick = d.get('pick')
        if pick:                             # you picked the film: its name and year are used as they are
            job.update(pick=pick, name=pick['name'])
            if pick.get('year'):
                job['year'] = pick['year']
            add_event('info', 'Filing it as %s%s, your pick' % (pick['name'], ' (%d)' % pick['year'] if pick.get('year') else ''))
        else:
            look = movie_base(info['name']) if two else paren_edition(info['name'])[0]
            look, yr = split_year(look)          # some discs carry the year in their title: 'Name (2025)'
            yr = yr or movie_year(look, max([m['dur'] for m in made] or [0]))
            if yr:
                job['year'] = yr
                add_event('debug', '%s is from %d' % (look, yr))
        if two:
            job.update(twoDisc=True, vol=vol, discNo=info['disc'])
    job['log'] = job_log_id('rip')
    if made or not filed_early:
        with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as fh:
            json.dump(job, fh)
    append_line(RIPPED_FILE, disc_id)
    took = fmt_time(time.time() - t0)
    if made or not filed_early:
        SORT_Q.put(stage)
        add_event('ok', "Finished ripping '%s' in %s. Filing it for Jellyfin." % (disc['name'], took))
    else:                                         # every movie was already sent off to be filed
        try:
            os.rmdir(stage)
        except Exception:
            pass
        add_event('ok', "Finished ripping '%s' in %s. Every movie on it was already sent to be filed." % (disc['name'], took))
    add_history('rip', label, 'Ripped %d title(s) in %s' % (len(made) + filed_early, took) + (' (damaged disc: %s)' % '; '.join(gaps) if gaps else ''), d['poster'])
    S['message'] = 'Ejecting'
    eject()
    notify('Disc done', '%s is ripped (%s). Insert the next disc.' % (disc['name'], took))
    S['discsDone'] += 1


def already_ripped(disc_id, home=False):
    if disc_id in read_lines(RIPPED_FILE):
        return True
    if home:
        return False
    lab = disc_id.split('|')[0]
    return lab in [x.split('|')[0] for x in read_lines(PC_LABELS)]


# ---------------- cool-down between long rips ----------------
# A Blu-ray drive that rips for hours on end runs hot, and a hot drive misreads the hardest parts of a 4K disc.
# After a long rip, the next disc waits until the drive has rested (Settings -> Cool-down; Start now skips it).
COOL_FILE = os.path.join(DATA, 'last-long-rip.json')
COOL_UNIT = float(os.environ.get('RS_COOL_UNIT', '60'))           # seconds per minute (tests shrink it)
COOL_MIN_RIP = float(os.environ.get('RS_COOL_MIN_RIP', '1200'))   # only rips longer than this need a rest
COOL_NOTE = {'noted': None}


def cool_minutes():
    try:
        return int(get_settings().get('cooldown', 20))
    except Exception:
        return 20


def cool_left():
    mins = cool_minutes()
    if mins <= 0:
        return 0
    try:
        with open(COOL_FILE, encoding='utf-8') as f:
            end = float(json.load(f).get('end', 0))
    except Exception:
        return 0
    return max(0, int(end + mins * COOL_UNIT - time.time()))


def note_long_rip(secs):
    if secs >= COOL_MIN_RIP:
        try:
            with open(COOL_FILE, 'w', encoding='utf-8') as f:
                json.dump({'end': time.time(), 'secs': int(secs)}, f)
        except Exception:
            pass


def rip_loop():
    add_event('info', 'Rip Station started on the NAS - watching drive ' + DRIVE)
    clear_old_copies()
    handled = last_seen = None
    empty = 0
    stopped = set()          # discs stopped or failed: never start again by themselves while they stay in
    while not R.quit:
        S['beat'] = now_str()
        while True:
            try:
                c = CMDS.get_nowait()
            except queue.Empty:
                break
            if c == 'start':
                S['auto'] = True; add_event('info', 'Auto-rip turned on')
            elif c == 'pause':
                S['auto'] = False; add_event('info', 'Auto-rip paused')
            elif c == 'eject':
                add_event('info', 'Ejecting the disc'); eject()
            elif c == 'force':
                R.force = True
        if not MAKEMKV:
            S.update(phase='error', error={'text': "MakeMKV isn't installed in this container.", 'at': now_str()})
            time.sleep(3); continue
        if DRIVE.startswith('/dev/sr') and not os.path.exists('/sys/block/' + os.path.basename(DRIVE)):
            find_drive()                         # plugged in again under another name
        if not drive_present():
            S.update(phase='error', disc=None, volume=None,
                     error={'text': "The NAS doesn't see the Blu-ray drive (%s). Check that its USB cable is plugged into the NAS." % DRIVE, 'at': now_str()})
            time.sleep(3); continue
        if S['phase'] == 'error':
            S.update(phase='waiting', error=None)

        did = get_disc_id()
        if not did:
            empty += 1
            if empty >= 3:                       # really empty (not a hiccup while the drive spins up)
                handled = last_seen = None
                stopped.clear()
            R.force = False
            S.update(volume=None, idle=None, disc=None, cool=cool_left() or None)
            if S['auto']: S.update(phase='waiting', message='Waiting for a disc')
            else: S.update(phase='paused', message='Paused')
            time.sleep(2); continue
        empty = 0
        stable = (did == last_seen)
        last_seen = did
        S['volume'] = did.split('|')[0]
        go = False
        lab = did.split('|')[0]
        if did != handled and stable and lab in stopped and not R.force:
            handled = did                        # same disc read slightly differently: still stopped
        if did != handled and stable:
            if R.force:
                go = True
            elif not S['auto']:
                S.update(phase='disc', idle='paused', disc=None)
            elif already_ripped(did, bool(get_settings().get('homevideo')) or is_recordable(did)):
                S.update(phase='disc', idle='already', disc=None)
            else:
                go = True
        elif did == handled and R.force:
            go = True
        if go and not R.force:
            left = cool_left()
            if left > 0:
                S.update(phase='disc', idle='cooling', disc=None, cool=left)
                if COOL_NOTE['noted'] != did:
                    COOL_NOTE['noted'] = did
                    add_event('info', 'Letting the drive cool down: %s starts by itself in %d min (Start now skips the wait)' % (lab, -(-left // 60)))
                time.sleep(2); continue
        S['cool'] = None
        if not go:
            time.sleep(2); continue
        R.force = False
        R.eject_after = False
        R.stuck = False
        handled = did
        rip_t = time.time()
        job_log_start('rip', lab)
        job_log_write('[INFO ] Disc in the drive: %s (disc id %s)' % (lab, did))
        try:
            rip_any(did)
            S.update(phase='disc', idle='ripped', disc=None, message='')
        except Cancelled:
            stopped.add(lab)
            add_event('warn', 'Rip stopped: ' + lab)
            notify('Rip stopped', '%s: the rip was stopped.' % lab, 'info')
            S.update(phase='disc', idle='cancelled', disc=None, decision=None, message='')
            if R.eject_after:
                add_event('info', 'Ejecting the disc')
                eject()
        except Exception as e:
            stopped.add(lab)
            if R.stuck:
                eject()
            msg = str(e)
            add_event('error', 'Rip problem: ' + msg)
            add_history('error', did.split('|')[0], msg, (S.get('disc') or {}).get('poster'))
            notify('Rip problem', '%s: %s' % (did.split('|')[0], msg))
            S.update(phase='disc', idle='failed', disc=None, decision=None, message='', error={'text': msg, 'at': now_str()})
        finally:
            R.verbose = False
            R.cancel = False
            EP['ctx'] = None
            note_long_rip(time.time() - rip_t)
            job_log_write('[INFO ] Done with the disc after %s' % fmt_time(time.time() - rip_t))
            job_log_end('rip')
        time.sleep(2)


# ---------------- family discs: any CD or DVD you recorded yourself (videos, photos, music) ----------------
# Everything from these discs goes to the Home Stuff share: Videos, Photos and Music.
FAKE_ISO     = os.environ.get('RS_FAKE_ISO', '')        # test hooks
FAKE_MOUNT   = os.environ.get('RS_FAKE_MOUNT', '')
FAKE_STATUS  = os.environ.get('RS_FAKE_STATUS', '')
FAKE_TOC     = os.environ.get('RS_FAKE_TOC', '')
FAKE_PROFILE = os.environ.get('RS_FAKE_PROFILE', '')
MNT = '/tmp/rs-disc'
CHUNK = 8 * 2**20
VCD_SECTOR = 2324                                       # video sectors on a Video CD (Mode 2 Form 2) hold 2324 bytes
VCD_CHUNK = 1000                                        # sectors per read on a Video CD
CDDA_SECTOR = 2352
HOME_KINDS = ('Home video', 'Music CD', 'Photos and files')
PROFILES = {0x08: 'CD-ROM', 0x09: 'CD-R', 0x0A: 'CD-RW', 0x10: 'DVD-ROM', 0x11: 'DVD-R', 0x12: 'DVD-RAM', 0x13: 'DVD-RW',
            0x14: 'DVD-RW', 0x15: 'DVD-R DL', 0x16: 'DVD-R DL', 0x1A: 'DVD+RW', 0x1B: 'DVD+R', 0x2A: 'DVD+RW DL',
            0x2B: 'DVD+R DL', 0x40: 'BD-ROM', 0x41: 'BD-R', 0x42: 'BD-R', 0x43: 'BD-RE'}
RECORDABLE = set(PROFILES) - {0x08, 0x10, 0x40}
PROF_CACHE = {}


def is_recordable(did):
    if did not in PROF_CACHE:
        PROF_CACHE.clear()
        PROF_CACHE[did] = disc_profile()
    return PROF_CACHE[did] in RECORDABLE
GENERIC_LABELS = {'DVDVIDEO', 'DVDVR', 'DVDRAM', 'DVD', 'DVDR', 'DVDRW', 'DVDROM', 'DISC', 'CDROM', 'CDR', 'CDRW', 'NONAME',
                  'VIDEOCD', 'SVCD', 'VCD', 'UNTITLED', 'MYDISC', 'NEWVOLUME', 'DATA', 'VIDEO', 'VIDEOTS', 'AUDIOCD', 'UDF',
                  'RECORDING', 'ISOIMAGE', 'NEW', 'VOLUME', 'LABEL', 'MYDVD', 'MYVIDEO', 'MYVIDEOS', 'DVDDISC', 'CDROMDISC',
                  'PICTURES', 'PHOTOS', 'MYPICTURES', 'MYPHOTOS', 'MUSIC', 'MYMUSIC', 'BACKUP', 'FILES', 'MYFILES', 'AUDIO',
                  'UDFVOLUME', 'STORAGELABSUDFVOLUME', 'DVDVIDEORECORDER', 'MYDISC1', 'NEWDISC', 'NEWFOLDER', 'DVDROMDISC'}
PHOTO_EXT = set('jpg jpeg jpe png gif bmp tif tiff heic heif webp raw cr2 cr3 nef arw dng orf rw2 srw pef psd'.split())
VIDEO_EXT = set('mpg mpeg mpe m2v mp4 m4v mov qt avi wmv mkv m2ts mts ts vob 3gp 3g2 flv webm dv asf divx rm rmvb mod tod vro'.split())
MUSIC_EXT = set('mp3 wma wav flac m4a aac ogg oga opus aif aiff ape mid midi m3u wpl'.split())
JUNK = {'thumbs.db', 'desktop.ini', 'autorun.inf', '.ds_store', 'ehthumbs.db', 'picasa.ini', '.picasa.ini'}
# camcorder/recorder file types Jellyfin doesn't know by their original extension
RENAME_EXT = {'.mod': '.mpg', '.tod': '.m2ts', '.vro': '.mpg'}
FINALIZE_HINT = ("If you recorded this disc yourself, it may be blank, or it may not have been finalized: "
                 "put it back in the camera or recorder that made it and choose Finalize, then try again.")


def path_size(p):
    if os.path.isdir(p):
        tot = 0
        for r, _d, fs in os.walk(p):
            for f in fs:
                try: tot += os.path.getsize(os.path.join(r, f))
                except Exception: pass
        return tot
    try:
        return os.path.getsize(p)
    except Exception:
        return 0


def own_tree(top, share):
    own_like(top, share)
    for r, ds, fs in os.walk(top):
        for x in ds + fs:
            own_like(os.path.join(r, x), share)


def home_dir(cat):
    """The Videos / Photos / Music folder inside Home Stuff (whatever capital letters it was made with)."""
    try:
        for d in os.listdir(HOMEV):
            if d.lower() == cat.lower() and os.path.isdir(os.path.join(HOMEV, d)):
                return os.path.join(HOMEV, d)
    except Exception:
        pass
    return os.path.join(HOMEV, cat)


def file_category(rel):
    """Videos / Photos / Music for a file from a disc, None for junk, '' for anything else."""
    base = os.path.basename(rel).lower()
    if base in JUNK or base.startswith('._') or base.endswith('.cda'):
        return None
    ext = os.path.splitext(base)[1].lstrip('.')
    if ext in PHOTO_EXT:
        return 'Photos'
    if ext in VIDEO_EXT:
        return 'Videos'
    if ext in MUSIC_EXT:
        return 'Music'
    return ''


# ---- what the drive says about the disc ----
def disc_status():
    """100 = music CD, 105 = music + data, 101-104 = data."""
    if FAKE_STATUS:
        return int(FAKE_STATUS)
    if FAKE_DISC:
        return -1
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
    except Exception:
        return -1
    try:
        return fcntl.ioctl(fd, CDROM_DISC_STATUS, 0)
    except Exception:
        return -1
    finally:
        os.close(fd)


def scsi_read(cdb_bytes, length):
    """Sends one read-type SCSI command to the drive. Returns the reply bytes, or None."""
    try:
        import ctypes

        class SgIoHdr(ctypes.Structure):
            _fields_ = [('interface_id', ctypes.c_int), ('dxfer_direction', ctypes.c_int), ('cmd_len', ctypes.c_ubyte),
                        ('mx_sb_len', ctypes.c_ubyte), ('iovec_count', ctypes.c_ushort), ('dxfer_len', ctypes.c_uint),
                        ('dxferp', ctypes.c_void_p), ('cmdp', ctypes.c_void_p), ('sbp', ctypes.c_void_p),
                        ('timeout', ctypes.c_uint), ('flags', ctypes.c_uint), ('pack_id', ctypes.c_int),
                        ('usr_ptr', ctypes.c_void_p), ('status', ctypes.c_ubyte), ('masked_status', ctypes.c_ubyte),
                        ('msg_status', ctypes.c_ubyte), ('sb_len_wr', ctypes.c_ubyte), ('host_status', ctypes.c_ushort),
                        ('driver_status', ctypes.c_ushort), ('resid', ctypes.c_int), ('duration', ctypes.c_uint),
                        ('info', ctypes.c_uint)]
        cdb = (ctypes.c_ubyte * len(cdb_bytes))(*cdb_bytes)
        buf = (ctypes.c_ubyte * length)()
        sense = (ctypes.c_ubyte * 32)()
        h = SgIoHdr()
        h.interface_id = ord('S')
        h.dxfer_direction = -3
        h.cmd_len = len(cdb_bytes)
        h.mx_sb_len = 32
        h.dxfer_len = length
        h.dxferp = ctypes.cast(buf, ctypes.c_void_p)
        h.cmdp = ctypes.cast(cdb, ctypes.c_void_p)
        h.sbp = ctypes.cast(sense, ctypes.c_void_p)
        h.timeout = 10000
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, 0x2285, h)
        finally:
            os.close(fd)
        if h.status != 0 or h.host_status != 0 or h.driver_status not in (0,):
            return None
        return bytes(buf)
    except Exception:
        return None


FAKE_CSS = os.environ.get('RS_FAKE_CSS', '')


def dvd_has_css():
    """True for a DVD with shop copy protection (CSS), False for one without (home recordings), None if unknown."""
    if FAKE_CSS:
        return FAKE_CSS == '1'
    if FAKE_DISC:
        return None
    # READ DISC STRUCTURE, format 01h (copyright information): byte 4 is the protection type, 0 = none
    r = scsi_read([0xAD, 0, 0, 0, 0, 0, 0, 0x01, 0, 8, 0, 0], 8)
    if not r:
        return None
    return r[4] != 0


def disc_profile():
    """The kind of blank the disc is (DVD-R, CD-RW, pressed DVD...), asked from the drive. None if it won't say."""
    if FAKE_PROFILE:
        return int(FAKE_PROFILE, 0)
    if FAKE_DISC:
        return None
    try:
        import ctypes

        class SgIoHdr(ctypes.Structure):
            _fields_ = [('interface_id', ctypes.c_int), ('dxfer_direction', ctypes.c_int), ('cmd_len', ctypes.c_ubyte),
                        ('mx_sb_len', ctypes.c_ubyte), ('iovec_count', ctypes.c_ushort), ('dxfer_len', ctypes.c_uint),
                        ('dxferp', ctypes.c_void_p), ('cmdp', ctypes.c_void_p), ('sbp', ctypes.c_void_p),
                        ('timeout', ctypes.c_uint), ('flags', ctypes.c_uint), ('pack_id', ctypes.c_int),
                        ('usr_ptr', ctypes.c_void_p), ('status', ctypes.c_ubyte), ('masked_status', ctypes.c_ubyte),
                        ('msg_status', ctypes.c_ubyte), ('sb_len_wr', ctypes.c_ubyte), ('host_status', ctypes.c_ushort),
                        ('driver_status', ctypes.c_ushort), ('resid', ctypes.c_int), ('duration', ctypes.c_uint),
                        ('info', ctypes.c_uint)]
        cdb = (ctypes.c_ubyte * 10)(0x46, 0x02, 0, 0, 0, 0, 0, 0, 8, 0)      # GET CONFIGURATION, header only
        buf = (ctypes.c_ubyte * 8)()
        sense = (ctypes.c_ubyte * 32)()
        h = SgIoHdr()
        h.interface_id = ord('S')
        h.dxfer_direction = -3                                             # from the drive
        h.cmd_len = 10
        h.mx_sb_len = 32
        h.dxfer_len = 8
        h.dxferp = ctypes.cast(buf, ctypes.c_void_p)
        h.cmdp = ctypes.cast(cdb, ctypes.c_void_p)
        h.sbp = ctypes.cast(sense, ctypes.c_void_p)
        h.timeout = 10000
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, 0x2285, h)                                      # SG_IO
        finally:
            os.close(fd)
        if h.status != 0 or h.host_status != 0:
            return None
        prof = (buf[6] << 8) | buf[7]
        return prof or None
    except Exception:
        return None


def read_toc():
    """The track list of a CD: {'tracks': [{'n', 'lba', 'data'}], 'leadout'}."""
    if FAKE_TOC:
        with open(FAKE_TOC) as f:
            return json.load(f)
    fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
    try:
        hdr = fcntl.ioctl(fd, 0x5305, b'\0\0')                              # CDROMREADTOCHDR
        first, last = hdr[0], hdr[1]

        def entry(n):
            buf = fcntl.ioctl(fd, 0x5306, struct.pack('BBBxiB3x', n, 0, 1, 0, 0))    # CDROMREADTOCENTRY, LBA
            _t, adrctrl, _f, lba, _dm = struct.unpack('BBBxiB3x', buf)
            return lba, bool((adrctrl >> 4) & 4)
        tracks = []
        for n in range(first, last + 1):
            lba, data = entry(n)
            tracks.append({'n': n, 'lba': lba, 'data': data})
        return {'tracks': tracks, 'leadout': entry(0xAA)[0]}
    finally:
        os.close(fd)


def last_session_start():
    """Start of the last recording session on a multi-session CD-R (0 for everything else)."""
    if FAKE_ISO or FAKE_DISC:
        return 0
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
    except Exception:
        return 0
    try:
        buf = fcntl.ioctl(fd, 0x5310, struct.pack('iBB2x', 0, 0, 1))        # CDROMMULTISESSION, LBA
        lba, _xa, _fmt = struct.unpack('iBB2x', buf)
        return max(0, lba)
    except Exception:
        return 0
    finally:
        os.close(fd)


# ---- reading the files on a disc (three ways: mount it, read ISO 9660 directly, or 7-Zip) ----
class IsoReader:
    """Reads the ISO 9660 file system (with Joliet long names and Video CD tracks) straight from the disc."""
    SECTOR = 2048

    def __init__(self, src):
        self.src = src
        self.fd = os.open(src, os.O_RDONLY)
        self.pvd = self.joliet = None
        try:
            starts = [0]
            s = last_session_start()
            if s:
                starts.insert(0, s)
            for base in starts:
                for lba in range(base + 16, base + 40):
                    b = self.read(lba, 1)
                    if b[1:6] != b'CD001' or b[0] == 255:
                        break
                    if b[0] == 1 and self.pvd is None:
                        self.pvd = b
                    if b[0] == 2 and b[88:91] in (b'%/@', b'%/C', b'%/E') and self.joliet is None:
                        self.joliet = b
                if self.pvd is not None:
                    break
        except Exception:
            pass
        if self.pvd is None:
            self.close()
            raise ValueError('no ISO 9660 file system on the disc')

    def close(self):
        try: os.close(self.fd)
        except Exception: pass

    def read(self, lba, n):
        want = n * self.SECTOR
        data = os.pread(self.fd, want, lba * self.SECTOR)
        if len(data) < want:
            raise IOError('could not read sector %d' % lba)
        return data

    @staticmethod
    def _root(vd):
        return struct.unpack_from('<I', vd, 156 + 2)[0], struct.unpack_from('<I', vd, 156 + 10)[0]

    def listdir(self, lba, size, joliet):
        out = []
        n = max(1, (size + self.SECTOR - 1) // self.SECTOR)
        data = self.read(lba, n)
        pos = 0
        while pos < len(data):
            ln = data[pos]
            if ln == 0:                                   # records never cross a sector boundary
                pos = (pos // self.SECTOR + 1) * self.SECTOR
                continue
            rec = data[pos:pos + ln]
            pos += ln
            if len(rec) < 34:
                break
            ext = struct.unpack_from('<I', rec, 2)[0]
            dlen = struct.unpack_from('<I', rec, 10)[0]
            flags = rec[25]
            nlen = rec[32]
            raw = rec[33:33 + nlen]
            if nlen == 1 and raw in (b'\x00', b'\x01'):
                continue
            name = raw.decode('utf-16-be', 'replace') if joliet else raw.decode('latin-1', 'replace')
            name = name.split(';')[0]
            if not (flags & 2) and name.endswith('.'):
                name = name[:-1]
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', name)
            if name in ('', '.', '..'):
                continue
            su = rec[33 + nlen + (1 if nlen % 2 == 0 else 0):]
            form2 = False
            if len(su) >= 14 and su[6:8] == b'XA':
                form2 = bool(struct.unpack_from('>H', su, 4)[0] & 0x1000)
            if out and out[-1].get('more') and out[-1]['name'] == name:   # a file over 4 GB is stored in parts
                out[-1]['extents'].append((ext, dlen))
                out[-1]['size'] += dlen
                out[-1]['more'] = bool(flags & 0x80)
                continue
            out.append({'name': name, 'dir': bool(flags & 2), 'lba': ext, 'size': dlen, 'form2': form2,
                        'extents': [(ext, dlen)], 'more': bool(flags & 0x80)})
        return out

    def walk(self, joliet=None):
        use_j = (self.joliet is not None) if joliet is None else joliet
        lba, size = self._root(self.joliet if use_j else self.pvd)
        stack, seen = [('', lba, size)], set()
        while stack:
            rel, l, s = stack.pop()
            if l in seen:
                continue
            seen.add(l)
            for e in self.listdir(l, s, use_j):
                p = (rel + '/' + e['name']) if rel else e['name']
                if e['dir']:
                    stack.append((p, e['lba'], e['size']))
                else:
                    e['path'] = p
                    yield e

    def top_names(self):
        lba, size = self._root(self.pvd)
        return [e['name'] for e in self.listdir(lba, size, False)]

    def reader(self, e):
        """read(i) -> the i-th 8 MB piece of a normal file."""
        def read(i):
            off, want = i * CHUNK, min(CHUNK, e['size'] - i * CHUNK)
            out = b''
            base = 0
            for lba, ln in e['extents']:
                if off < base + ln and want > 0:
                    a = off - base
                    take = min(ln - a, want)
                    got = os.pread(self.fd, take, lba * self.SECTOR + a)
                    if len(got) < take:
                        raise IOError('short read in %s' % e['path'])
                    out += got
                    off += take
                    want -= take
                base += ln
            return out
        return read


def mount_disc():
    if FAKE_MOUNT:
        return FAKE_MOUNT if os.path.isdir(FAKE_MOUNT) else None
    if FAKE_DISC:
        return None
    umount_disc()
    os.makedirs(MNT, exist_ok=True)
    for fs in (None, 'udf'):
        if R.cancel:
            return None
        t0 = time.time()
        code, _out = run_proc(['mount', '-o', 'ro'] + (['-t', fs] if fs else []) + [DRIVE, MNT], 45)
        try:
            if code == 0 and os.path.ismount(MNT) and os.listdir(MNT):
                return MNT
        except Exception:
            pass
        umount_disc()
        if code is None or time.time() - t0 > 30:
            break                                   # the disc is struggling: don't keep hammering it
    return None


def umount_disc(lazy=False):
    """lazy: the drive is gone or hangs, so let go of the disc without waiting for it."""
    if FAKE_MOUNT or FAKE_DISC:
        return
    try:
        if lazy or os.path.ismount(MNT):
            subprocess.run(['umount'] + (['-l'] if lazy else []) + [MNT], capture_output=True, timeout=60)
    except Exception:
        pass


def sevenzip():
    return shutil.which('7z') or shutil.which('7zz') or shutil.which('7za') or ''


def sevenzip_names():
    exe = sevenzip()
    if not exe or (FAKE_DISC and not FAKE_ISO):
        return None
    try:
        code, out = run_proc([exe, 'l', '-slt', '-ba', FAKE_ISO or DRIVE], 90)
        if code is None:
            return None
        names = set()
        for line in out.splitlines():
            if line.startswith('Path = '):
                names.add(line[7:].replace('\\', '/').split('/')[0])
        return sorted(names) or None
    except Exception:
        return None


def classify_disc(allow_7z=True):
    """music / bd (Blu-ray or AVCHD) / dvd (DVD-Video) / dvdvr (DVD recorder disc) / vcd / data / unknown."""
    st = disc_status()
    if st in (CDS_AUDIO, CDS_MIXED):
        return {'type': 'music', 'how': 'status %d' % st}
    names, how = None, ''
    mp = mount_disc()
    if mp:
        try:
            names, how = os.listdir(mp), 'mount'
        except Exception:
            names = None
        umount_disc()
    if names is None:
        try:
            rd = IsoReader(FAKE_ISO or DRIVE)
            names, how = rd.top_names(), 'iso'
            rd.close()
        except Exception:
            names = None
    if R.cancel:
        raise Cancelled()
    if names is None and allow_7z:
        names, how = sevenzip_names(), '7z'
    if R.cancel:
        raise Cancelled()
    if names is None:
        return {'type': 'unknown', 'how': 'no readable files (status %d)' % st}
    up = set(n.upper() for n in names)
    if 'BDMV' in up or 'AVCHD' in up:
        t = 'bd'
    elif 'VIDEO_TS' in up:
        t = 'dvd'
    elif 'DVD_RTAV' in up:
        t = 'dvdvr'
    elif 'MPEGAV' in up or 'MPEG2' in up:
        t = 'vcd'
    else:
        t = 'data'
    return {'type': t, 'how': how, 'names': sorted(names)[:20]}


# ---- naming ----
def home_titles(disc):
    """Every clip of 10 seconds or more, without a 'play all' title that strings the others together."""
    t = [x for x in disc['titles'] if x['dur'] >= 10]
    if not t:
        return None
    if len(t) >= 3:
        longest = max(t, key=lambda x: x['dur'])
        rest = sum(x['dur'] for x in t if x is not longest)
        if rest > 0 and abs(longest['dur'] - rest) <= 0.03 * rest + 5:
            add_event('info', 'Skipping title #%d: it plays all the other clips in a row' % longest['id'])
            t = [x for x in t if x is not longest]
    out, seen = [], set()
    for x in t:
        k = (round(x['dur']), x['chapters'], round(x['bytes'] / 2**20))
        if k in seen:
            continue
        seen.add(k)
        out.append(x)
    return {'type': 'Home video', 'titles': out, 'coverage': None}


RECORDER_RE = re.compile(r'(?i)(UDF ?VOLUME|DVD ?VIDEO ?RECORDER|DVDIRECT|STORAGE ?LABS|^SONY|^PANASONIC|^TOSHIBA|^PHILIPS|^LG ?DVD|^JVC|^HITACHI|^SAMSUNG|^MAGNAVOX|^FUNAI|^PIONEER|^DVDR_|^DVD_RW|^DVD-?VR|^DVDRECORDER|_DISC_[0-9A-F]{6,})')


def recorder_label(lab):
    return bool(RECORDER_RE.search(lab or ''))


def home_label(lab):
    lab = (lab or '').strip()
    key = re.sub(r'[\W_]+', '', lab).upper()                  # keeps letters of any language (Hebrew, ...)
    if not key or recorder_label(lab):
        return ''
    if not re.search(r'[^\W\d_]', key):                        # only digits: a date stamp or serial number
        return ''
    if key in GENERIC_LABELS or re.fullmatch(r'(DISC|DVD|CD|VOLUME|VOL|TRACK)\d*', key):
        return ''
    return clean_name(lab)


def next_home_number():
    n = 0
    for base in [HOMEV] + [home_dir(c) for c in ('Videos', 'Photos', 'Music')] + glob.glob(os.path.join(HOMEV, DUP_DIR, '*')):
        try:
            for d in os.listdir(base):
                m = re.match(r'(?i)^Disc (\d+)\b', d)
                if m:
                    n = max(n, int(m.group(1)))
        except Exception:
            pass
    return n + 1


def new_disc_state(vol, kind=''):
    S['disc'] = {'name': vol, 'label': vol, 'kind': kind, 'poster': None, 'started': now_str(), 'titles': [], 'pct': 0,
                 'eta': -1, 'readPct': 0, 'coverage': None, 'minutes': 0, 'gb': 0, 'index': 0, 'count': 0,
                 'show': '', 'season': None, 'discNo': None, 'epRange': '', 'epNote': ''}
    return S['disc']


def new_row(i, label, size, note=''):
    return {'id': i, 'minutes': 0, 'gb': round(size / 2**30, 2), 'status': 'queued', 'pct': 0, 'eta': -1, 'secs': 0,
            'mbps': 0, 'note': note, 'ep': '', 'epName': '', 'label': label}


def home_stage(vol):
    if not os.path.isdir(HOMEV):
        raise RuntimeError("Can't reach the Home Stuff folder on the NAS (%s)" % HOMEV)
    stage = os.path.join(HOMEV, STAGE_DIR, safe_name(vol) + time.strftime(' %Y%m%d-%H%M%S'))
    make_dirs(stage, HOMEV)
    return stage


def finish_home(did, vol, stage, job, t0, what, failed=()):
    own_tree(stage, HOMEV)
    job['log'] = job_log_id('rip')
    with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as fh:
        json.dump(job, fh)
    append_line(RIPPED_FILE, did)
    SORT_Q.put(stage)
    took = fmt_time(time.time() - t0)
    extra = (' - %d could not be read' % len(failed)) if failed else ''
    add_event('warn' if failed else 'ok', "Finished '%s' in %s%s. Filing it in Home Stuff." % (vol, took, extra))
    add_history('rip', job['label'], '%s in %s%s' % (what, took, extra))
    S['message'] = 'Ejecting'
    eject()
    notify('Disc done', '%s: %s (%s)%s. Insert the next disc.' % (job['label'], what.lower(), took, extra))
    S['discsDone'] += 1


# ---- the front door: look at the disc, then send it the right way ----
def rip_any(did):
    vol = did.split('|')[0]
    S.update(phase='reading', message='Checking what kind of disc this is', error=None, decision=None, idle=None)
    new_disc_state(vol)
    R.cancel = False
    recordable = is_recordable(did)
    prof = PROF_CACHE.get(did)
    always = bool(get_settings().get('homevideo'))
    if prof == 0x40 and not always:
        # a shop-bought Blu-ray: nothing to work out, rip it exactly as before
        add_event('debug', 'Disc: BD-ROM')
        return rip_disc(did)
    if R.cancel:
        raise Cancelled()
    cls = classify_disc(allow_7z=(prof is None or recordable or always))
    add_event('debug', 'Disc: %s, contents: %s (%s)%s' % (PROFILES.get(prof, 'type not reported' if prof is None else hex(prof)), cls['type'],
              cls.get('how', ''), (' - ' + ', '.join(cls['names'])) if cls.get('names') else ''))
    t = cls['type']
    if t == 'music':
        return rip_music(did)
    if t in ('vcd', 'dvdvr', 'data'):
        return home_copy(did, cls)
    home = always or recordable
    guess = False
    why = ''
    if recordable:
        why = 'disc you recorded yourself (%s)' % PROFILES.get(prof, 'recordable')
    elif always:
        why = 'family disc (Family disc mode is on)'
    elif t == 'dvd':
        css = dvd_has_css()
        names_up = set(n.upper() for n in cls.get('names') or [])
        add_event('debug', 'DVD copy protection: %s' % {True: 'yes (shop DVD)', False: 'none', None: 'unknown'}[css])
        if css is False and (not home_label(vol) or recorder_label(vol) or 'VIDEO_RM' in names_up):
            home = guess = True
            why = 'DVD recorded at home (no shop copy protection)'
        elif css is False:
            add_event('info', "This DVD has no shop copy protection but is labelled '%s', so it is treated as a movie. "
                              "If it is a family disc, set Family discs to 'every disc' and press Try this disc again." % vol)
    if home:
        add_event('info', 'This is a %s, so it goes to Home Stuff' % why)
    try:
        return rip_disc(did, home=home, home_guess=guess)
    except RuntimeError as e:
        if "couldn't read the disc" in str(e) and (recordable or t == 'unknown'):
            raise RuntimeError(str(e).rstrip() + ' ' + FINALIZE_HINT)
        raise


# ---- Video CDs, DVD recorder discs, and discs of files (photos, videos, music) ----
def _vcd_reader(lba, sectors):
    exe = shutil.which('cd-read')
    if not exe:
        raise RuntimeError("The Video CD reader (cd-read) isn't installed in the container. Restart Rip Station so it can install it.")
    def read(i):
        start = lba + i * VCD_CHUNK
        count = min(VCD_CHUNK, sectors - i * VCD_CHUNK)
        tmp = os.path.join(DATA, 'vcd-chunk.bin')
        try: os.remove(tmp)
        except Exception: pass
        r = subprocess.run([exe, '--cdrom-device=' + DRIVE, '--mode=m2f2', '--start=%d' % start, '--number=%d' % count,
                            '--output-file=' + tmp], capture_output=True, text=True, errors='replace', timeout=900)
        try:
            with open(tmp, 'rb') as f:
                b = f.read()
        except Exception:
            b = b''
        finally:
            try: os.remove(tmp)
            except Exception: pass
        if len(b) != count * VCD_SECTOR:
            raise IOError('Video CD read failed at sector %d (%s)' % (start, (r.stderr or r.stdout or '').strip()[-200:]))
        return b
    return read


def _file_reader(path):
    def read(i):
        with open(path, 'rb') as f:
            f.seek(i * CHUNK)
            return f.read(CHUNK)
    return read


def copy_items(items, rows, d, per_item):
    """Copies each item (read in pieces, three tries each) into place. Returns the list of items that failed."""
    total = sum(it['size'] for it in items)
    done = 0
    failed = []
    start = time.time()
    for it in items:
        row = rows[it['row']]
        d['index'] = it['row'] + 1
        row['status'] = 'ripping'
        make_dirs(os.path.dirname(it['dest']), HOMEV)
        part = it['dest'] + '.partial'
        ok = True
        t_item = time.time()
        got = 0
        with open(part, 'wb') as fo:
            for i in range(it['n']):
                b = err = None
                for _try in range(2):                       # a bad spot rarely reads on a third try; move on
                    poll_cmds_during_rip()
                    if R.cancel:
                        break
                    try:
                        b = it['read'](i)
                        break
                    except Exception as e:
                        err = e
                if R.cancel:
                    break
                if b is None:
                    ok = False
                    add_event('warn', "Couldn't read %s: %s" % (it['name'], err))
                    break
                fo.write(b)
                got += len(b)
                done += len(b)
                el = max(0.001, time.time() - start)
                sp = done / el
                d['pct'] = round(100 * done / max(1, total), 1)
                d['eta'] = round((total - done) / sp) if sp > 0 else -1
                if per_item:
                    el_i = max(0.001, time.time() - t_item)
                    sp_i = got / el_i
                    row.update(pct=round(100 * got / max(1, it['size']), 1), mbps=round(sp_i / 2**20, 1), secs=round(el_i),
                               eta=round((it['size'] - got) / sp_i) if sp_i > 0 else -1)
                else:
                    row.update(pct=d['pct'], eta=d['eta'], mbps=round(sp / 2**20, 1), secs=round(el))
        if R.cancel:
            try: os.remove(part)
            except Exception: pass
            row['status'] = 'cancelled'
            raise Cancelled()
        if not ok:
            try: os.remove(part)
            except Exception: pass
            failed.append(it)
            if per_item:
                row['status'] = 'failed'
            continue
        os.replace(part, it['dest'])
        it['got'] = got
        if per_item:
            row.update(status='done', pct=100, eta=0, gb=round(got / 2**30, 2))
    return failed


def sevenzip_extract(dest, d, row):
    """Last resort for discs the NAS can't open itself (some DVD-RAM / packet-written discs): unpack with 7-Zip."""
    exe = sevenzip()
    if not exe:
        return False
    os.makedirs(dest, exist_ok=True)
    p = subprocess.Popen([exe, 'x', '-y', '-bsp1', '-bso0', '-bse0', '-o' + dest, FAKE_ISO or DRIVE], stdout=subprocess.PIPE)
    R.proc = p
    t0 = time.time()
    try:
        buf = b''
        while True:
            ch = p.stdout.read(64)
            if not ch:
                break
            buf = (buf + ch)[-200:]
            m = re.findall(rb'(\d+)%', buf)
            if m:
                pct = min(100, int(m[-1]))
                el = time.time() - t0
                d['pct'] = pct
                d['eta'] = round(el * (100 - pct) / pct) if pct > 0 else -1
                row.update(pct=pct, eta=d['eta'], secs=round(el))
            poll_cmds_during_rip()
        p.wait()
    finally:
        R.proc = None
        if p.poll() is None:
            try: p.kill()
            except Exception: pass
    if R.cancel:
        raise Cancelled()
    return p.returncode in (0, 1) and any(fs for _r, _d, fs in os.walk(dest))


def home_copy(did, cls):
    t0 = time.time()
    vol = did.split('|')[0]
    kind_txt = {'vcd': 'Video CD', 'dvdvr': 'DVD recorder disc', 'data': 'Disc of files'}[cls['type']]
    d = new_disc_state(vol, 'Home video' if cls['type'] != 'data' else 'Photos and files')
    d['show'] = kind_txt
    d['source'] = kind_txt
    S.update(phase='reading', message='Listing what is on the disc')
    stage = home_stage(vol)
    items, rows = [], []
    mp = rd = None
    mode = 'clips'
    use_7z = False
    try:
        if cls['type'] == 'vcd':
            rd = IsoReader(FAKE_ISO or DRIVE)
            clips = [e for e in rd.walk(joliet=False)
                     if re.match(r'(?i)^(MPEGAV|MPEG2)/', e['path']) and re.search(r'(?i)\.(dat|mpg|mpeg)$', e['path'])]
            clips.sort(key=lambda e: e['path'].upper())
            for n, e in enumerate(clips, 1):
                name = '%s_t%02d.mpg' % (safe_name(vol), n)
                if e['form2']:
                    sectors = (e['size'] + 2047) // 2048
                    items.append({'name': 'clip %d' % n, 'rel': name, 'size': sectors * VCD_SECTOR, 'n': (sectors + VCD_CHUNK - 1) // VCD_CHUNK,
                                  'read': _vcd_reader(e['lba'], sectors)})
                else:
                    items.append({'name': 'clip %d' % n, 'rel': name, 'size': e['size'], 'n': (e['size'] + CHUNK - 1) // CHUNK, 'read': rd.reader(e)})
            if not items:
                raise RuntimeError('No video was found on this Video CD.')
        elif cls['type'] == 'dvdvr' and mount_disc():
            mp = FAKE_MOUNT or MNT
            vro = None
            for r_, _ds, fs in os.walk(mp):
                for f in fs:
                    if f.upper() == 'VR_MOVIE.VRO':
                        vro = os.path.join(r_, f)
            if not vro:
                raise RuntimeError('No recordings were found on this DVD recorder disc.')
            size = os.path.getsize(vro)
            items.append({'name': 'the recordings', 'rel': '%s_t01.mpg' % safe_name(vol), 'size': size, 'n': (size + CHUNK - 1) // CHUNK,
                          'read': _file_reader(vro), 'label': 'All recordings'})
        else:
            mode = 'files'
            files = []
            mp = mount_disc()
            if mp:
                for r_, ds, fs in os.walk(mp):
                    ds.sort()
                    for f in sorted(fs):
                        full = os.path.join(r_, f)
                        try:
                            files.append((os.path.relpath(full, mp).replace(os.sep, '/'), os.path.getsize(full), _file_reader(full)))
                        except Exception:
                            pass
            else:
                try:
                    rd = IsoReader(FAKE_ISO or DRIVE)
                    for e in rd.walk():
                        files.append((e['path'], e['size'], rd.reader(e)))
                except Exception:
                    files = []
                    use_7z = True
            if not use_7z:
                for rel, size, read in sorted(files, key=lambda x: x[0].lower()):
                    cat = file_category(rel)
                    if cat is None or size == 0:
                        continue
                    base, ext = os.path.splitext(rel)
                    items.append({'name': rel, 'cat': cat, 'rel': base + RENAME_EXT.get(ext.lower(), ext), 'size': size,
                                  'n': (size + CHUNK - 1) // CHUNK, 'read': read})
                if not items:
                    raise RuntimeError('This disc has no photos, videos or music on it. ' + FINALIZE_HINT)

        total = sum(it['size'] for it in items)
        if mode == 'files':
            if not use_7z:
                # files that are not photos, videos or music stay with whatever most of the disc is
                counts = collections.Counter(it['cat'] for it in items if it['cat'])
                main = counts.most_common(1)[0][0] if counts else 'Photos'
                for it in items:
                    it['cat'] = it['cat'] or main
                    it['dest'] = os.path.join(stage, 'files', it['cat'], *it['rel'].split('/'))
                    it['row'] = 0
                note = ', '.join('%d %s' % (counts[c], w if counts[c] != 1 else w[:-1]) for c, w in
                                 (('Photos', 'photos'), ('Videos', 'videos'), ('Music', 'songs')) if counts.get(c))
                rows.append(new_row(0, 'Copying the files', total, note or '%d files' % len(items)))
            else:
                rows.append(new_row(0, 'Unpacking the disc', 0))
        else:
            for k, it in enumerate(items):
                it['dest'] = os.path.join(stage, it['rel'])
                it['row'] = k
                rows.append(new_row(k, it.get('label') or 'Clip %d' % (k + 1), it['size']))
        d.update(titles=rows, count=len(rows), gb=round(total / 2**30, 1))
        if use_7z:
            add_event('info', "%s: the NAS can't open this disc directly, unpacking it with 7-Zip" % kind_txt)
        else:
            add_event('info', '%s: %s, %.2f GB' % (kind_txt, rows[0]['note'] if mode == 'files' else '%d clip(s)' % len(items), total / 2**30))
        free = shutil.disk_usage(stage).free
        if total and free < total * 1.05:
            raise RuntimeError('Not enough free space in Home Stuff: need about %.1f GB, %.1f GB free.' % (total / 2**30, free / 2**30))

        S.update(phase='ripping', message='Copying')
        notify('Copying started', '%s: %s, going to Home Stuff.' % (vol, kind_txt.lower()), 'info')
        failed = []
        if use_7z:
            raw = os.path.join(stage, 'raw')
            rows[0]['status'] = 'ripping'
            d['index'] = 1
            if not sevenzip_extract(raw, d, rows[0]):
                raise RuntimeError("This disc's files couldn't be read. " + FINALIZE_HINT)
            found = []
            for r_, _ds, fs in os.walk(raw):
                for f in fs:
                    rel = os.path.relpath(os.path.join(r_, f), raw).replace(os.sep, '/')
                    cat = file_category(rel)
                    if cat is not None and os.path.getsize(os.path.join(r_, f)) > 0:
                        found.append((rel, cat))
            counts = collections.Counter(c for _r, c in found if c)
            main = counts.most_common(1)[0][0] if counts else 'Photos'
            for rel, cat in found:
                base, ext = os.path.splitext(rel)
                dest = os.path.join(stage, 'files', cat or main, *(base + RENAME_EXT.get(ext.lower(), ext)).split('/'))
                make_dirs(os.path.dirname(dest), HOMEV)
                os.replace(os.path.join(raw, *rel.split('/')), dest)
            shutil.rmtree(raw, ignore_errors=True)
            if not found:
                raise RuntimeError('This disc has no photos, videos or music on it. ' + FINALIZE_HINT)
            rows[0].update(status='done', pct=100, eta=0, note='%d files' % len(found))
        else:
            failed = copy_items(items, rows, d, per_item=(mode != 'files'))
            if len(failed) == len(items):
                raise RuntimeError('Nothing on this disc could be read. The disc may be scratched or fading.')
            if mode == 'files':
                rows[0].update(status='done', pct=100, eta=0)
            elif cls['type'] == 'vcd':
                for it in items:
                    if it in failed:
                        continue
                    with open(it['dest'], 'rb') as f:
                        if b'\x00\x00\x01\xba' not in f.read(VCD_SECTOR * 8):
                            add_event('warn', "%s doesn't look like normal Video CD video - check that it plays" % it['name'])
    except BaseException:
        if rd: rd.close()
        umount_disc()
        shutil.rmtree(stage, ignore_errors=True)
        raise
    if rd: rd.close()
    umount_disc()

    d.update(pct=100, eta=0)
    failed_names = [it['name'] for it in failed]
    if mode == 'files':
        made = [{'name': 'files', 'dur': 0, 'id': 0}]
        what = 'Copied the files'
    else:
        made = [{'name': it['rel'], 'dur': 0, 'id': it['row']} for it in items if it not in failed]
        what = 'Copied %d clip%s' % (len(made), '' if len(made) == 1 else 's')
    job = {'label': vol, 'name': vol, 'kind': d['kind'], 'mode': mode, 'discLabel': vol, 'poster': None, 'files': made,
           'ripped': now_str(), 'source': kind_txt, 'failedFiles': failed_names}
    finish_home(did, vol, stage, job, t0, what, failed_names)


# ---- music CDs ----
def mb_discid(toc):
    """The MusicBrainz disc ID for this CD."""
    import hashlib, base64
    audio = [t for t in toc['tracks'] if not t['data']]
    first, last = audio[0]['n'], audio[-1]['n']
    lead = toc['leadout']
    after = [t for t in toc['tracks'] if t['data'] and t['n'] > last]
    if after:
        lead = after[0]['lba'] - 11400
    offs = [0] * 100
    offs[0] = lead + 150
    for t in audio:
        offs[t['n']] = t['lba'] + 150
    s = '%02X%02X' % (first, last) + ''.join('%08X' % o for o in offs)
    dig = hashlib.sha1(s.encode('ascii')).digest()
    return base64.b64encode(dig).decode().replace('+', '.').replace('/', '_').replace('=', '-')


def mb_lookup(toc):
    """Album, artist and track names for a shop-bought CD (exact match only). None for home-made CDs."""
    try:
        did = mb_discid(toc)
        r = http_json('https://musicbrainz.org/ws/2/discid/%s?fmt=json&inc=artists+recordings' % did, timeout=15)
        for rel in r.get('releases') or []:
            media = rel.get('media') or []
            for m in media:
                if not any(dc.get('id') == did for dc in m.get('discs') or []):
                    continue
                artist = ''.join((ac.get('name') or '') + (ac.get('joinphrase') or '') for ac in rel.get('artist-credit') or []).strip()
                album = (rel.get('title') or '').strip()
                if len(media) > 1:
                    album += ' (Disc %s)' % m.get('position', '?')
                titles = {}
                for tr in m.get('tracks') or []:
                    try:
                        titles[int(tr.get('position') or tr.get('number'))] = (tr.get('title') or (tr.get('recording') or {}).get('title') or '').strip()
                    except Exception:
                        pass
                if album:
                    return {'artist': artist or 'Unknown Artist', 'album': album, 'titles': titles}
    except Exception as e:
        add_event('debug', 'No album match for this CD (%s)' % e)
    return None


def fs_name(s):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', s or '')
    return re.sub(r'\s+', ' ', s).strip(' .')[:120] or 'Unknown'


def wav_header(nbytes):
    return (b'RIFF' + struct.pack('<I', 36 + nbytes) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 2, 44100, 176400, 4, 16)
            + b'data' + struct.pack('<I', nbytes))


def rip_track(n, lba, frames, wav, row, d, base_done, total):
    """One CD track to a WAV file. Uses cd-paranoia (careful reader) when it is there, else plain reads."""
    expect = frames * CDDA_SECTOR
    t0 = time.time()
    def show(got):
        el = max(0.001, time.time() - t0)
        row.update(pct=round(100 * got / max(1, expect), 1), secs=round(el), mbps=round(got / 2**20 / el, 1),
                   eta=round((expect - got) * el / got) if got > 0 else -1)
        d['pct'] = round(100 * (base_done + got) / max(1, total), 1)
        tot_el = max(0.001, time.time() - d['_t0'])
        dn = base_done + got
        d['eta'] = round((total - dn) * tot_el / dn) if dn > 0 else -1
    par = shutil.which('cd-paranoia') or shutil.which('cdparanoia')
    if par:
        try: os.remove(wav)
        except Exception: pass
        p = subprocess.Popen([par, '-d', DRIVE, '-q', '-w', str(n), wav], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        R.proc = p
        last_size, last_t = -1, time.time()
        try:
            while p.poll() is None:
                time.sleep(0.5)
                poll_cmds_during_rip()
                sz = path_size(wav)
                if sz != last_size:
                    last_size, last_t = sz, time.time()
                elif time.time() - last_t > 300:
                    add_event('warn', 'Track %d has been stuck for 5 minutes - skipping it' % n)
                    p.kill()
                show(min(expect, max(0, sz - 44)))
        finally:
            R.proc = None
            if p.poll() is None:
                try: p.kill()
                except Exception: pass
        if R.cancel:
            raise Cancelled()
        err = (p.stderr.read() or b'').decode('utf-8', 'replace').strip()[-200:]
        if p.returncode != 0 or path_size(wav) < 44 + expect * 0.98:
            raise IOError('track %d did not read cleanly%s' % (n, (' (' + err + ')') if err else ''))
        return
    exe = shutil.which('cd-read')
    if not exe:
        raise RuntimeError("The music CD reader isn't installed in the container. Restart Rip Station so it can install it.")
    tmp = os.path.join(DATA, 'cdda-chunk.bin')
    got = 0
    with open(wav, 'wb') as fo:
        fo.write(wav_header(expect))
        pos = 0
        while pos < frames:
            poll_cmds_during_rip()
            if R.cancel:
                raise Cancelled()
            cnt = min(750, frames - pos)
            b = b''
            for _try in range(3):
                try: os.remove(tmp)
                except Exception: pass
                subprocess.run([exe, '--cdrom-device=' + DRIVE, '--mode=audio', '--start=%d' % (lba + pos), '--number=%d' % cnt,
                                '--output-file=' + tmp], capture_output=True, timeout=600)
                try:
                    with open(tmp, 'rb') as f:
                        b = f.read()
                except Exception:
                    b = b''
                if len(b) == cnt * CDDA_SECTOR:
                    break
            if len(b) != cnt * CDDA_SECTOR:
                raise IOError('track %d could not be read at %d%%' % (n, 100 * pos // max(1, frames)))
            fo.write(b)
            pos += cnt
            got += len(b)
            show(got)
    try: os.remove(tmp)
    except Exception: pass


def rip_music(did):
    t0 = time.time()
    vol = did.split('|')[0]
    d = new_disc_state('Music CD', 'Music CD')
    d['_t0'] = time.time()
    S.update(phase='reading', message='Reading the track list')
    toc = read_toc()
    audio = [t for t in toc['tracks'] if not t['data']]
    if not audio:
        raise RuntimeError('No music tracks were found on this CD.')
    tracks = []
    for i, t in enumerate(toc['tracks']):
        if t['data']:
            continue
        nxt = toc['tracks'][i + 1] if i + 1 < len(toc['tracks']) else None
        end = toc['leadout'] if not nxt else (nxt['lba'] - 11400 if nxt['data'] else nxt['lba'])
        tracks.append({'n': t['n'], 'lba': t['lba'], 'frames': max(0, end - t['lba'])})
    tracks = [t for t in tracks if t['frames'] >= 75 * 2]
    info = mb_lookup(toc)
    if info:
        d['name'] = '%s - %s' % (info['artist'], info['album'])
        add_event('info', 'This CD is %s' % d['name'])
    else:
        add_event('info', "This CD isn't in the album database, so it will be saved as a numbered Music CD")
    rows = []
    total = sum(t['frames'] * CDDA_SECTOR for t in tracks)
    for k, t in enumerate(tracks):
        title = (info or {}).get('titles', {}).get(t['n'], '')
        t['title'] = title
        rows.append(new_row(k, ('%d. %s' % (t['n'], title)) if title else 'Track %d' % t['n'], t['frames'] * CDDA_SECTOR))
        rows[-1]['minutes'] = round(t['frames'] / 75 / 60)
    mins = round(sum(t['frames'] for t in tracks) / 75 / 60)
    d.update(titles=rows, count=len(rows), minutes=mins, gb=round(total / 2**30, 2), show='Music CD', source='%d tracks' % len(rows))
    add_event('info', 'Music CD: %d tracks, about %d min' % (len(tracks), mins))
    stage = home_stage(vol if vol and vol != 'DISC' else 'Music CD')
    flac = shutil.which('flac')
    S.update(phase='ripping', message='Copying')
    notify('Copying started', '%s: %d tracks, going to Music in Home Stuff.' % (d['name'], len(tracks)), 'info')
    made, failed = [], []
    done = 0
    try:
        for k, t in enumerate(tracks):
            row = rows[k]
            d['index'] = k + 1
            row['status'] = 'ripping'
            leaf = '%02d - %s' % (t['n'], fs_name(t['title'])) if t['title'] else 'Track %02d' % t['n']
            wav = os.path.join(stage, leaf + '.wav')
            try:
                rip_track(t['n'], t['lba'], t['frames'], wav, row, d, done, total)
            except Cancelled:
                raise
            except Exception as e:
                add_event('warn', "Couldn't read track %d: %s" % (t['n'], e))
                try: os.remove(wav)
                except Exception: pass
                row['status'] = 'failed'
                failed.append('track %d' % t['n'])
                done += t['frames'] * CDDA_SECTOR
                if isinstance(e, RuntimeError):
                    raise
                continue
            out = wav
            if flac:
                out = os.path.join(stage, leaf + '.flac')
                tags = ['-T', 'TRACKNUMBER=%d' % t['n']]
                if info:
                    tags += ['-T', 'ARTIST=' + info['artist'], '-T', 'ALBUM=' + info['album'], '-T', 'ALBUMARTIST=' + info['artist']]
                    if t['title']:
                        tags += ['-T', 'TITLE=' + t['title']]
                r = subprocess.run([flac, '-s', '-f', '-5', '-o', out] + tags + [wav], capture_output=True, timeout=900)
                if r.returncode == 0 and path_size(out) > 0:
                    os.remove(wav)
                else:
                    try: os.remove(out)
                    except Exception: pass
                    out = wav
            own_like(out, HOMEV)
            done += t['frames'] * CDDA_SECTOR
            row.update(status='done', pct=100, eta=0, gb=round(path_size(out) / 2**30, 2))
            made.append({'name': os.path.basename(out), 'dur': t['frames'] / 75, 'id': k})
        if not made:
            raise RuntimeError("None of the tracks on this CD could be read. The disc may be scratched or fading.")
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    d.update(pct=100, eta=0)
    d.pop('_t0', None)
    label = d['name'] if info else 'Music CD'
    job = {'label': label, 'name': label, 'kind': 'Music CD', 'mode': 'music', 'discLabel': vol, 'poster': None, 'files': made,
           'ripped': now_str(), 'album': info, 'failedFiles': failed}
    finish_home(did, vol, stage, job, t0, 'Copied %d track%s' % (len(made), '' if len(made) == 1 else 's'), failed)


# ---- filing family discs into Home Stuff ----
def file_home(stage, meta, files, job):
    mode = meta.get('mode') or 'clips'
    def save_meta():
        with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as fh:
            json.dump(meta, fh)

    if mode == 'music':
        music = home_dir('Music')
        alb = meta.get('album')
        if alb:
            dest_dir = os.path.join(music, fs_name(alb['artist']), fs_name(alb['album']))
            shown = '%s - %s' % (alb['artist'], alb['album'])
        else:
            if not meta.get('folder'):
                n = 0
                try:
                    for x in os.listdir(music) + [os.path.basename(g) for g in glob.glob(os.path.join(HOMEV, DUP_DIR, '*', 'Music CD *'))]:
                        m = re.match(r'(?i)^Music CD (\d+)$', x)
                        if m:
                            n = max(n, int(m.group(1)))
                except Exception:
                    pass
                meta['folder'] = 'Music CD %02d' % (n + 1)
                save_meta()
            dest_dir = os.path.join(music, meta['folder'])
            shown = meta['folder']
        for f in files:
            move_verified(os.path.join(stage, f['name']), os.path.join(dest_dir, f['name']), HOMEV, job)
        return 'Added to Music: %s (%d track%s)' % (shown, len(files), '' if len(files) == 1 else 's')

    if not meta.get('folder'):
        num = next_home_number()
        nice = home_label(meta.get('discLabel') or meta['label'])
        meta['num'] = num
        meta['folder'] = 'Disc %02d' % num + (' - ' + nice if nice else '')
        save_meta()
    num, folder = meta['num'], meta['folder']

    if mode == 'files':
        src_root = os.path.join(stage, 'files')
        parts = []
        for cat in ('Videos', 'Photos', 'Music'):
            src = os.path.join(src_root, cat)
            if not os.path.isdir(src):
                continue
            dest = os.path.join(home_dir(cat), folder)
            if os.path.exists(dest):
                raise RuntimeError('Already in Home Stuff: %s/%s' % (cat, folder))
            make_dirs(os.path.dirname(dest), HOMEV)
            add_event('info', 'Filing: %s/%s' % (cat, folder), 'copy')
            try:
                os.rename(src, dest)
            except OSError as e:
                if e.errno != errno.EXDEV:
                    raise
                shutil.copytree(src, dest)
                shutil.rmtree(src, ignore_errors=True)
            own_tree(dest, HOMEV)
            n = sum(len(fs) for _r, _d, fs in os.walk(dest))
            size = path_size(dest)
            job['baseBytes'] += size
            job['doneBytes'] = job['baseBytes']
            job['done'].append({'dest': '%s/%s' % (cat, folder), 'gb': round(size / 2**30, 2), 'mbps': 0})
            word = {'Videos': 'video', 'Photos': 'photo', 'Music': 'song'}[cat]
            parts.append('%d %s%s' % (n, word, '' if n == 1 else 's'))
        job['pct'] = 100
        if not parts:
            raise RuntimeError('The copied files for this disc are missing.')
        return 'Added to Home Stuff: %s (%s)' % (folder, ', '.join(parts))

    dest_dir = os.path.join(home_dir('Videos'), folder)
    for i, f in enumerate(files, 1):
        ext = os.path.splitext(f['name'])[1] or '.mkv'
        move_verified(os.path.join(stage, f['name']), os.path.join(dest_dir, 'Disc %02d - Clip %02d%s' % (num, i, ext)), HOMEV, job)
    return 'Added to Videos: %s (%d clip%s)' % (folder, len(files), '' if len(files) == 1 else 's')


# ---------------- filing finished rips for Jellyfin ----------------
class CopyState:
    cancel = False


CS = CopyState()


def move_verified(src, dest, share, job=None):
    """Move a finished rip to its Jellyfin name. Same folder tree = instant rename; otherwise copy with a size check."""
    if os.path.exists(dest):
        raise RuntimeError('Already on the NAS: ' + dest)
    dest_dir = os.path.dirname(dest)
    made = make_dirs(dest_dir, share)
    size = os.path.getsize(src)
    t0 = time.time()
    cur = {'name': os.path.basename(src), 'dest': os.path.basename(dest), 'pct': 0, 'mbps': 0, 'eta': -1, 'gb': round(size / 2**30, 1)}
    if job is not None:
        job['current'] = cur
        job['destDir'] = dest_dir
    add_event('info', 'Filing: ' + os.path.basename(dest), 'copy')
    try:
        os.rename(src, dest)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        tmp = dest + '.partial'
        ok = False
        try:
            done = 0
            with open(src, 'rb') as fi, open(tmp, 'wb') as fo:
                while True:
                    if CS.cancel:
                        raise RuntimeError('Cancelled')
                    buf = fi.read(8 * 2**20)
                    if not buf:
                        break
                    fo.write(buf)
                    done += len(buf)
                    el = max(0.001, time.time() - t0)
                    sp = done / 2**20 / el
                    cur.update(pct=round(100 * done / max(1, size), 1), mbps=round(sp), eta=round((size - done) / 2**20 / max(0.001, sp)))
                    if job is not None:
                        job['doneBytes'] = job['baseBytes'] + done
                        job['pct'] = round(100 * job['doneBytes'] / max(1, job['totalBytes']), 1)
                        job['mbps'] = cur['mbps']
                        job['eta'] = round((job['totalBytes'] - job['doneBytes']) / 2**20 / max(0.001, sp))
            if os.path.getsize(tmp) != size:
                raise RuntimeError('Copy size mismatch for ' + src)
            os.rename(tmp, dest)
            os.remove(src)
            ok = True
        finally:
            if not ok:
                try: os.remove(tmp)
                except Exception: pass
                for dd in made:
                    try: os.rmdir(dd)
                    except Exception: pass
    own_like(dest, share)
    el = max(0.001, time.time() - t0)
    cur.update(pct=100, eta=0)
    if job is not None:
        job['baseBytes'] += size
        job['doneBytes'] = job['baseBytes']
        job['pct'] = round(100 * job['doneBytes'] / max(1, job['totalBytes']), 1)
        job['done'].append({'dest': os.path.basename(dest), 'gb': round(size / 2**30, 1), 'mbps': round(size / 2**20 / el)})
    add_event('ok', 'Filed %s (%.1f GB)' % (os.path.basename(dest), size / 2**30), 'copy')


# ---------------- two-disc movies (e.g. The Lord of the Rings and The Hobbit extended editions) ----------------
# Some 4K Blu-rays split one film across two discs. With "Two-disc movies" switched on, the first movie disc is ripped
# and kept aside; when the second one is ripped, the halves are joined with mkvmerge (picture, sound and subtitles are
# copied as they are, chapters run straight through) into one file that Jellyfin treats as a single movie.
TWO_FILE = os.path.join(DATA, 'twodisc.json')
EDITION_RE = re.compile(r"(?i)\b(?:extended|ext|special|director'?s|ultimate|theatrical)\b(?:\s+(?:edition|cut|version))?")


class TwoDiscHeld(Exception):
    pass


def two_load():
    try:
        with open(TWO_FILE, encoding='utf-8') as f:
            p = json.load(f)
        if p and os.path.isfile(os.path.join(p['stage'], 'job.json')):
            return p
    except Exception:
        pass
    return None


def two_save(p):
    if p is None:
        try:
            os.remove(TWO_FILE)
        except FileNotFoundError:
            pass
        return
    tmp = TWO_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(p, f)
    os.replace(tmp, TWO_FILE)


def two_public():
    p = two_load()
    return {'on': bool(get_settings().get('twodisc')),
            'pending': {'name': movie_base(p.get('name') or p.get('label')), 'at': p.get('at')} if p else None}


def movie_base(name):
    """A film's name without disc numbers or edition words ('... Extended Edition Disc 1' -> '...')."""
    s = (name or '').replace('_', ' ')
    s = re.sub(r'(?i)[\s-]+(?:dis[ck]\s*\d+|d\d)\s*$', '', s)
    s = re.sub(r'(?i)\bdis[ck]\s*\d+\b', ' ', s)
    s = re.sub(r'(?i)[\s.-]*\b(?:pt|part|p)\.?\s*\d+\s*$', '', s)       # '... (EXT.) PT. 1'
    s = EDITION_RE.sub(' ', s)
    s = re.sub(r'[(\[]\s*[.\s]*[)\]]', ' ', s)                           # '()' left behind by '(EXT.)'
    s = re.sub(r'(?i)\b(?:4k|uhd|ultra hd|blu-?ray)\b', ' ', s)
    return clean_name(s) or clean_name(name or '')


ED_PAREN_RE = re.compile(r"(?i)[(\[][^)\]]*\b(?:extended|ext|director'?s|ultimate|special)\b[^)\]]*[)\]]")


def paren_edition(name):
    """'The Hobbit: An Unexpected Journey (Extended)' -> ('The Hobbit An Unexpected Journey', 'Extended Edition')."""
    if name and ED_PAREN_RE.search(name):
        return movie_base(name), edition_of(ED_PAREN_RE.search(name).group(0))
    return name, None


def split_year(name):
    """'How to Train Your Dragon (2025)' -> ('How to Train Your Dragon', 2025). Only a year in brackets at the end counts."""
    m = re.match(r'^(.*?)\s*\((\d{4})\)\s*$', name or '')
    if m and m.group(1) and 1900 <= int(m.group(2)) <= time.localtime().tm_year + 1:
        return m.group(1).strip(), int(m.group(2))
    return name, None


def edition_of(*texts):
    t = ' '.join(x or '' for x in texts).lower().replace('_', ' ')
    if re.search(r"\bdirector'?s\b", t):
        return "Director's Cut"
    if re.search(r'\btheatrical\b', t):
        return None
    if re.search(r'\bultimate\b', t):
        return 'Ultimate Edition'
    if re.search(r'\bspecial\b', t):
        return 'Special Edition'
    return 'Extended Edition'          # a film split over two discs is almost always the long cut


def _save_job(stage, meta):
    with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh)


def file_two_disc(stage, meta, files, job):
    main = sorted(files, key=lambda f: -f['dur'])[0]
    me = {'stage': stage, 'file': main['name'], 'name': meta.get('name') or meta['label'], 'label': meta['label'],
          'vol': meta.get('vol', ''), 'discNo': meta.get('discNo'), 'year': meta.get('year'), 'pick': meta.get('pick'), 'at': now_str()}
    pend = two_load()
    if not pend or pend['stage'] == stage:
        two_save(me)
        if not meta.get('held'):
            meta['held'] = True
            _save_job(stage, meta)
        raise TwoDiscHeld(movie_base(me['name']))
    first, second = pend, me
    if pend.get('discNo') and me.get('discNo') and int(pend['discNo']) > int(me['discNo']):
        first, second = me, pend
    a = os.path.join(first['stage'], first['file'])
    b = os.path.join(second['stage'], second['file'])
    for p, n in ((a, 1), (b, 2)):
        if not os.path.isfile(p):
            raise RuntimeError('The ripped file of disc %d is missing (%s)' % (n, os.path.basename(p)))
    if not shutil.which('mkvmerge'):
        raise RuntimeError('The joining tool (mkvmerge) is still installing. Press Try again in a minute.')
    n1, n2 = movie_base(first['name']), movie_base(second['name'])
    name = n1 or n2
    pick = first.get('pick') or second.get('pick')       # the film you picked on the page, for either disc
    if pick and pick.get('name'):
        name = title_name(pick['name'])
    elif norm(n1) and norm(n2) and norm(n1) != norm(n2) and norm(n1) not in norm(n2) and norm(n2) not in norm(n1):
        add_event('warn', "The two discs have different names ('%s' and '%s') - joining them in the order they went in" % (n1, n2), 'copy')
    year = ((pick or {}).get('year') if pick and pick.get('name') else None) or first.get('year') or second.get('year') or movie_year(name)
    edition = edition_of(first['name'], first['label'], first.get('vol'), second['name'], second['label'], second.get('vol'))
    ia, ib = mkv_json(a), mkv_json(b)
    ca = collections.Counter(t.get('type') for t in ia.get('tracks', []))
    cb = collections.Counter(t.get('type') for t in ib.get('tracks', []))
    if ca != cb:
        raise RuntimeError("The two discs have different tracks (%s / %s), so they can't be joined into one file" % (dict(ca), dict(cb)))
    da = (ia.get('container', {}).get('properties', {}) or {}).get('duration') or 0
    db = (ib.get('container', {}).get('properties', {}) or {}).get('duration') or 0
    base = '%s (%d)' % (name, int(year)) if year else name
    folder = find_folder(MOVIES, name, year) or (base + id_tag(pick if pick and pick.get('name') else None))
    leaf = base + (' - %s' % edition if edition else '') + '.mkv'
    dest = os.path.join(MOVIES, folder, leaf)
    if os.path.exists(dest):
        raise RuntimeError('Already on the NAS: ' + os.path.join(folder, leaf))
    sa, sb = os.path.getsize(a), os.path.getsize(b)
    free = shutil.disk_usage(MOVIES).free
    if free < (sa + sb) * 1.03:
        raise RuntimeError('Not enough free space to join the discs: needs about %.0f GB, %.0f GB free' % ((sa + sb) * 1.03 / 2**30, free / 2**30))
    work = os.path.join(MOVIES, STAGE_DIR, 'join-' + re.sub(r'[^\w.-]+', '_', base))
    make_dirs(work, MOVIES)
    out = os.path.join(work, 'joined.mkv')
    if os.path.exists(out):
        os.remove(out)
    job.update(kind='join', label=base, name=base, totalBytes=sa + sb, gb=round((sa + sb) / 2**30, 1), _t0=time.time(), step='')
    add_event('info', "Joining disc 1 and disc 2 of '%s' into one movie%s" % (base, ' (%s)' % edition if edition else ''), 'copy')
    t0 = time.time()
    try:
        cmd = ['mkvmerge', '--gui-mode', '-o', out, '--title', base + (' - ' + edition if edition else ''), a, '+', b]

        def p_mm(tail):
            # mkvmerge holds back its own progress lines when its output goes to a pipe, so the size of the
            # file being written is the reliable measure
            try:
                return min(1.0, os.path.getsize(out) / float(sa + sb))
            except Exception:
                return None
        rcs, tail = dv_step(cmd, job, 'Joining the two discs', p_mm, 0, 97, timeout=8 * 3600)
        if rcs[-1] not in (0, 1) or not os.path.exists(out):
            raise RuntimeError('Joining failed: %s' % ' | '.join(tail[-3:]))
        job['step'] = 'Checking the joined file'
        nj = mkv_json(out)
        cn = collections.Counter(t.get('type') for t in nj.get('tracks', []))
        if cn != ca:
            raise RuntimeError('Track check failed after joining: %s, expected %s' % (dict(cn), dict(ca)))
        nd = (nj.get('container', {}).get('properties', {}) or {}).get('duration') or 0
        if da and db and abs(nd - (da + db)) > 10e9:
            raise RuntimeError('Length check failed: disc 1 %s + disc 2 %s, joined %s' % (fmt_time(da / 1e9), fmt_time(db / 1e9), fmt_time(nd / 1e9)))
        chs = (len(ia.get('chapters', [])), len(ib.get('chapters', [])), len(nj.get('chapters', [])))
        own_like(out, MOVIES)
        job['baseBytes'] = 0
        default_to_surround(out)
        move_verified(out, dest, MOVIES, job)
        job['pct'] = 100
        add_event('ok', "Joined '%s': %s + %s = %s%s (%s)" % (base, fmt_time(da / 1e9), fmt_time(db / 1e9), fmt_time(nd / 1e9),
                                                           ', ' + edition if edition else '', fmt_time(time.time() - t0)), 'copy')
        add_event('debug', 'Chapters: disc 1 %d, disc 2 %d, joined %d' % chs, 'copy')
    finally:
        try:
            if os.path.exists(out):
                os.remove(out)
            os.rmdir(work)
        except Exception:
            pass
    other = pend['stage'] if pend['stage'] != stage else None
    two_save(None)
    if other:
        shutil.rmtree(other, ignore_errors=True)
    return 'Added movie: ' + folder


def two_release():
    """'File it on its own': disc 1 is filed as a normal movie and no longer waits for a disc 2."""
    p = two_load()
    two_save(None)
    if not p:
        return
    meta = read_job(p['stage'])
    if meta:
        meta.pop('held', None)
        meta['twoDisc'] = False
        _save_job(p['stage'], meta)
        add_event('info', "Filing '%s' on its own - it no longer waits for a disc 2" % movie_base(p.get('name') or p.get('label')), 'copy')
        SORT_Q.put(p['stage'])


def sort_disc(stage, meta, job):
    """Names the ripped titles for Jellyfin and files them. Returns the text for the 'added' message."""
    label = meta['label']
    info = parse_label(label)
    files = [f for f in meta['files'] if os.path.exists(os.path.join(stage, f['name']))]
    if not files:
        raise RuntimeError('The ripped files for this disc are missing.')
    if meta.get('mode') or meta['kind'] in HOME_KINDS:
        return file_home(stage, meta, files, job)
    if meta.get('shorts'):
        return file_shorts(stage, meta, files, job)
    if meta['kind'] == 'TV show':
        season = int(info['season'] or 1)
        folder, max_ep = season_dir_state(info['name'], season)
        show_folder = folder or info['name']
        show_name = re.sub(r'\s*\(\d{4}\)$', '', show_folder).strip()
        season_dir = os.path.join(TV, show_folder, 'Season %02d' % season)
        if info['disc'] == 1 or (not info['disc'] and max_ep == 0):
            if max_ep > 0:
                raise RuntimeError('Disc 1 of %s season %d, but that season already has episodes on the NAS' % (show_name, season))
            start = 1
        elif max_ep == 0:
            raise RuntimeError('This is disc %s but no earlier episodes of %s season %d are on the NAS. Rip the discs in order.' % (info['disc'], show_name, season))
        else:
            start = max_ep + 1
        ep = start
        parts = episode_parts([f['dur'] for f in files])
        poke = is_pokemon(show_name)                  # Pokémon DVD episodes go in the Pokémon Queue to be upscaled
        got = set_disc_episodes(show_name, season, info['disc'], sum(parts))
        order = list(got[1]) if got else list(range(start, start + sum(parts)))
        queued = 0
        for f, n in zip(files, parts):
            sd = poke and is_sd_file(os.path.join(stage, f['name']), meta)
            tag = DVD_TAG if sd else ''
            mine, order = order[:n], order[n:]
            if n >= 2:
                dest = os.path.join(season_dir, '%s - S%02dE%02d-E%02d%s.mkv' % (show_name, season, mine[0], mine[-1], tag))
            else:
                dest = os.path.join(season_dir, '%s - S%02dE%02d%s.mkv' % (show_name, season, mine[0], tag))
            move_verified(os.path.join(stage, f['name']), dest, TV, job)
            if sd and up_add(dest):
                queued += 1
            ep += n
        if queued:
            add_event('info', '%d %s added to the Pokémon Queue to be upscaled to 1080p on the PC' % (queued, 'episode' if queued == 1 else 'episodes'), 'copy')
        if got:
            return '%s season %d: added episodes %s (disc %d of the set)' % (show_name, season, ep_list_text(got[1]), got[0])
        return '%s season %d: added episodes %d-%d' % (show_name, season, start, ep - 1)
    if 'films' in meta:
        return file_films(stage, meta, files, job)
    if meta.get('twoDisc'):
        return file_two_disc(stage, meta, files, job)
    main = sorted(files, key=lambda f: -f['dur'])[0]
    name, edition = paren_edition(info['name'])       # '(Extended)' on the disc becomes an edition: 'Name (Year) - Extended Edition.mkv'
    name, title_year = split_year(name)               # a year in the disc's own title: 'Name (2025)'
    year = int(meta.get('year') or title_year or 0) or None
    pick = meta.get('pick') or {}
    if pick.get('name'):                              # the film you picked on the page
        name, year = title_name(pick['name']), (int(pick.get('year') or 0) or None)
    existing = find_folder(MOVIES, name, year)        # a remake from another year is a different film
    if existing and not edition:
        raise RuntimeError('A folder for this movie already exists on the NAS: ' + existing)
    base = name
    if year:
        base = '%s (%d)' % (base, year)               # the year keeps Jellyfin from mixing up look-alike titles
    folder = existing or (base + id_tag(pick))
    leaf = base + (' - %s' % edition if edition else '') + '.mkv'
    if os.path.exists(os.path.join(MOVIES, folder, leaf)):
        raise RuntimeError('Already on the NAS: ' + os.path.join(folder, leaf))
    default_to_surround(os.path.join(stage, main['name']))
    move_verified(os.path.join(stage, main['name']), os.path.join(MOVIES, folder, leaf), MOVIES, job)
    return 'Added movie: ' + ID_TAG_RE.sub('', folder)


def file_films(stage, meta, files, job):
    """Files each film of a disc that holds several, under the film you picked for it on the page. Until every one
    is picked, the disc waits in Needs review."""
    picks = meta.get('films') or {}
    missing = [str(f.get('film')) for f in files if not (picks.get(str(f.get('film'))) or {}).get('name')]
    if missing:
        raise RuntimeError('This disc holds %d movies. Pick %s on the page and %s filed.'
                           % (len(meta['files']), 'movie ' + ', '.join(missing) if len(missing) < len(meta['files'])
                              else 'each one', 'it will be' if len(missing) == 1 else 'they will be'))
    plan = []
    for f in files:
        pick = picks[str(f['film'])]
        name, year = title_name(pick['name']), (int(pick.get('year') or 0) or None)
        base = '%s (%d)' % (name, year) if year else name
        existing = find_folder(MOVIES, name, year)
        if existing:
            raise RuntimeError('A folder for movie %s (%s) already exists on the NAS: %s' % (f['film'], base, existing))
        plan.append((f, base + id_tag(pick), base + '.mkv'))
    if len(set(p[1].lower() for p in plan)) < len(plan):
        raise RuntimeError('Two movies on this disc were picked as the same film. Change one of them on the page.')
    done = []
    for f, folder, leaf in plan:
        default_to_surround(os.path.join(stage, f['name']))
        move_verified(os.path.join(stage, f['name']), os.path.join(MOVIES, folder, leaf), MOVIES, job)
        done.append(ID_TAG_RE.sub('', folder))
    return 'Added movies: ' + ', '.join(done)


def read_job(stage):
    try:
        with open(os.path.join(stage, 'job.json'), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def stage_dirs():
    out = []
    for share in (MOVIES, TV, HOMEV):
        base = os.path.join(share, STAGE_DIR)
        if os.path.isdir(base):
            for d in sorted(os.listdir(base)):
                if os.path.isdir(os.path.join(base, d)):
                    out.append(os.path.join(base, d))
    return out


def refresh_lists():
    review = []
    queued = set(SORT_Q.queue)
    cur = (C.get('job') or {}).get('stage')
    for st in stage_dirs():
        meta = read_job(st)
        if not meta or st in queued or st == cur or meta.get('held'):
            continue
        gb = 0.0
        n = 0
        for f in meta.get('files', []):
            p = os.path.join(st, f['name'])
            if os.path.exists(p):
                gb += path_size(p) / 2**30
                n += 1
        if n:
            review.append({'label': meta['label'], 'files': n, 'gb': round(gb, 1), 'error': meta.get('error', ''), 'stage': st,
                           'id': os.path.basename(st), 'movie': meta.get('kind') == 'Movie' and not meta.get('mode') and 'films' not in meta,
                           'name': meta.get('name') or meta['label']})
            if 'films' in meta:                # a disc of several films: one pick for each film still waiting here
                review[-1]['films'] = [{'n': f.get('film'), 'minutes': round((f.get('dur') or 0) / 60),
                                        'pick': (meta['films'].get(str(f.get('film'))) or {}).get('name')}
                                       for f in meta.get('files', []) if os.path.exists(os.path.join(st, f['name']))]
    C['review'] = review
    C['queue'] = [{'label': os.path.basename(s), 'files': len((read_job(s) or {}).get('files', [])), 'poster': (read_job(s) or {}).get('poster')} for s in queued]
    C['nas'] = {'movies': os.path.isdir(MOVIES) and os.access(MOVIES, os.W_OK), 'tv': os.path.isdir(TV) and os.access(TV, os.W_OK),
                'home': os.path.isdir(HOMEV) and os.access(HOMEV, os.W_OK)}


def run_sort_job(stage):
    meta = read_job(stage)
    if not meta:
        return
    t0 = time.time()
    CS.cancel = False
    total = sum(path_size(os.path.join(stage, f['name'])) for f in meta['files'] if os.path.exists(os.path.join(stage, f['name'])))
    job = {'label': meta['label'], 'name': meta.get('name') or meta['label'], 'poster': meta.get('poster'), 'kind': meta['kind'],
           'stage': stage, 'files': len(meta['files']), 'totalBytes': total, 'doneBytes': 0, 'baseBytes': 0,
           'gb': round(total / 2**30, 1), 'pct': 0, 'mbps': 0, 'eta': -1, 'current': None, 'destDir': '', 'done': [], 'started': now_str()}
    C.update(phase='copying', job=job, error=None)
    log_id = job_log_use('copy', meta.get('log'), meta.get('name') or meta['label'])
    if log_id and meta.get('log') != log_id:
        meta['log'] = log_id
        _save_job(stage, meta)
    add_event('info', "Filing '%s' %s (%.1f GB)" % (meta['label'], 'in Home Stuff' if meta.get('mode') else 'for Jellyfin, %d file(s)' % len(meta['files']), total / 2**30), 'copy')
    try:
        try:
            msg = sort_disc(stage, meta, job)
        except TwoDiscHeld as h:
            if not meta.get('heldNoted'):
                meta['held'] = True
                meta['heldNoted'] = True
                _save_job(stage, meta)
                add_event('ok', "Disc 1 of '%s' is ripped and kept aside. Put in disc 2 and the two will be joined into one movie." % h, 'copy')
                add_history('copy', meta['label'], 'Disc 1 of %s kept - waiting for disc 2' % h, meta.get('poster'))
                notify('Disc 1 done', '%s: disc 1 is ripped. Put in disc 2.' % h)
            return
        shutil.rmtree(stage, ignore_errors=True)
        add_event('ok', msg, 'copy')
        job_log_rename('copy', filed_name(msg))
        add_history('copy', meta['label'], '%s (%.1f GB in %s)' % (msg, total / 2**30, fmt_time(time.time() - t0)), meta.get('poster'))
        notify('Added to Home Stuff' if meta.get('mode') else 'Added to Jellyfin', msg)
        after_filed()
        if meta.get('failedFiles'):
            notify('Some files could not be read', '%s: %d file(s) on the disc could not be read: %s' % (meta['label'], len(meta['failedFiles']), ', '.join(meta['failedFiles'][:5])))
    except Exception as e:
        err = str(e)
        meta['error'] = err
        try:
            with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as f:
                json.dump(meta, f)
        except Exception:
            pass
        C['error'] = {'text': '%s: %s' % (meta['label'], err), 'at': now_str()}
        add_event('error', "Could not file '%s': %s (the files are safe on the NAS, see Needs review)" % (meta['label'], err), 'copy')
        add_history('error', meta['label'], err, meta.get('poster'))
        notify('Rip problem', '%s: %s' % (meta['label'], err))
    finally:
        C.update(phase='idle', job=None)
        job_log_end('copy')


def filed_name(msg):
    """The name a filed disc ended up with, from its 'added' message (used to name its log)."""
    msg = str(msg or '')
    for pat in (r'^Added movie: (.+)$', r'^(.+ season \d+): added episodes', r'^Added to [^:]+: (.+?)(?: \([^)]*\))?$'):
        m = re.match(pat, msg)
        if m:
            return m.group(1).strip()
    return ''


COPY_CMDS = queue.Queue()


def movie_to_tv(names):
    """Files discs that went into Movies by mistake as TV episodes. For season discs whose episodes are one long
    video and whose name says the season ('Pokemon Johto Champions D1'). Several names ('a|b') are done in order,
    so disc 1 is filed before disc 2. The video is moved back to a work folder, cut at its chapter marks and filed
    like a new rip (Pokémon DVD episodes go to the Upscaler too)."""
    for name in [n.strip() for n in (names or '').split('|') if n.strip()]:
        try:
            folder = find_folder(MOVIES, name) or (name if os.path.isdir(os.path.join(MOVIES, name)) else None)
            if not folder:
                raise RuntimeError("Can't find '%s' in Movies" % name)
            label = re.sub(r'\s*\(\d{4}\)$', '', folder).strip()
            info = parse_label(label)
            if info['season'] is None:
                raise RuntimeError("its name doesn't say which season it is")
            src_dir = os.path.join(MOVIES, folder)
            vids = sorted(f for f in os.listdir(src_dir) if f.lower().endswith('.mkv') and os.path.isfile(os.path.join(src_dir, f)))
            if len(vids) != 1:
                raise RuntimeError('expected one video in the folder, found %d' % len(vids))
            src = os.path.join(src_dir, vids[0])
            size = os.path.getsize(src)
            stage = stage_path('TV show', label)
            make_dirs(stage, TV)
            want = '%s_t00.mkv' % label
            C.update(phase='copying', job={'label': label, 'name': label, 'poster': None, 'kind': 'TV show', 'stage': stage,
                                           'files': 1, 'totalBytes': size, 'doneBytes': 0, 'baseBytes': 0, 'gb': round(size / 2**30, 1),
                                           'pct': 0, 'mbps': 0, 'eta': -1, 'current': None, 'destDir': stage, 'done': [],
                                           'started': now_str()}, error=None)
            add_event('info', "'%s' is season %d of %s, not a movie: moving it back to be cut into episodes"
                      % (folder, info['season'], info['name']), 'copy')
            move_verified(src, os.path.join(stage, want), TV, C['job'])
            _starts, dur = chapter_starts(os.path.join(stage, want))
            made = split_episodes(stage, {'name': want, 'dur': dur, 'id': 0}, label, status=C)
            try:
                poster = get_poster(info['name'], 'TV show', label, info['season'])
            except Exception:
                poster = None
            with open(os.path.join(stage, 'job.json'), 'w', encoding='utf-8') as fh:
                json.dump({'label': label, 'name': label, 'kind': 'TV show', 'poster': poster, 'files': made,
                           'ripped': now_str(), 'refiled': folder}, fh)
            try:
                os.rmdir(src_dir)
            except Exception:
                pass
            SORT_Q.put(stage)                          # filed in order after this, like a newly ripped disc
        except Exception as e:
            add_event('error', "Could not file '%s' as TV episodes: %s" % (name, e), 'copy')
        finally:
            C.update(phase='idle', job=None)


def move_movie_home(name):
    """Moves a disc that was filed as a movie by mistake into Home Stuff/Videos as 'Disc NN - name'."""
    try:
        folder = find_folder(MOVIES, name) or (name if os.path.isdir(os.path.join(MOVIES, name)) else None)
        if not folder:
            raise RuntimeError("Can't find '%s' in Movies" % name)
        src_dir = os.path.join(MOVIES, folder)
        vids = sorted(f for f in os.listdir(src_dir) if os.path.isfile(os.path.join(src_dir, f)) and not f.startswith('.'))
        if not vids:
            raise RuntimeError("'%s' in Movies has no files in it" % folder)
        num = next_home_number()
        nice = home_label(re.sub(r'\s*\(\d{4}\)$', '', folder))
        dest_name = 'Disc %02d' % num + (' - ' + nice if nice else '')
        dest_dir = os.path.join(home_dir('Videos'), dest_name)
        C.update(phase='copying', job={'label': folder, 'name': folder, 'poster': None, 'kind': 'Home video', 'stage': '',
                                       'files': len(vids), 'totalBytes': sum(os.path.getsize(os.path.join(src_dir, f)) for f in vids),
                                       'doneBytes': 0, 'baseBytes': 0, 'gb': 0, 'pct': 0, 'mbps': 0, 'eta': -1, 'current': None,
                                       'destDir': dest_dir, 'done': [], 'started': now_str()}, error=None)
        add_event('info', "Moving '%s' from Movies to Home Stuff" % folder, 'copy')
        k = 0
        for f in vids:
            ext = os.path.splitext(f)[1]
            if ext.lower() in ('.mkv', '.mp4', '.m2ts', '.mpg', '.avi'):
                k += 1
                leaf = 'Disc %02d - Clip %02d%s' % (num, k, ext)
            else:
                leaf = f
            move_verified(os.path.join(src_dir, f), os.path.join(dest_dir, leaf), HOMEV, C['job'])
        try:
            os.rmdir(src_dir)
        except Exception:
            pass
        msg = 'Moved to Home Stuff: %s (was the movie %s)' % (dest_name, folder)
        add_event('ok', msg, 'copy')
        add_history('copy', folder, msg)
    except Exception as e:
        add_event('error', "Could not move '%s' to Home Stuff: %s" % (name, e), 'copy')
    finally:
        C.update(phase='idle', job=None)


# ---------------- Apple TV version of a 4K disc (Dolby Vision profile 7 -> 8.1) ----------------
# 4K Blu-rays carry Dolby Vision as profile 7: an HDR10 picture plus an enhancement layer in the same video track.
# Apple TV can't play that layer, so it stutters and shows blocks. dovi_tool rewrites the Dolby Vision data as
# profile 8.1 and drops the enhancement layer; the HDR10 picture itself is copied bit for bit, nothing is re-encoded.
# The result goes next to the original as "<name> - Apple TV.mkv", which Jellyfin shows as a second version.
DV_SUFFIX = ' - Apple TV'


def mkv_json(path):
    rc, out = run_proc(['mkvmerge', '-J', path], 600)
    if rc not in (0, 1):
        raise RuntimeError('mkvmerge could not read %s' % os.path.basename(path))
    return json.loads(out[out.index('{'):])


AUDIO_CODEC_RANK = (('truehd', 9), ('dts-hd master', 8), ('flac', 8), ('pcm', 8), ('e-ac-3', 6), ('eac3', 6), ('dts', 5),
                    ('ac-3', 3), ('ac3', 3))


def audio_rank(t):
    """How good a sound track is, from mkvmerge -J: more speakers first, then the better codec."""
    p = t.get('properties') or {}
    codec = (t.get('codec') or '').lower()
    return (int(p.get('audio_channels') or 0), next((r for n, r in AUDIO_CODEC_RANK if n in codec), 1))


def is_commentary(t):
    p = t.get('properties') or {}
    return bool(p.get('flag_commentary')) or 'comment' in (p.get('track_name') or '').lower()


def surround_fix(info):
    """DVDs often list a stereo track first, and MakeMKV marks the first track as the default, so Jellyfin plays
    stereo though 5.1 is there. Returns (number of the audio track to make the default, 1 = first), or None when
    the default is fine: only a same-language, non-commentary track with more speakers takes over."""
    audio = [t for t in info.get('tracks') or [] if t.get('type') == 'audio']
    if len(audio) < 2:
        return None
    cur = next((i for i, t in enumerate(audio) if (t.get('properties') or {}).get('default_track')), 0)
    lang = (audio[cur].get('properties') or {}).get('language') or 'und'
    same = [i for i, t in enumerate(audio) if ((t.get('properties') or {}).get('language') or 'und') == lang
            and not is_commentary(t)]
    if not same:
        return None
    best = max(same, key=lambda i: (audio_rank(audio[i]), -i))
    if best == cur or audio_rank(audio[best])[0] <= audio_rank(audio[cur])[0]:
        return None
    return best + 1


def default_to_surround(path, where='copy'):
    """Makes the best surround track the default one in a finished movie file. Changes only the tracks' flags."""
    if not shutil.which('mkvpropedit') or not path.lower().endswith('.mkv'):
        return False
    try:
        info = mkv_json(path)
        n = surround_fix(info)
        if not n:
            return False
        audio = [t for t in info.get('tracks') or [] if t.get('type') == 'audio']
        cmd = ['mkvpropedit', path]
        for i in range(1, len(audio) + 1):
            cmd += ['--edit', 'track:a%d' % i, '--set', 'flag-default=%d' % (i == n)]
        rc, out = run_proc(cmd, 300)
        if rc not in (0, 1):
            raise RuntimeError((out or '').strip()[-200:])
        p = audio[n - 1].get('properties') or {}
        add_event('info', '%s: %s is now the sound that plays first' % (
            os.path.basename(path), p.get('track_name') or '%d channels' % (p.get('audio_channels') or 0)), where)
        return True
    except Exception as e:
        add_event('debug', "Couldn't set the default sound of %s (%s)" % (os.path.basename(path), e), where)
        return False


def surround_sweep():
    """Once: movies already on the NAS that play stereo first though they have surround (24.15.4)."""
    mark = os.path.join(DATA, 'surround-sweep-done')
    if os.path.exists(mark) or not shutil.which('mkvpropedit') or not os.path.isdir(MOVIES):
        return
    fixed = 0
    for d in sorted(os.listdir(MOVIES)):
        full = os.path.join(MOVIES, d)
        if d.startswith(('.', '#', '@')) or not os.path.isdir(full):
            continue
        for f in sorted(os.listdir(full)):
            if f.lower().endswith('.mkv') and os.path.isfile(os.path.join(full, f)):
                fixed += default_to_surround(os.path.join(full, f), 'app')
    open(mark, 'w').write(now_str() + ' fixed %d\n' % fixed)
    if fixed:
        add_event('ok', '%d movie(s) now play their surround sound first' % fixed, 'app')
        jf_refresh()


def dv_default_duration(ns):
    if not ns:
        return '24000/1001p'
    for fps, spec in ((24000 / 1001, '24000/1001p'), (24.0, '24p'), (25.0, '25p'), (30000 / 1001, '30000/1001p'),
                      (30.0, '30p'), (50.0, '50p'), (60000 / 1001, '60000/1001p'), (60.0, '60p')):
        if abs(1e9 / fps - ns) < 2000:
            return spec
    return '%dns' % ns


def dv_find_movie(name):
    folder = find_folder(MOVIES, name) or (name if os.path.isdir(os.path.join(MOVIES, name)) else None)
    if not folder:
        raise RuntimeError("Can't find '%s' in Movies" % name)
    d = os.path.join(MOVIES, folder)
    mkvs = sorted((f for f in os.listdir(d) if f.lower().endswith('.mkv') and not f.startswith('.')
                   and DV_SUFFIX.lower() not in f.lower()), key=lambda f: -os.path.getsize(os.path.join(d, f)))
    if not mkvs:
        raise RuntimeError("No .mkv file in Movies/%s" % folder)
    return folder, os.path.join(d, mkvs[0])


def dv_step(cmd, job, stage, progress, base, span, stdin=None, pipe_from=None, timeout=6 * 3600):
    """Runs one step, keeping the job's percent up to date. progress() returns 0..1 or None."""
    job['step'] = stage
    procs = []
    if pipe_from:
        p1 = subprocess.Popen(pipe_from, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        procs.append(p1)
        p2 = subprocess.Popen(cmd, stdin=p1.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        p1.stdout.close()
        procs.append(p2)
    else:
        p2 = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        procs.append(p2)
    main = procs[-1]
    t0 = time.time()
    tail = collections.deque(maxlen=30)

    def reader(stream):
        buf = b''
        while True:
            ch = stream.read(256)
            if not ch:
                break
            buf += ch
            parts = re.split(rb'[\r\n]', buf)
            buf = parts.pop()
            for ln in parts:
                if ln.strip():
                    tail.append(ln.decode('utf-8', 'replace'))
    out_stream = main.stderr if pipe_from else main.stdout
    th = threading.Thread(target=reader, args=(out_stream,), daemon=True)
    th.start()
    try:
        while main.poll() is None:
            if CS.cancel or time.time() - t0 > timeout:
                for p in procs:
                    try: p.kill()
                    except Exception: pass
                raise RuntimeError('Stopped' if CS.cancel else 'Took too long')
            try:
                f = progress(tail)
                if f is not None:
                    job['pct'] = round(base + span * max(0.0, min(1.0, f)), 1)
                    el = time.time() - job['_t0']
                    job['eta'] = int(el / (job['pct'] / 100) - el) if job['pct'] > 2 else -1
            except Exception:
                pass
            time.sleep(1)
        th.join(timeout=5)
        for p in procs[:-1]:
            try: p.wait(timeout=30)
            except Exception: pass
        rcs = [p.returncode for p in procs]
        return rcs, list(tail)
    finally:
        for p in procs:
            if p.poll() is None:
                try: p.kill()
                except Exception: pass


def dv_convert(name):
    folder, src = dv_find_movie(name)
    for tool in ('ffmpeg', 'dovi_tool', 'mkvmerge'):
        if not shutil.which(tool):
            raise RuntimeError('%s is not installed in Rip Station yet. It installs on its own a minute after Rip Station starts; try again shortly.' % tool)
    info = mkv_json(src)
    vids = [t for t in info.get('tracks', []) if t.get('type') == 'video']
    if len(vids) != 1:
        raise RuntimeError('Expected one video track, found %d' % len(vids))
    v = vids[0]
    vp = v.get('properties', {})
    size = os.path.getsize(src)
    dur_ns = (info.get('container', {}).get('properties', {}) or {}).get('duration') or 0
    work = os.path.join(MOVIES, STAGE_DIR, 'apple-tv-' + re.sub(r'[^\w.-]+', '_', folder))
    make_dirs(work, MOVIES)
    free = shutil.disk_usage(MOVIES).free
    if free < size * 2.1:
        raise RuntimeError('Not enough free space: needs about %.0f GB, %.0f GB free' % (size * 2.1 / 2**30, free / 2**30))
    base = os.path.splitext(os.path.basename(src))[0]
    dest = os.path.join(os.path.dirname(src), base + DV_SUFFIX + '.mkv')
    hevc = os.path.join(work, 'video-8.1.hevc')
    out = os.path.join(work, 'out.mkv')
    prog = os.path.join(work, 'ffmpeg-progress.txt')
    job = {'label': folder, 'name': folder + ' (Apple TV version)', 'kind': 'convert', 'poster': None, 'files': 1,
           'totalBytes': size, 'doneBytes': 0, 'baseBytes': 0, 'gb': round(size / 2**30, 1), 'pct': 0, 'mbps': 0,
           'eta': -1, 'current': None, 'destDir': os.path.dirname(dest), 'done': [], 'started': now_str(), 'step': '',
           '_t0': time.time()}
    CS.cancel = False
    C.update(phase='copying', job=job, error=None)
    add_event('info', "Making an Apple TV version of '%s' (Dolby Vision 7 -> 8.1, picture copied as is)" % folder, 'copy')
    t0 = time.time()
    try:
        # 1+2. video track out of the mkv, straight into dovi_tool: profile 8.1, enhancement layer dropped
        def p_ff(_tail):
            try:
                with open(prog) as f:
                    us = [int(x.split('=')[1]) for x in f.read().split() if x.startswith('out_time_us=') and x.split('=')[1].isdigit()]
                return (us[-1] * 1000 / dur_ns) if us and dur_ns else None
            except Exception:
                return None
        rcs, tail = dv_step(['dovi_tool', '-m', '2', 'convert', '--discard', '-', '-o', hevc], job, 'Converting the Dolby Vision data',
                            p_ff, 0, 55, pipe_from=['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-progress', prog,
                                                    '-i', src, '-map', '0:%d' % v['id'], '-c:v', 'copy', '-bsf:v', 'hevc_mp4toannexb',
                                                    '-f', 'hevc', '-'])
        if rcs[-1] != 0 or rcs[0] not in (0, None) or not os.path.exists(hevc) or os.path.getsize(hevc) < size * 0.3:
            raise RuntimeError('Converting the video failed: %s' % ' | '.join(tail[-3:]))
        # 3. new video + every audio, subtitle and chapter from the original
        lang = vp.get('language_ietf') or vp.get('language') or 'und'
        cmd = ['mkvmerge', '--gui-mode', '-o', out]
        title = (info.get('container', {}).get('properties', {}) or {}).get('title')
        if title:
            cmd += ['--title', title]
        cmd += ['--language', '0:' + lang, '--default-duration', '0:' + dv_default_duration(vp.get('default_duration'))]
        if vp.get('track_name'):
            cmd += ['--track-name', '0:' + vp['track_name']]
        cmd += [hevc, '-D', src]

        def p_mm(tail):
            try:
                return min(1.0, os.path.getsize(out) / float(size))
            except Exception:
                return None
        rcs, tail = dv_step(cmd, job, 'Putting the movie back together', p_mm, 55, 43)
        if rcs[-1] not in (0, 1) or not os.path.exists(out):
            raise RuntimeError('Putting the movie together failed: %s' % ' | '.join(tail[-3:]))
        try: os.remove(hevc)
        except Exception: pass
        # 4. check it before it goes anywhere near the library
        job['step'] = 'Checking the new file'
        new = mkv_json(out)
        def counts(j):
            return collections.Counter(t.get('type') for t in j.get('tracks', []))
        a, b = counts(info), counts(new)
        if a != b:
            raise RuntimeError('Track check failed: original %s, new %s' % (dict(a), dict(b)))
        nd = (new.get('container', {}).get('properties', {}) or {}).get('duration') or 0
        if dur_ns and abs(nd - dur_ns) > 2e9:
            raise RuntimeError('Length check failed: original %s, new %s' % (fmt_time(dur_ns / 1e9), fmt_time(nd / 1e9)))
        if len(new.get('chapters', [])) != len(info.get('chapters', [])):
            add_event('warn', 'Chapters differ from the original (%d vs %d)' % (len(new.get('chapters', [])), len(info.get('chapters', []))), 'copy')
        own_like(out, MOVIES)
        if os.path.exists(dest):
            os.remove(dest)
        os.rename(out, dest)
        own_like(dest, MOVIES)
        job['pct'] = 100
        took = fmt_time(time.time() - t0)
        msg = "Apple TV version of '%s' is ready (%.1f GB in %s). It shows in Jellyfin as a second version." % (folder, os.path.getsize(dest) / 2**30, took)
        add_event('ok', msg, 'copy')
        add_history('copy', folder, 'Made the Apple TV version (Dolby Vision 8.1) in %s' % took)
        notify('Apple TV version ready', msg)
    finally:
        for f in (hevc, out, prog):
            try:
                if os.path.exists(f): os.remove(f)
            except Exception: pass
        try: os.rmdir(work)
        except Exception: pass
        C.update(phase='idle', job=None)


def renumber_season(arg):
    """'Show|season|old:new,old:new': gives filed single-episode files new episode numbers (DVD and upscaled files
    alike), and the Pokémon Queue follows. Every rename is planned and checked before the first one, and done through
    a temporary name, so numbers can move up or down past each other. Nothing is deleted."""
    try:
        show, season, pairs = arg.split('|', 2)
        season = int(season)
        moves = {}
        for pr in pairs.split(','):
            a, b = pr.split(':')
            if int(a) != int(b):
                moves[int(a)] = int(b)
    except Exception:
        return add_event('warn', "Renumbering: couldn't read '%s' (want 'Show|season|old:new,...')" % arg, 'copy')
    folder = find_folder(TV, show)
    sd = os.path.join(TV, folder, 'Season %02d' % season) if folder else None
    if not sd or not os.path.isdir(sd):
        return add_event('warn', 'Renumbering: no season %d folder for %s' % (season, show), 'copy')
    rx = re.compile(r'(?i)^(.*\bS%02dE)(\d+)(\b(?!-E?\d).*\.mkv)$' % season)
    plan = []                                         # (old file name, new file name)
    for f in sorted(os.listdir(sd)):
        m = rx.match(f)
        if m and int(m.group(2)) in moves:
            plan.append((f, '%s%02d%s' % (m.group(1), moves[int(m.group(2))], m.group(3))))
    olds = set(a for a, _ in plan)
    clash = [b for _, b in plan if os.path.exists(os.path.join(sd, b)) and b not in olds]
    if clash or len(set(b for _, b in plan)) != len(plan):
        return add_event('error', 'Renumbering %s season %d stopped before changing anything: %s would be overwritten'
                         % (show, season, ', '.join(clash) or 'two files'), 'copy')
    rel_of = lambda f: os.path.relpath(os.path.join(sd, f), TV).replace(os.sep, '/')
    with UP_LOCK:
        busy = [it['label'] for it in up_data()['items'] if it['status'] in ('working', 'filing', 'linking')
                and nfc(it['rel']) in set(nfc(rel_of(a)) for a, _ in plan)]
        if busy:
            return add_event('warn', 'Renumbering waits: the PC is upscaling %s right now. Try again when it is done.' % ', '.join(busy), 'copy')
        tmp = [(a, b, '.renumber-%d-%s' % (i, b)) for i, (a, b) in enumerate(plan)]
        for a, _b, t in tmp:
            os.rename(os.path.join(sd, a), os.path.join(sd, t))
        for _a, b, t in tmp:
            os.rename(os.path.join(sd, t), os.path.join(sd, b))
        newrel = {nfc(rel_of(a)): rel_of(b) for a, b in plan}
        relink = []
        for it in up_data()['items']:
            r = newrel.get(nfc(it['rel']))
            if not r:
                continue
            it['rel'] = r
            it['label'] = up_label(r)
            it['id'] = hashlib.sha1(nfc(r).encode('utf-8')).hexdigest()[:12]
            if it.get('out'):
                it['out'] = up_upscaled_name(r)
            if it['status'] == 'done':
                relink.append(dict(it))
        up_save()
    add_event('ok', 'Renumbered %d file(s) of %s season %d (%s)' % (len(plan), show, season,
              ', '.join('E%02d to E%02d' % kv for kv in sorted(moves.items()))), 'copy')
    after_filed()

    def link_again():                                 # Jellyfin made new episodes: show DVD + upscale as one again
        left = [it for it in relink if os.path.exists(os.path.join(TV, up_upscaled_name(it['rel'])))]
        for n in range(UP_LINK_TRIES):
            if not left:
                return
            time.sleep(UP_LINK_WAIT)
            for it in list(left):
                try:
                    if up_merge(it['rel'], up_upscaled_name(it['rel'])) in ('merged', 'nojf'):
                        left.remove(it)
                except Exception:
                    pass
        if left:
            add_event('warn', 'After renumbering, Jellyfin still shows two entries for %s. Use Group Versions on them in Jellyfin.'
                      % ', '.join(it['label'] for it in left), 'app')
    if relink:
        threading.Thread(target=link_again, daemon=True, name='renumber-link').start()

def copy_loop():
    # anything ripped but not filed before a restart: retry it once at startup
    for st in stage_dirs():
        meta = read_job(st)
        if meta and not meta.get('error'):
            SORT_Q.put(st)
    last = 0
    while not R.quit:
        C['beat'] = now_str()
        try:
            c = COPY_CMDS.get_nowait()
            if isinstance(c, tuple) and c[0] == 'move-home':
                move_movie_home(c[1])
            elif isinstance(c, tuple) and c[0] == 'movie-to-tv':
                movie_to_tv(c[1])
            elif isinstance(c, tuple) and c[0] == 'dv-convert':
                try:
                    dv_convert(c[1])
                except Exception as e:
                    C['error'] = {'text': 'Apple TV version of %s: %s' % (c[1], e), 'at': now_str()}
                    add_event('error', "Could not make the Apple TV version of '%s': %s (the original is untouched)" % (c[1], e), 'copy')
            elif isinstance(c, tuple) and c[0] == 'renumber':
                renumber_season(c[1])
            elif c == 'twodisc-release':
                two_release()
            elif c == 'retry-review':
                for r in list(C.get('review') or []):
                    add_event('info', "Trying '%s' again" % r['label'], 'copy')
                    SORT_Q.put(r['stage'])
        except queue.Empty:
            pass
        try:
            stage = SORT_Q.get(timeout=1)
        except queue.Empty:
            stage = None
        if stage:
            run_sort_job(stage)
        if stage or time.time() - last > 5:
            last = time.time()
            try:
                refresh_lists()
            except Exception:
                pass


def supervise(name, fn):
    def run():
        while not R.quit:
            WORKERS[name]['alive'] = True
            try:
                fn()
                break
            except Exception:
                WORKERS[name]['crash'] = traceback.format_exc()[-1500:]
                WORKERS[name]['alive'] = False
                add_event('error', 'The %s part stopped with an error: %s' % (name, WORKERS[name]['crash'].strip().splitlines()[-1]), 'app')
                # wait for "Try again"
                while not R.quit and not WORKERS[name].get('restart'):
                    time.sleep(1)
                WORKERS[name]['restart'] = False
                WORKERS[name]['crash'] = ''
    threading.Thread(target=run, daemon=True, name=name).start()


# ---------------- duplicate finder for Home Stuff ----------------
# Backup discs put the same photos / videos / songs on the NAS more than once. This looks through Home Stuff and
# finds them. Nothing is ever deleted here: extra copies are moved to Home Stuff/_Duplicates (same layout), with a
# list that lets everything be put back.
DUP_DIR = '_Duplicates'
DUP_REPORT = os.path.join(DATA, 'dupes-report.json')
DUP_CACHE = os.path.join(DATA, 'dupes-cache.json')
DUP_LIST = 'moved-list.json'
DUP_NOTE = 'What is this folder.txt'
DUP_NOTE_TEXT = ("Rip Station moved these files here because another copy of each one is still in Home Stuff.\r\n"
                 "Nothing was deleted. The folders here match the folders the files came from.\r\n\r\n"
                 "When you are happy that nothing is missing, delete this whole folder to free the space.\r\n"
                 "To put everything back where it was, open the Rip Station page, go to Duplicates and press Put everything back.\r\n")
DUP_SAMPLE = 16384
DUP = {'status': 'idle', 'stage': '', 'done': 0, 'total': 0, 'current': '', 'started': None, 'finished': None,
       'error': None, 'cancel': False, 'report': None, 'view': None, 'last': None, 'folder': None, 'busy': False}
DUP_LOCK = threading.Lock()


class DupCancelled(Exception):
    pass


def dup_skip_dir(name):
    return name.startswith(('.', '#', '@', '$')) or name == DUP_DIR


def dup_walk():
    out = []
    for root, dirs, files in os.walk(HOMEV):
        dirs[:] = sorted(d for d in dirs if not dup_skip_dir(d))
        for fn in sorted(files):
            low = fn.lower()
            if low in JUNK or fn.startswith('.'):
                continue
            p = os.path.join(root, fn)
            try:
                st = os.stat(p)
            except Exception:
                continue
            if st.st_size <= 0 or not os.path.isfile(p):
                continue
            rel = os.path.relpath(p, HOMEV).replace(os.sep, '/')
            if '/' not in rel:
                continue                                         # loose files right in Home Stuff are left alone
            out.append({'rel': rel, 'size': st.st_size, 'mt': int(st.st_mtime)})
        if DUP['cancel']:
            raise DupCancelled()
    return out


def dup_quick_key(path, size):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        h.update(f.read(65536))
        if size > 131072:
            f.seek(size - 65536)
            h.update(f.read(65536))
    return h.hexdigest()


def dup_full_hash(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        while True:
            if DUP['cancel']:
                raise DupCancelled()
            b = f.read(4 * 2**20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _vint(buf, pos, is_id=False):
    b = buf[pos]
    n, mask = 1, 0x80
    while n <= 8 and not (b & mask):
        n += 1
        mask >>= 1
    if n > 8 or pos + n > len(buf):
        raise ValueError('bad vint')
    val = b if is_id else (b & (mask - 1))
    for i in range(1, n):
        val = (val << 8) | buf[pos + i]
    if not is_id and val == (1 << (7 * n)) - 1:
        val = -1                                                 # "unknown size"
    return val, n


def mkv_probe(path, size):
    """(seconds or None, offset of the first block of video data or None) for a Matroska file."""
    dur = scale = None
    with open(path, 'rb') as f:
        head = f.read(64)
        if head[:4] != b'\x1a\x45\xdf\xa3':
            return None, None
        hsize, n = _vint(head, 4)
        pos = 4 + n + hsize
        f.seek(pos)
        b = f.read(16)
        sid, n1 = _vint(b, 0, True)
        if sid != 0x18538067:
            return None, None
        _ssize, n2 = _vint(b, n1)
        pos += n1 + n2
        for _ in range(400):
            if pos >= size - 12:
                break
            f.seek(pos)
            b = f.read(16)
            if len(b) < 12:
                break
            eid, n1 = _vint(b, 0, True)
            esize, n2 = _vint(b, n1)
            if eid == 0x1F43B675:                                # Cluster: the video starts here
                secs = dur * (scale or 1000000) / 1e9 if dur else None
                return secs, pos
            if esize < 0:
                break
            if eid == 0x1549A966:                                # Info
                f.seek(pos + n1 + n2)
                info = f.read(min(esize, 2**20))
                q = 0
                while q < len(info) - 2:
                    try:
                        iid, m1 = _vint(info, q, True)
                        isz, m2 = _vint(info, q + m1)
                    except Exception:
                        break
                    data = info[q + m1 + m2:q + m1 + m2 + max(isz, 0)]
                    if iid == 0x2AD7B1:
                        scale = int.from_bytes(data, 'big')
                    elif iid == 0x4489:
                        dur = struct.unpack('>f' if len(data) == 4 else '>d', data)[0] if len(data) in (4, 8) else None
                    q += m1 + m2 + max(isz, 0)
            pos += n1 + n2 + esize
    return (dur * (scale or 1000000) / 1e9 if dur else None), None


def mkv_fingerprint(path, size):
    """Small samples of the video itself, taken at fixed steps from where the video starts. Two rips of the same
    recording have the same samples even though the files differ at the start (rip date, title, ID)."""
    dur, off = mkv_probe(path, size)
    if off is None:
        return {'dur': dur}
    payload = size - off
    stride = 262144
    while payload / stride > 200:
        stride *= 2
    hs = []
    with open(path, 'rb') as f:
        j = 0
        while j * stride + DUP_SAMPLE <= payload * 0.97 or j == 0:
            if DUP['cancel']:
                raise DupCancelled()
            f.seek(off + j * stride)
            hs.append(hashlib.blake2b(f.read(DUP_SAMPLE), digest_size=6).hexdigest())
            j += 1
    return {'dur': dur, 'pay': payload, 's': stride, 'h': hs}


def fp_compare(a, b):
    """'same', 'maybe' or '' for two video fingerprints."""
    da, db = a.get('dur'), b.get('dur')
    if a.get('h') and b.get('h'):
        s = max(a['s'], b['s'])
        ha, hb = a['h'][::s // a['s']], b['h'][::s // b['s']]
        common = min(len(ha), len(hb))
        match = sum(1 for x, y in zip(ha, hb) if x == y)
        pa, pb = a['pay'], b['pay']
        near = abs(pa - pb) <= 0.005 * max(pa, pb) + 65536
        if common and near and match >= max(1, 0.8 * common):
            return 'same'
        if common >= 4 and match >= 0.3 * common:
            return 'maybe'
        if da and db and abs(da - db) <= 0.5 and abs(pa - pb) <= 0.01 * max(pa, pb):
            return 'maybe'
    return ''


def flac_key(path):
    try:
        with open(path, 'rb') as f:
            b = f.read(42)
        if b[:4] != b'fLaC' or (b[4] & 0x7F) != 0:
            return None
        info = b[8:42]
        md5 = info[18:34]
        if not any(md5):
            return None
        samples = ((info[13] & 0x0F) << 32) | int.from_bytes(info[14:18], 'big')
        return '%s-%d' % (md5.hex(), samples)
    except Exception:
        return None


def dup_unit(rel):
    """The disc (or album) folder a file belongs to, used to decide which copy stays."""
    parts = rel.split('/')
    if len(parts) <= 2:
        return parts[0]
    if re.match(r'(?i)^(Disc|Music CD) \d+', parts[1]) or len(parts) == 3:
        return '/'.join(parts[:2])
    if parts[0].lower() == 'music' and len(parts) >= 4:
        return '/'.join(parts[:3])
    return '/'.join(parts[:2])


def dup_unit_rank(unit, count, own):
    """Which folder keeps its copy: the one with the most files found nowhere else, then the fullest, then a named
    disc, then the lower number. A disc that has nothing of its own therefore moves out as a whole."""
    leaf = unit.split('/')[-1]
    m = re.match(r'(?i)^(?:Disc|Music CD) (\d+)\s*(?:-\s*(.+))?$', leaf)
    if m:
        return (-own, -count, 0 if m.group(2) else 1, int(m.group(1)), unit)
    return (-own, -count, 0, 0, unit)


def dup_load_cache():
    try:
        with open(DUP_CACHE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def dup_save_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def dup_scan():
    DUP.update(status='scanning', stage='Listing files', done=0, total=0, current='', started=now_str(), finished=None, error=None)
    files = dup_walk()
    cache = dup_load_cache()
    newc = {}

    def cached(f):
        if f['rel'] in newc:
            return newc[f['rel']][2]
        c = cache.get(f['rel'])
        if c and c[0] == f['size'] and c[1] == f['mt']:
            newc[f['rel']] = c
            return c[2]
        d = {}
        newc[f['rel']] = [f['size'], f['mt'], d]
        return d

    parent = {f['rel']: f['rel'] for f in files}
    tier = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b, t):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
        if t == 'same' or tier.get(ra) == 'same' or tier.get(rb) == 'same':
            tier[find(a)] = 'same'
        else:
            tier.setdefault(find(a), 'exact')

    # 1. exact copies: same size, then same start and end, then every byte
    by_size = collections.defaultdict(list)
    for f in files:
        by_size[f['size']].append(f)
    cand = [g for g in by_size.values() if len(g) > 1]
    DUP.update(stage='Comparing files', done=0, total=sum(len(g) for g in cand))
    for g in cand:
        by_q = collections.defaultdict(list)
        for f in g:
            if DUP['cancel']:
                raise DupCancelled()
            DUP['done'] += 1
            DUP['current'] = f['rel']
            c = cached(f)
            try:
                if 'q' not in c:
                    c['q'] = dup_quick_key(os.path.join(HOMEV, f['rel']), f['size'])
            except Exception:
                continue
            by_q[c['q']].append(f)
        for q in by_q.values():
            if len(q) < 2:
                continue
            by_h = collections.defaultdict(list)
            for f in q:
                c = cached(f)
                DUP['current'] = f['rel']
                try:
                    if 'h' not in c:
                        c['h'] = c['q'] if f['size'] <= 131072 else dup_full_hash(os.path.join(HOMEV, f['rel']))
                except DupCancelled:
                    raise
                except Exception:
                    continue
                by_h[c['h']].append(f)
            for same in by_h.values():
                for f in same[1:]:
                    union(same[0]['rel'], f['rel'], 'exact')

    # 2. the same recording saved twice: ripped videos (file start differs) and FLAC music (tags differ)
    vids = [f for f in files if f['rel'].lower().endswith(('.mkv', '.webm'))]
    flacs = [f for f in files if f['rel'].lower().endswith('.flac')]
    DUP.update(stage='Comparing videos and music', done=0, total=len(vids) + len(flacs))
    fps = []
    for f in vids:
        if DUP['cancel']:
            raise DupCancelled()
        DUP['done'] += 1
        DUP['current'] = f['rel']
        c = cached(f)
        if 'fp' not in c:
            try:
                c['fp'] = mkv_fingerprint(os.path.join(HOMEV, f['rel']), f['size'])
            except DupCancelled:
                raise
            except Exception:
                c['fp'] = {}
        fps.append((f, c['fp']))
    maybe = []
    for i in range(len(fps)):
        fa, a = fps[i]
        for k in range(i + 1, len(fps)):
            fb, b = fps[k]
            if find(fa['rel']) == find(fb['rel']):
                continue
            r = fp_compare(a, b)
            if r == 'same':
                union(fa['rel'], fb['rel'], 'same')
            elif r == 'maybe':
                maybe.append((fa, fb, a, b))
    by_k = collections.defaultdict(list)
    for f in flacs:
        DUP['done'] += 1
        c = cached(f)
        if 'fk' not in c:
            c['fk'] = flac_key(os.path.join(HOMEV, f['rel'])) or ''
        if c['fk']:
            by_k[c['fk']].append(f)
    for same in by_k.values():
        for f in same[1:]:
            if find(same[0]['rel']) != find(f['rel']):
                union(same[0]['rel'], f['rel'], 'same')

    # 3. decide which copy stays: the disc folder with the most in it wins, then a named disc, then the lower number
    DUP.update(stage='Sorting out the results', current='')
    info = {f['rel']: f for f in files}
    ucount = collections.Counter(dup_unit(f['rel']) for f in files)
    members = collections.defaultdict(list)
    for f in files:
        members[find(f['rel'])].append(f['rel'])
    own = collections.Counter(dup_unit(ms[0]) for ms in members.values() if len(ms) == 1)
    rank = {u: dup_unit_rank(u, n, own.get(u, 0)) for u, n in ucount.items()}
    groups = []
    for root, ms in members.items():
        if len(ms) < 2:
            continue
        ms.sort(key=lambda r: (rank[dup_unit(r)], r.count('/'), len(r), r))
        groups.append({'tier': tier.get(root, 'exact'), 'keep': ms[0], 'extras': ms[1:]})
    groups.sort(key=lambda g: g['extras'][0])
    extra_set = {e for g in groups for e in g['extras']}
    mrows = []
    for fa, fb, a, b in maybe:
        if fa['rel'] in extra_set or fb['rel'] in extra_set or find(fa['rel']) == find(fb['rel']):
            continue
        mrows.append({'a': fa['rel'], 'b': fb['rel'], 'sa': fa['size'], 'sb': fb['size'], 'da': a.get('dur'), 'db': b.get('dur')})
    sig = {}
    for g in groups:
        for r in [g['keep']] + g['extras']:
            sig[r] = [info[r]['size'], info[r]['mt']]
    for m in mrows:
        for r in (m['a'], m['b']):
            sig[r] = [info[r]['size'], info[r]['mt']]
    report = {'at': now_str(), 'files': len(files), 'bytes': sum(f['size'] for f in files), 'groups': groups,
              'maybe': mrows[:300], 'sig': sig, 'units': dict(ucount)}
    try:
        dup_save_json(DUP_CACHE, newc)
        dup_save_json(DUP_REPORT, report)
    except Exception:
        pass
    DUP['report'] = report
    DUP['view'] = dup_make_view(report)
    DUP.update(status='done', stage='', finished=now_str(), current='')
    v = DUP['view']
    add_event('ok' if v['extraFiles'] else 'info', 'Duplicate check finished: %s' % (
        '%d extra copies found (%s), %d complete disc copies' % (v['extraFiles'], dup_gb(v['extraBytes']), v['wholeDiscs']) if v['extraFiles'] else 'no extra copies found in %d files' % len(files)), 'app')


def dup_gb(n):
    if n >= 2**30:
        return '%.1f GB' % (n / 2**30)
    return '%.0f MB' % (n / 2**20) if n >= 2**20 else '%d KB' % max(1, n // 1024)


def dup_whole_units(rep):
    """Disc folders where every single file is an extra copy: these can move out as a whole."""
    n = collections.Counter(dup_unit(e) for g in rep.get('groups', []) for e in g['extras'])
    units = rep.get('units', {})
    return {u for u, k in n.items() if k >= units.get(u, 10**9)}


def dup_make_view(rep):
    """What the page shows: extras grouped by 'this folder has copies of things in that folder'."""
    sig = rep.get('sig', {})
    whole = dup_whole_units(rep)
    units = rep.get('units', {})
    pairs = {}
    for g in rep.get('groups', []):
        ku = dup_unit(g['keep'])
        for e in g['extras']:
            eu = dup_unit(e)
            p = pairs.setdefault((eu, ku), {'from': eu, 'of': ku, 'files': 0, 'bytes': 0, 'tier': 'exact', 'sample': []})
            p['files'] += 1
            p['bytes'] += sig.get(e, [0])[0]
            if g['tier'] == 'same':
                p['tier'] = 'same'
            if len(p['sample']) < 4:
                p['sample'].append(e[len(eu) + 1:] if e.startswith(eu + '/') else e)
    rows = []
    for p in pairs.values():
        p['whole'] = p['from'] in whole and p['from'] != p['of']
        p['inside'] = p['from'] == p['of']
        p['full'] = p['whole'] and p['files'] >= units.get(p['from'], 10**9)
        p['total'] = units.get(p['from'], 0)
        rows.append(p)
    rows.sort(key=lambda p: (not p['whole'], p['from'], -p['bytes']))
    wrows = [p for p in rows if p['whole']]
    prows = [p for p in rows if not p['whole']]
    return {'at': rep.get('at'), 'files': rep.get('files', 0), 'bytes': rep.get('bytes', 0), 'pairs': rows[:400],
            'extraFiles': sum(p['files'] for p in rows), 'extraBytes': sum(p['bytes'] for p in rows),
            'wholeDiscs': len({p['from'] for p in wrows}), 'wholeFiles': sum(p['files'] for p in wrows), 'wholeBytes': sum(p['bytes'] for p in wrows),
            'partFiles': sum(p['files'] for p in prows), 'partBytes': sum(p['bytes'] for p in prows),
            'maybe': [dict(m, id=i) for i, m in enumerate(rep.get('maybe', []))]}


def dup_folder_state():
    base = os.path.join(HOMEV, DUP_DIR)
    n = b = 0
    if os.path.isdir(base):
        for r, _d, fs in os.walk(base):
            for fn in fs:
                if r == base and fn in (DUP_LIST, DUP_NOTE):
                    continue
                n += 1
                try: b += os.path.getsize(os.path.join(r, fn))
                except Exception: pass
    can_undo = os.path.isfile(os.path.join(base, DUP_LIST)) and n > 0
    DUP['folder'] = {'files': n, 'bytes': b, 'canUndo': can_undo, 't': time.time()}
    return DUP['folder']


def dup_public():
    f = DUP['folder']
    if not f or time.time() - f['t'] > 60:
        try: f = dup_folder_state()
        except Exception: f = {'files': 0, 'bytes': 0, 'canUndo': False}
    return {'status': DUP['status'], 'stage': DUP['stage'], 'done': DUP['done'], 'total': DUP['total'], 'current': DUP['current'],
            'started': DUP['started'], 'finished': DUP['finished'], 'error': DUP['error'], 'last': DUP['last'],
            'report': DUP['view'], 'folder': {k: v for k, v in f.items() if k != 't'}}


def dup_unchanged(rel, sig):
    try:
        st = os.stat(os.path.join(HOMEV, rel))
        s = sig.get(rel)
        return bool(s) and st.st_size == s[0] and int(st.st_mtime) == s[1]
    except Exception:
        return False


def dup_move_files(rels):
    """Moves files into Home Stuff/_Duplicates keeping their folders, writes the put-back list, tidies emptied folders."""
    base = os.path.join(HOMEV, DUP_DIR)
    make_dirs(base, HOMEV)
    listp = os.path.join(base, DUP_LIST)
    try:
        with open(listp, encoding='utf-8') as f:
            moved = json.load(f)
    except Exception:
        moved = []
    n = b = 0
    dirs = set()

    def move_one(rel):
        src = os.path.join(HOMEV, rel)
        dst = os.path.join(base, rel)
        k = 1
        while os.path.exists(dst):
            stem, ext = os.path.splitext(os.path.join(base, rel))
            dst = '%s (%d)%s' % (stem, k, ext)
            k += 1
        make_dirs(os.path.dirname(dst), HOMEV)
        try:
            os.rename(src, dst)
        except OSError:
            shutil.move(src, dst)
        moved.append({'from': rel, 'to': os.path.relpath(dst, base).replace(os.sep, '/')})
        dirs.add(os.path.dirname(src))

    try:
        for rel in rels:
            try:
                size = os.path.getsize(os.path.join(HOMEV, rel))
                move_one(rel)
                n += 1
                b += size
            except Exception as e:
                add_event('warn', "Could not move '%s': %s" % (rel, e), 'app')
            DUP['done'] += 1
        # folders that are now empty (or hold only Thumbs.db and the like) go too, so no hollow disc folders are left
        for d in sorted(dirs, key=lambda x: -x.count(os.sep)):
            while True:
                rel = os.path.relpath(d, HOMEV).replace(os.sep, '/')
                if rel.count('/') < 1 or not os.path.isdir(d):
                    break
                left = os.listdir(d)
                if any(os.path.isdir(os.path.join(d, x)) for x in left):
                    break
                if any(not (x.lower() in JUNK or x.startswith('.') or os.path.getsize(os.path.join(d, x)) == 0) for x in left):
                    break
                for x in left:
                    try: move_one(rel + '/' + x)
                    except Exception: pass
                try:
                    os.rmdir(d)
                except Exception:
                    break
                d = os.path.dirname(d)
    finally:
        try:
            dup_save_json(listp, moved)
            own_like(listp, HOMEV)
            notep = os.path.join(base, DUP_NOTE)
            if not os.path.exists(notep):
                with open(notep, 'w', encoding='utf-8') as f:
                    f.write(DUP_NOTE_TEXT)
                own_like(notep, HOMEV)
        except Exception:
            pass
    return n, b


def dup_apply(pair=None):
    """Moves the extra copies out. Without 'pair': only discs that are complete copies. With pair (from, of): the
    files in folder 'from' that are also in folder 'of'."""
    rep = DUP['report']
    if not rep:
        raise RuntimeError('Look for duplicates first')
    sig = rep.get('sig', {})
    whole = dup_whole_units(rep)
    todo = []
    for g in rep['groups']:
        if not dup_unchanged(g['keep'], sig):
            continue                                             # the copy that stays must still be there, untouched
        ku = dup_unit(g['keep'])
        for e in g['extras']:
            eu = dup_unit(e)
            if pair == 'all':
                pass
            elif (pair and (eu, ku) != pair) or (not pair and (eu not in whole or eu == ku)):
                continue
            if dup_unchanged(e, sig):
                todo.append(e)
    if not todo:
        raise RuntimeError('Nothing to move. Look for duplicates again.')
    DUP.update(status='moving', stage='Moving extra copies', done=0, total=len(todo), current='')
    n, b = dup_move_files(todo)
    DUP['last'] = {'what': 'moved', 'files': n, 'bytes': b, 'at': now_str()}
    add_event('ok', 'Moved %d extra copies (%s) to Home Stuff/%s. Nothing was deleted.' % (n, dup_gb(b), DUP_DIR), 'app')
    add_history('copy', 'Duplicates', 'Moved %d extra copies (%s) to %s' % (n, dup_gb(b), DUP_DIR))


def dup_move_one(rel):
    rep = DUP['report']
    if not rep or not any(rel in (m['a'], m['b']) for m in rep.get('maybe', [])):
        raise RuntimeError('That file is not in the list any more. Look for duplicates again.')
    if not dup_unchanged(rel, rep.get('sig', {})):
        raise RuntimeError('That file has changed. Look for duplicates again.')
    other = [m['b'] if m['a'] == rel else m['a'] for m in rep['maybe'] if rel in (m['a'], m['b'])]
    if not any(os.path.isfile(os.path.join(HOMEV, o)) for o in other):
        raise RuntimeError('The other copy is not there any more, so this one stays.')
    DUP.update(status='moving', stage='Moving one file', done=0, total=1, current=rel)
    n, b = dup_move_files([rel])
    DUP['last'] = {'what': 'moved', 'files': n, 'bytes': b, 'at': now_str()}
    add_event('ok', "Moved '%s' to Home Stuff/%s" % (rel, DUP_DIR), 'app')


def dup_undo():
    base = os.path.join(HOMEV, DUP_DIR)
    listp = os.path.join(base, DUP_LIST)
    with open(listp, encoding='utf-8') as f:
        moved = json.load(f)
    DUP.update(status='moving', stage='Putting files back', done=0, total=len(moved), current='')
    n = 0
    keep = []
    for m in reversed(moved):
        src = os.path.join(base, m['to'])
        dst = os.path.join(HOMEV, m['from'])
        DUP['done'] += 1
        try:
            if not os.path.exists(src):
                continue
            if os.path.exists(dst):
                keep.append(m)
                continue
            make_dirs(os.path.dirname(dst), HOMEV)
            try:
                os.rename(src, dst)
            except OSError:
                shutil.move(src, dst)
            n += 1
        except Exception as e:
            keep.append(m)
            add_event('warn', "Could not put back '%s': %s" % (m['from'], e), 'app')
    for r, ds, _fs in os.walk(base, topdown=False):
        for d in ds:
            try: os.rmdir(os.path.join(r, d))
            except Exception: pass
    keep.reverse()
    if keep:
        dup_save_json(listp, keep)
    else:
        for x in (DUP_LIST, DUP_NOTE):
            try: os.remove(os.path.join(base, x))
            except Exception: pass
        try: os.rmdir(base)
        except Exception: pass
    DUP['last'] = {'what': 'restored', 'files': n, 'bytes': 0, 'at': now_str()}
    add_event('ok', 'Put %d files back where they were' % n, 'app')
    add_history('copy', 'Duplicates', 'Put %d files back from %s' % (n, DUP_DIR))


def dup_run(action, arg=''):
    """One duplicate job at a time, in its own thread. Every job ends with a fresh look so the page is up to date."""
    with DUP_LOCK:
        if DUP['busy']:
            return False
        DUP['busy'] = True
    DUP['cancel'] = False

    def work():
        try:
            if action != 'scan' and C.get('phase') == 'copying':
                raise RuntimeError('A disc is being filed right now. Try again in a minute.')
            if action == 'apply':
                dup_apply()
            elif action == 'all':
                dup_apply('all')
            elif action == 'pair':
                fr, _sep, of = arg.partition('|')
                dup_apply((fr, of))
            elif action == 'one':
                dup_move_one(arg)
            elif action == 'undo':
                dup_undo()
            dup_folder_state()
            dup_scan()
        except DupCancelled:
            DUP.update(status='done' if DUP['view'] else 'idle', stage='', current='')
            add_event('info', 'Duplicate check stopped', 'app')
        except Exception as e:
            DUP.update(status='error', stage='', current='', error=str(e))
            add_event('error', 'Duplicates: %s' % e, 'app')
        finally:
            try: dup_folder_state()
            except Exception: pass
            DUP['busy'] = False
    threading.Thread(target=work, daemon=True, name='dupes').start()
    return True


def dup_restore_report():
    """After a restart, show the last results again (they are re-checked file by file before anything moves)."""
    try:
        with open(DUP_REPORT, encoding='utf-8') as f:
            rep = json.load(f)
        DUP['report'] = rep
        DUP['view'] = dup_make_view(rep)
        DUP.update(status='done', finished=rep.get('at'))
    except Exception:
        pass


# ---------------- the window (web page) ----------------
TOOLS = {'t': 0.0, 'v': {}}


def tools_state():
    if time.time() - TOOLS['t'] > 30:
        TOOLS['t'] = time.time()
        TOOLS['v'] = {'videoCd': bool(shutil.which('cd-read')), 'musicCd': bool(shutil.which('cd-paranoia') or shutil.which('cdparanoia') or shutil.which('cd-read')),
                      'flac': bool(shutil.which('flac')), 'sevenZip': bool(sevenzip()),
                      'appleTv': all(shutil.which(t) for t in ('ffmpeg', 'dovi_tool', 'mkvmerge'))}
    return TOOLS['v']


def build_state():
    with LOCK:
        ev = list(EVENTS)[-400:]
    review = [{k: v for k, v in r.items() if k != 'stage'} for r in C.get('review') or []]
    copy = dict(C)
    copy['review'] = review
    if copy.get('job'):
        copy['job'] = {k: v for k, v in copy['job'].items() if k != 'stage'}
    return {'now': now_str(), 'rip': S, 'copy': copy, 'events': ev, 'history': read_history(),
            'settings': {'notify': get_settings().get('notify', 'all'), 'homevideo': bool(get_settings().get('homevideo')),
                         'twodisc': bool(get_settings().get('twodisc')),
                         'readspeed': get_settings().get('readspeed') or 'auto', 'cooldown': cool_minutes(), 'pin': bool(PIN), 'jellyfin': jf_public()},
            'twodisc': two_public(),
            'workers': {k: {'alive': v['alive'], 'crash': v['crash']} for k, v in WORKERS.items()}, 'phone': '',
            'tools': tools_state(), 'version': VERSION, 'media': PROFILES.get(next(iter(PROF_CACHE.values()), None), '') if (S.get('volume') or S.get('disc')) else '',
            'dupes': {'status': DUP['status'], 'extras': (DUP['view'] or {}).get('extraFiles', 0)}, 'upscale': up_public()}


# ---------------- Jellyfin: refresh the library after filing ----------------
# Rip Station connects to Jellyfin once with Quick Connect: the page shows a 6-digit code, and you approve it in a
# Jellyfin app (Swiftfin: Settings > Quick Connect, or the Jellyfin web page: your profile > Quick Connect) while
# signed in as an administrator. The login is kept in data/jellyfin.json on the NAS only. After anything is filed,
# Rip Station asks Jellyfin to scan its libraries so the new movie, episodes or home videos show up right away.
JF_FILE = os.path.join(DATA, 'jellyfin.json')
JF_LINK = {'code': None, 'secret': None, 'until': 0}
JF_LOCK = threading.Lock()


def docker_host_ip():
    """The NAS itself, seen from inside the container (the default gateway)."""
    try:
        with open('/proc/net/route') as f:
            for line in f.read().splitlines()[1:]:
                p = line.split()
                if len(p) > 2 and p[1] == '00000000':
                    return '.'.join(str(b) for b in struct.pack('<I', int(p[2], 16)))
    except Exception:
        pass
    return '127.0.0.1'


def jf_conf():
    try:
        with open(JF_FILE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def jf_save(c):
    tmp = JF_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(c, f)
    os.replace(tmp, JF_FILE)


def jf_device_id():
    c = jf_conf()
    if not c.get('device'):
        c['device'] = hashlib.sha1(('%s-%s' % (time.time(), os.getpid())).encode()).hexdigest()[:16]
        jf_save(c)
    return c['device']


def jf_base():
    return (os.environ.get('RS_JELLYFIN_URL') or 'http://%s:8096' % docker_host_ip()).rstrip('/')


def jf_req(path, method='GET', body=None, token=None, timeout=12):
    auth = 'MediaBrowser Client="Rip Station", Device="NAS", DeviceId="%s", Version="%s"' % (jf_device_id(), VERSION)
    if token:
        auth += ', Token="%s"' % token
    h = {'Accept': 'application/json', 'User-Agent': UA, 'Authorization': auth}
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(jf_base() + path, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def jf_public():
    c = jf_conf()
    code = JF_LINK['code'] if JF_LINK['code'] and time.time() < JF_LINK['until'] else None
    return {'linked': bool(c.get('token')), 'user': c.get('user', ''), 'admin': bool(c.get('admin')), 'code': code,
            'error': c.get('error', '')}


def jf_link_start():
    """Shows a Quick Connect code and waits (up to 10 min) for it to be approved in a Jellyfin app."""
    try:
        r = jf_req('/QuickConnect/Initiate', 'POST')
    except urllib.error.HTTPError as e:
        why = 'Quick Connect is turned off in Jellyfin (Dashboard, then General)' if e.code in (401, 403) else str(e)
        add_event('error', "Couldn't start connecting to Jellyfin: %s" % why, 'app')
        return
    except Exception as e:
        add_event('error', "Couldn't reach Jellyfin at %s: %s" % (jf_base(), e), 'app')
        return
    JF_LINK.update(code=r.get('Code'), secret=r.get('Secret'), until=time.time() + 600)
    add_event('info', 'To connect Jellyfin, approve code %s in a Jellyfin app (Quick Connect)' % r.get('Code'), 'app')
    secret = r.get('Secret')

    def wait():
        while time.time() < JF_LINK['until'] and JF_LINK['secret'] == secret:
            time.sleep(3)
            try:
                st = jf_req('/QuickConnect/Connect?Secret=' + urllib.parse.quote(secret))
                if not st.get('Authenticated'):
                    continue
                a = jf_req('/Users/AuthenticateWithQuickConnect', 'POST', {'Secret': secret})
                user = a.get('User') or {}
                admin = bool((user.get('Policy') or {}).get('IsAdministrator'))
                c = jf_conf()
                c.update(token=a.get('AccessToken'), user=user.get('Name', ''), admin=admin, error='')
                jf_save(c)
                JF_LINK.update(code=None, secret=None, until=0)
                if admin:
                    add_event('ok', 'Connected to Jellyfin as %s' % c['user'], 'app')
                else:
                    add_event('warn', "Connected to Jellyfin as %s, but that user isn't an administrator, so Jellyfin won't "
                                      "let Rip Station start a library scan. Disconnect and approve the code as an administrator." % c['user'], 'app')
                return
            except Exception:
                pass
        if JF_LINK['secret'] == secret:
            JF_LINK.update(code=None, secret=None, until=0)
    threading.Thread(target=wait, daemon=True, name='jellyfin-link').start()


def jf_unlink():
    c = jf_conf()
    tok = c.pop('token', None)
    for k in ('user', 'admin', 'error', 'uid'):
        c.pop(k, None)
    jf_save(c)
    JF_LINK.update(code=None, secret=None, until=0)
    if tok:
        try:
            jf_req('/Sessions/Logout', 'POST', token=tok)
        except Exception:
            pass
    add_event('info', 'Disconnected from Jellyfin', 'app')


def jf_refresh():
    """Asks Jellyfin to scan all its libraries (it only reads what changed, so it is quick)."""
    tok = jf_conf().get('token')
    if not tok:
        return False
    with JF_LOCK:
        try:
            jf_req('/Library/Refresh', 'POST', token=tok)
            add_event('debug', 'Asked Jellyfin to scan its libraries', 'copy')
            c = jf_conf()
            if c.get('error'):
                c['error'] = ''; jf_save(c)
            return True
        except urllib.error.HTTPError as e:
            why = 'the Jellyfin login has expired - connect Jellyfin again in Settings' if e.code == 401 else \
                  "that Jellyfin user isn't an administrator" if e.code == 403 else str(e)
            add_event('warn', 'Asking Jellyfin to scan failed: ' + why, 'copy')
            c = jf_conf(); c['error'] = why; jf_save(c)
        except Exception as e:
            add_event('debug', 'Asking Jellyfin to scan failed: %s' % e, 'copy')
    return False


# How Jellyfin shows each season of these shows, nothing shortened. Pokémon: 'Season 11 - Diamond & Pearl: Battle Dimension'.
# Avatar and Korra name their seasons as books, so those show the book alone ('Book One: Water').
# Only the name changes: the season number, the episodes and their versions stay as they are.
SEASON_TITLES = {'pokemon': {
    1: 'Indigo League', 2: 'Adventures in the Orange Islands', 3: 'The Johto Journeys', 4: 'Johto League Champions',
    5: 'Master Quest', 6: 'Advanced', 7: 'Advanced Challenge', 8: 'Advanced Battle', 9: 'Battle Frontier',
    10: 'Diamond & Pearl', 11: 'Diamond & Pearl: Battle Dimension', 12: 'Diamond & Pearl: Galactic Battles',
    13: 'Diamond & Pearl: Sinnoh League Victors', 14: 'Black & White', 15: 'Black & White: Rival Destinies',
    16: 'Black & White: Adventures in Unova and Beyond', 17: 'XY', 18: 'XY: Kalos Quest', 19: 'XYZ', 20: 'Sun & Moon',
    21: 'Sun & Moon: Ultra Adventures', 22: 'Sun & Moon: Ultra Legends', 23: 'Journeys', 24: 'Master Journeys',
    25: 'Ultimate Journeys'},
    'avatarthelastairbender': {1: 'Book One: Water', 2: 'Book Two: Earth', 3: 'Book Three: Fire'},
    'thelegendofkorra': {1: 'Book One: Air', 2: 'Book Two: Spirits', 3: 'Book Three: Change', 4: 'Book Four: Balance'}}


SEASON_TITLE_ONLY = {'avatarthelastairbender', 'thelegendofkorra'}


def _show_key(name):
    """'Avatar: The Last Airbender', 'Avatar The Last Airbender (2005)' -> 'avatarthelastairbender'."""
    return fold(re.sub(r'\(\d{4}\)\s*$', '', (name or '').strip()))


def season_title(show, num):
    """'Season 11 - Diamond & Pearl: Battle Dimension' (or 'Book One: Water') for a show with known season names, else None."""
    key = _show_key(show)
    titles = SEASON_TITLES.get(key) or {}
    if num not in titles:
        return None
    return titles[num] if key in SEASON_TITLE_ONLY else 'Season %d - %s' % (num, titles[num])


def jf_name_seasons():
    """Gives the seasons of shows in SEASON_TITLES their names in Jellyfin and locks the name so a metadata refresh
    keeps it. A season whose name is already locked (named by hand) is left alone. Returns how many were renamed."""
    tok = jf_conf().get('token')
    if not tok:
        return 0
    done = 0
    try:
        uid = urllib.parse.quote(jf_user_id() or '')
        series = jf_req('/Items?userId=%s&IncludeItemTypes=Series&Recursive=true&Fields=Path&Limit=2000' % uid, token=tok, timeout=30)
        for sr in series.get('Items') or []:
            folder = os.path.basename((sr.get('Path') or '').rstrip('/\\'))
            show = next((n for n in (sr.get('Name') or '', folder) if _show_key(n) in SEASON_TITLES), None)
            if not show:
                continue
            for se in jf_req('/Shows/%s/Seasons?userId=%s' % (sr['Id'], uid), token=tok, timeout=30).get('Items') or []:
                want = season_title(show, se.get('IndexNumber'))
                if not want or se.get('Name') == want:
                    continue
                item = jf_req('/Items/%s?userId=%s' % (se['Id'], uid), token=tok, timeout=30)
                locked = item.get('LockedFields') or []
                if 'Name' in locked or item.get('LockData'):
                    continue
                item['Name'] = want
                item['LockedFields'] = locked + ['Name']
                jf_req('/Items/%s' % se['Id'], 'POST', body=item, token=tok, timeout=30)
                add_event('info', 'Jellyfin: named %s %s' % (sr.get('Name') or show, want), 'copy')
                done += 1
    except Exception as e:
        add_event('debug', 'Naming seasons in Jellyfin failed: %s' % e, 'copy')
    return done


# TMDB splits the Pokémon movies into one collection per era, and Jellyfin makes a collection for each, but their
# names don't match ('Pokémon Collection' next to 'Pokémon: Diamond and Pearl Collection'). These get the same kind
# of name, locked so a refresh keeps it, and sort in era order. Matched by TMDB number first, then by words in the name.
POKEMON_ERAS = [  # (TMDB collection, words in TMDB's name, our name)
    ('34055', ('pokemoncollection',), 'Original Series'),
    ('661025', ('advanced',), 'Advanced Generation'),
    ('', ('diamond',), 'Diamond & Pearl'),
    ('661028', ('blackandwhite', 'blackwhite', 'bestwishes'), 'Black & White'),
    ('661029', ('xy',), 'XY'),
    ('', ('sunandmoon', 'sunmoon'), 'Sun & Moon'),
    ('', ('alternate',), 'Alternate Continuity'),
    ('', ('journeys',), 'Journeys')]
# Jirachi Wish Maker and Destiny Deoxys were moved into the first collection by hand on Dec 20, 2026 (with their
# details locked). They belong in Advanced Generation: put them back.
POKEMON_MOVED_BACK = {'36218': '661025', '34065': '661025'}


def pokemon_era(box):
    """(position, 'Pokémon: Black & White Collection') for a Pokémon collection, None for any other."""
    name = fold(box.get('Name'))
    if not (name.startswith('pokemon') and name.endswith('collection')):
        return None
    tmdb = (box.get('ProviderIds') or {}).get('Tmdb') or ''
    for i, (num, words, era) in enumerate(POKEMON_ERAS):
        if num and tmdb == num:
            return i, 'Pokémon: %s Collection' % era
    for i, (num, words, era) in enumerate(POKEMON_ERAS):
        if any(w in name for w in words):
            return i, 'Pokémon: %s Collection' % era
    return None


def jf_pokemon_collections():
    """Gives each Pokémon era collection a matching, locked name and keeps every Pokémon movie in exactly one of them
    (the one its TMDB data names). Only collections change, never the movies' files. Returns how many things changed."""
    tok = jf_conf().get('token')
    if not tok:
        return 0
    changed = 0
    try:
        uid = urllib.parse.quote(jf_user_id() or '')
        get = lambda path: jf_req(path, token=tok, timeout=30)
        boxes = get('/Items?userId=%s&IncludeItemTypes=BoxSet&Recursive=true&Fields=ProviderIds&Limit=2000' % uid).get('Items') or []
        eras = [(b, pokemon_era(b)) for b in boxes]
        eras = [(b, e) for b, e in eras if e]
        by_tmdb = {(b.get('ProviderIds') or {}).get('Tmdb'): b for b, e in eras}
        for b, (pos, want) in eras:
            item = get('/Items/%s?userId=%s' % (b['Id'], uid))
            locked = item.get('LockedFields') or []
            sort = 'Pokemon %02d %s' % (pos + 1, want)
            if item.get('Name') == want and 'Name' in locked and item.get('ForcedSortName') == sort:
                continue
            item['Name'] = want
            item['ForcedSortName'] = sort
            item['LockedFields'] = locked + ([] if 'Name' in locked else ['Name'])  # Jellyfin has no lock for the sort name
            item.pop('Trickplay', None)
            jf_req('/Items/%s' % b['Id'], 'POST', body=item, token=tok, timeout=30)
            add_event('info', 'Jellyfin: collection %s is now %s' % (b.get('Name'), want), 'copy')
            changed += 1
        for b, e in eras:
            for k in get('/Items?userId=%s&ParentId=%s&Fields=ProviderIds' % (uid, b['Id'])).get('Items') or []:
                ids = k.get('ProviderIds') or {}
                home = POKEMON_MOVED_BACK.get(ids.get('Tmdb'))
                if home and ids.get('TmdbCollection') != home:
                    item = get('/Items/%s?userId=%s' % (k['Id'], uid))
                    item.setdefault('ProviderIds', {})['TmdbCollection'] = home
                    item['LockData'] = False
                    item.pop('Trickplay', None)          # Jellyfin can't read its own trickplay info back (error 500)
                    jf_req('/Items/%s' % k['Id'], 'POST', body=item, token=tok, timeout=30)
                    ids = item['ProviderIds']
                want = ids.get('TmdbCollection')
                if not want or want == (b.get('ProviderIds') or {}).get('Tmdb'):
                    continue
                target = by_tmdb.get(want)
                if not target:
                    era = pokemon_era({'Name': 'Pokemon Collection', 'ProviderIds': {'Tmdb': want}})
                    if not era or not home:
                        continue                         # Jellyfin makes the missing collection itself on its next scan
                    made = jf_req('/Collections?Name=%s&Ids=%s' % (urllib.parse.quote(era[1]), k['Id']), 'POST', token=tok, timeout=30)
                    target = by_tmdb[want] = {'Id': made.get('Id'), 'Name': era[1], 'ProviderIds': {'Tmdb': want}}
                    t = get('/Items/%s?userId=%s' % (target['Id'], uid))
                    t.pop('Trickplay', None)
                    t.setdefault('ProviderIds', {})['Tmdb'] = want
                    t.update(Name=era[1], ForcedSortName='Pokemon %02d %s' % (era[0] + 1, era[1]),
                             LockedFields=['Name'])
                    jf_req('/Items/%s' % target['Id'], 'POST', body=t, token=tok, timeout=30)
                    eras.append((target, era))
                else:
                    jf_req('/Collections/%s/Items?Ids=%s' % (target['Id'], k['Id']), 'POST', token=tok, timeout=30)
                jf_req('/Collections/%s/Items?Ids=%s' % (b['Id'], k['Id']), 'DELETE', token=tok, timeout=30)
                add_event('info', 'Jellyfin: moved %s to %s' % (k.get('Name'), target.get('Name')), 'copy')
                changed += 1
    except Exception as e:
        add_event('debug', 'Tidying the Pokémon collections in Jellyfin failed: %s' % e, 'copy')
    return changed


def jf_season_jobs():
    # Only names. Season posters in Jellyfin are picked by hand (24.14.5): Rip Station no longer sets any.
    jf_name_seasons()
    jf_pokemon_collections()


def name_seasons_later(delays=(60, 300)):
    """Jellyfin adds a new season during its scan, so name seasons a little after each filing."""
    for d in delays:
        tm = threading.Timer(d, jf_season_jobs)
        tm.daemon = True
        tm.start()


def after_filed():
    """Something was added to Movies, TV Shows or Home Stuff: have Jellyfin pick it up now."""
    if jf_conf().get('token'):
        threading.Thread(target=jf_refresh, daemon=True, name='jellyfin-scan').start()
        name_seasons_later()
    for delay in (5, 90, 300):                      # the library on the page: now (folder list), then once Jellyfin has it
        tm = threading.Timer(delay, lambda: (LIB.update(t=0), TVLIB.update(t=0)))
        tm.daemon = True                             # never keeps Rip Station (or a test) from closing
        tm.start()


# ---------------- the Ripping Library: every movie already ripped ----------------
# From Jellyfin when it is connected (names, years and posters, newest first); otherwise the folders in Movies.
LIB = {'t': 0, 'data': None}
LIB_LOCK = threading.Lock()
LIB_TTL = 120


def jf_user_id():
    c = jf_conf()
    if not c.get('uid'):
        me = jf_req('/Users/Me', token=c.get('token'))
        c = jf_conf(); c['uid'] = me.get('Id'); jf_save(c)
    return c.get('uid')


def folder_library():
    out = []
    try:
        names = os.listdir(MOVIES)
    except Exception:
        names = []
    for n in names:
        full = os.path.join(MOVIES, n)
        if n.startswith('.') or n.startswith('@') or n.startswith('#') or not os.path.isdir(full):
            continue
        m = re.match(r'^(.*?)\s*\((\d{4})\)$', ID_TAG_RE.sub('', n))
        try:
            added = os.path.getmtime(full)
        except Exception:
            added = 0
        out.append({'name': m.group(1) if m else n, 'year': int(m.group(2)) if m else None, 'poster': None, '_t': added})
    out.sort(key=lambda x: -x['_t'])
    for x in out:
        x.pop('_t')
    return out


def best_sound(streams):
    """The sound worth knowing about in a Jellyfin movie: Dolby TrueHD Atmos, and DTS:X or else DTS-HD Master Audio.
    [{'f': 'atmos'|'dtsx'|'dtshd', 'ch': '7.1'}], Dolby first. Commentary tracks don't count."""
    rank = {'atmos': 0, 'dtsx': 1, 'dtshd': 2}
    found = {}
    for st in streams or []:
        if not isinstance(st, dict) or st.get('Type') != 'Audio':
            continue
        text = ' '.join(str(st.get(k) or '') for k in ('Codec', 'Profile', 'DisplayTitle', 'Title')).lower()
        if 'commentary' in text:
            continue
        codec = str(st.get('Codec') or '').lower()
        if 'atmos' in text and ('truehd' in text or codec == 'truehd'):
            f = 'atmos'
        elif re.search(r'dts[:\- ]?x\b', text):
            f = 'dtsx'
        elif re.search(r'dts-?hd ma|dts-?hd master|dts-hd-ma|dtshd-ma', text):
            f = 'dtshd'
        else:
            continue
        n = st.get('Channels') or 0
        ch = {1: 'mono', 2: 'stereo', 6: '5.1', 7: '6.1', 8: '7.1'}.get(int(n), '%d ch' % int(n) if n else '')
        if f not in found or (n or 0) > found[f][1]:
            found[f] = (ch, n or 0)
    if 'dtsx' in found:
        found.pop('dtshd', None)                     # DTS:X is the better of the two
    return [{'f': f, 'ch': found[f][0]} for f in sorted(found, key=rank.get)]


PICTURE_NAMES = {'sdr': 'SDR', 'hdr10': 'HDR10', 'hdr10plus': 'HDR10+', 'hlg': 'HLG', 'dovi': 'Dolby Vision',
                 'doviwithhdr10': 'Dolby Vision', 'doviwithhdr10plus': 'Dolby Vision', 'doviwithhlg': 'Dolby Vision',
                 'doviwithsdr': 'Dolby Vision', 'doviwithel': 'Dolby Vision', 'doviwithelhdr10plus': 'Dolby Vision',
                 'doviinvalid': 'HDR10', 'hdr': 'HDR10'}


def best_picture(streams):
    """The picture of a Jellyfin movie as the page names it: 'SDR', 'HDR10', 'HDR10+', 'Dolby Vision' or 'HLG',
    from the main video stream's VideoRangeType (VideoRange when that is missing). '' when Jellyfin doesn't say."""
    for st in streams or []:
        if not isinstance(st, dict) or st.get('Type') != 'Video':
            continue
        kind = re.sub(r'[^a-z0-9]', '', str(st.get('VideoRangeType') or '').lower())
        if kind in PICTURE_NAMES:
            return PICTURE_NAMES[kind]
        if kind.startswith('dovi'):
            return 'Dolby Vision'
        rng = str(st.get('VideoRange') or '').lower()
        return 'SDR' if rng == 'sdr' else 'HDR10' if rng == 'hdr' else ''
    return ''


def library(force=False):
    with LIB_LOCK:
        if not force and LIB['data'] is not None and time.time() - LIB['t'] < LIB_TTL:
            return LIB['data']
        data = None
        tok = jf_conf().get('token')
        if tok:
            try:
                r = jf_req('/Items?userId=%s&IncludeItemTypes=Movie&Recursive=true&SortBy=DateCreated&SortOrder=Descending'
                           '&Limit=3000&EnableUserData=false&Fields=MediaStreams' % urllib.parse.quote(jf_user_id() or ''), token=tok, timeout=40)
                items = [{'name': i.get('Name') or '', 'year': i.get('ProductionYear'), 'sound': best_sound(i.get('MediaStreams')), 'picture': best_picture(i.get('MediaStreams')),
                          'poster': ('/libposter/%s.jpg' % i['Id']) if (i.get('ImageTags') or {}).get('Primary') and re.match(r'^[0-9a-f]{32}$', i['Id']) else None}
                         for i in (r.get('Items') or []) if i.get('Id')]
                if items:
                    data = {'source': 'jellyfin', 'items': items}
            except Exception as e:
                add_event('debug', 'Could not read the library from Jellyfin: %s' % e, 'app')
        if data is None:
            data = {'source': 'folders', 'items': folder_library()}
        LIB.update(t=time.time(), data=data)
        return data


def lib_poster_file(item_id):
    """A Jellyfin poster, fetched once and kept in data/posters. Returns the file path or None."""
    if not re.match(r'^[0-9a-f]{32}$', item_id or ''):
        return None
    p = os.path.join(POSTERS, 'jf-%s.jpg' % item_id)
    if os.path.isfile(p) and os.path.getsize(p) > 0:
        return p
    c = jf_conf()
    if not c.get('token'):
        return None
    try:
        req = urllib.request.Request(jf_base() + '/Items/%s/Images/Primary?maxHeight=440&quality=88' % item_id, headers={
            'User-Agent': UA, 'Authorization': 'MediaBrowser Client="Rip Station", Device="NAS", DeviceId="%s", Version="%s", Token="%s"' % (jf_device_id(), VERSION, c['token'])})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
        if len(data) < 200:
            return None
        tmp = p + '.tmp%d' % threading.get_ident()
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, p)
        return p
    except Exception:
        return None


# ---------------- the TV Shows side of the Ripping Library ----------------
# Pokémon shows all 25 seasons as the VIZ Media 'Complete Collection' DVD sets, each with its own box cover and how
# many of its discs are ripped. Discs, episodes and covers from Bulbapedia's Complete Collection list (checked Dec 7,
# 2026; the rips so far match it: Orange Islands 3 discs/34 episodes, Johto League Champions 6/52, Advanced Battle 6/52,
# Battle Dimension 7/52, Rival Destinies 6/49). The covers are fetched once from Bulbagarden Archives and kept in
# data/posters; they are never stored in the repo.
POKEMON_SETS = {   # season: (discs, episodes, Bulbagarden Archives path of the DVD cover)
    1: (9, 78, 'b/b7/Indigo_League_Region_1_The_Complete_Collection.png'),
    2: (3, 34, 'c/c9/Adventures_in_the_Orange_Islands_Region_1_The_Complete_Collection.png'),
    3: (4, 41, 'd/d0/The_Johto_Journeys_Region_1_The_Complete_Collection.png'),
    4: (6, 52, '0/03/Johto_League_Champions_Region_1_The_Complete_Collection.png'),
    5: (7, 64, '7/71/Master_Quest_Region_1_The_Complete_Collection.png'),
    6: (5, 40, 'd/d2/Pok%C3%A9mon_Advanced_Region_1_The_Complete_Collection.png'),
    7: (6, 52, '2/2c/Pok%C3%A9mon_Advanced_Challenge_Region_1_The_Complete_Collection.png'),
    8: (6, 52, 'c/c7/Pok%C3%A9mon_Advanced_Battle_Region_1_The_Complete_Collection.png'),
    9: (6, 47, 'b/b5/Pok%C3%A9mon_Battle_Frontier_Region_1_The_Complete_Collection.png'),
    10: (7, 51, '2/25/Pok%C3%A9mon_the_Series_Diamond_and_Pearl_The_Complete_Season_DVD.png'),
    11: (7, 52, '6/60/Pok%C3%A9mon_the_Series_DP_Battle_Dimension_The_Complete_Season_DVD.png'),
    12: (7, 52, '9/95/Pok%C3%A9mon_the_Series_DP_Galactic_Battles_The_Complete_Season_DVD.png'),
    13: (4, 34, '7/79/Pok%C3%A9mon_the_Series_DP_Sinnoh_League_Victors_The_Complete_Season_DVD.png'),
    14: (8, 48, 'd/d4/Pok%C3%A9mon_the_Series_Black_and_White_The_Complete_Season_DVD.png'),
    15: (6, 49, '0/01/Pok%C3%A9mon_BW_Rival_Destinies_The_Complete_Season.jpg'),
    16: (6, 45, 'a/a5/Adventures_in_Unova_Complete_Set_DVD.jpg'),
    17: (6, 48, '6/62/Pokemon_XY_the_Complete_season.jpg'),
    18: (6, 45, 'c/c9/Pok%C3%A9mon_XY_Kalos_Quest_Complete_Season.jpg'),
    19: (6, 48, '3/3b/Pok%C3%A9mon_XYZ_Complete_Season.jpg'),
    20: (6, 43, '1/12/Pok%C3%A9mon_the_Series_Sun_and_Moon_Region_1_The_Complete_Collection.png'),
    21: (6, 48, '1/19/Pok%C3%A9mon_the_Series_Sun_and_Moon_Ultra_Adventures_The_Complete_Collection_DVD.png'),
    22: (6, 54, 'd/d0/Pokemon_SM_Ultra_Legends_Complete_DVD.jpg'),
    23: (6, 48, 'a/a4/Pok%C3%A9mon_Journeys_Complete_Season.jpg'),
    24: (5, 42, '4/4a/Pok%C3%A9mon_Master_Journeys_Complete_Season.jpg'),
    25: (6, 54, '0/07/Pokemon_ultimate_journeys_the_Complete_season.png')}
COVER_BASE = 'https://archives.bulbagarden.net/media/upload/'
COVER_FAIL = {}                     # season -> when fetching its cover last failed (tried again after an hour)
COVER_LOCK = threading.Lock()
FILED_RE = re.compile(r'^(.*) season (\d+): added episodes (\d+)-(\d+)')
TVLIB = {'t': 0, 'data': None}
TVLIB_LOCK = threading.Lock()


def image_type(data):
    if data[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


COVER_WIDTH = 480                   # the covers come as 1-2 MB pictures; kept as a small JPEG so the page loads fast on a phone


def shrink_cover(p):
    """Makes a big cover a 480-pixel-wide JPEG with ffmpeg. Leaves it as it is if ffmpeg isn't there or fails."""
    exe = shutil.which('ffmpeg')
    if not exe or os.path.getsize(p) <= 250 * 1024:
        return
    out = p + '.small.jpg'
    try:
        subprocess.run([exe, '-v', 'error', '-y', '-i', p, '-vf', 'scale=%d:-2' % COVER_WIDTH, '-q:v', '3', '-frames:v', '1', out],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        with open(out, 'rb') as f:
            ok = image_type(f.read(16)) == 'image/jpeg'
        if ok and os.path.getsize(out) > 2000:
            os.replace(out, p)
    except Exception:
        pass
    finally:
        try:
            os.remove(out)
        except Exception:
            pass


def season_cover_file(season):
    """The DVD cover of a Pokémon season set, fetched once and kept in data/posters. (path, type) or None."""
    if season not in POKEMON_SETS:
        return None
    p = os.path.join(POSTERS, 'pokemon-season-%02d.img' % season)
    with COVER_LOCK:
        try:
            if os.path.getsize(p) > 250 * 1024:    # fetched by 24.13.0 at full size
                shrink_cover(p)
            with open(p, 'rb') as f:
                data = f.read(16)
            if image_type(data):
                return p, image_type(data)
        except Exception:
            pass
        if time.time() - COVER_FAIL.get(season, 0) < 3600:
            return None
        try:
            req = urllib.request.Request(COVER_BASE + POKEMON_SETS[season][2], headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            kind = image_type(data)
            if not kind or len(data) < 2000:
                raise ValueError('not a picture (%d bytes)' % len(data))
            os.makedirs(POSTERS, exist_ok=True)
            tmp = p + '.tmp%d' % threading.get_ident()
            with open(tmp, 'wb') as f:
                f.write(data)
            os.replace(tmp, p)
            shrink_cover(p)
            with open(p, 'rb') as f:
                return p, image_type(f.read(16))
        except Exception as e:
            COVER_FAIL[season] = time.time()
            add_event('debug', 'Could not fetch the DVD cover of Pokémon season %d: %s' % (season, e), 'app')
            return None


def read_all_history():
    out = []
    try:
        with open(HISTORY_FILE, encoding='utf-8') as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def filed_discs(history):
    """{(show key, season): set of disc numbers} for every season disc filed, from the whole history.
    A disc filed twice counts once; a disc without a number on its label counts by its first episode."""
    out = {}
    for row in history:
        if row.get('kind') != 'copy':
            continue
        m = FILED_RE.match(str(row.get('text') or ''))
        if not m:
            continue
        disc = parse_label(str(row.get('label') or '')).get('disc')
        out.setdefault((_show_key(m.group(1)), int(m.group(2))), set()).add(disc if disc else 'e%s' % m.group(3))
    return out


def season_episodes(show_dir):
    """{season: set of episode numbers} from the files in a show's folder (both versions of an episode count once)."""
    out = {}
    try:
        names = os.listdir(show_dir)
    except Exception:
        return out
    for n in names:
        m = re.match(r'(?i)^season\s*(\d+)$', n)
        sd = os.path.join(show_dir, n)
        if not m or not os.path.isdir(sd):
            continue
        eps = out.setdefault(int(m.group(1)), set())
        for f in os.listdir(sd):
            if not f.lower().endswith(('.mkv', '.mp4', '.m4v', '.avi')):
                continue
            e = EP_CODE_RE.search(f)
            if e:
                a = int(e.group(2))
                eps.update(range(a, max(a, int(e.group(3) or a)) + 1))
    return out


def pokemon_seasons(show_dirs, history):
    """The 25 Pokémon seasons: discs ripped out of the set's discs, and episodes on the NAS.
    Every Pokémon folder counts ('Pokemon' and an accented 'Pokémon' left from before 24.12.2 are one show)."""
    eps = {}
    for d in show_dirs or []:
        for n, got in season_episodes(d).items():
            eps.setdefault(n, set()).update(got)
    filed = filed_discs(history)
    out = []
    for n in sorted(POKEMON_SETS):
        total, ep_total = POKEMON_SETS[n][:2]
        have = len([e for e in eps.get(n, ()) if e <= ep_total])
        recorded = len(filed.get(('pokemon', n), ()))
        # Discs ripped before the history was kept, or filed by hand: estimated from the episodes on the NAS.
        guess = total if have >= ep_total else int(round(have * total / float(ep_total)))
        out.append({'season': n, 'title': SEASON_TITLES['pokemon'][n], 'discs': total, 'ripped': min(total, max(recorded, guess)),
                    'episodes': ep_total, 'have': have, 'cover': '/seasoncover/pokemon/%d' % n})
    return out


def jf_season_posters():
    """{show key: {season number: poster url}} from Jellyfin, for shows other than Pokémon. {} if not connected."""
    tok = jf_conf().get('token')
    out = {}
    if not tok:
        return out
    try:
        uid = urllib.parse.quote(jf_user_id() or '')
        series = jf_req('/Items?userId=%s&IncludeItemTypes=Series&Recursive=true&Fields=Path&Limit=2000' % uid, token=tok, timeout=30)
        for sr in series.get('Items') or []:
            folder = os.path.basename((sr.get('Path') or '').rstrip('/\\'))
            seasons = {}
            for se in jf_req('/Shows/%s/Seasons?userId=%s' % (sr['Id'], uid), token=tok, timeout=30).get('Items') or []:
                if se.get('IndexNumber') is not None and (se.get('ImageTags') or {}).get('Primary') and re.match(r'^[0-9a-f]{32}$', se.get('Id') or ''):
                    seasons[se['IndexNumber']] = '/libposter/%s.jpg' % se['Id']
            show = {'poster': '/libposter/%s.jpg' % sr['Id'] if (sr.get('ImageTags') or {}).get('Primary') and re.match(r'^[0-9a-f]{32}$', sr.get('Id') or '') else None,
                    'seasons': seasons}
            for k in {_show_key(folder), _show_key(sr.get('Name'))} - {''}:
                out[k] = show
    except Exception as e:
        add_event('debug', 'Could not read the season posters from Jellyfin: %s' % e, 'app')
    return out


PICTURE_RANK = {'Dolby Vision': 0, 'HDR10+': 1, 'HDR10': 2, 'HLG': 3, 'SDR': 4}


def season_formats(episodes):
    """{(show key, season): {'picture': ..., 'sound': [...]}} from Jellyfin episodes (with MediaStreams).
    A season's picture is the one most of its episodes have (the better one on a tie); its sound is every notable
    format that at least half of its episodes have, with the most channels seen."""
    groups = {}
    for ep in episodes or []:
        if not isinstance(ep, dict) or ep.get('ParentIndexNumber') is None:
            continue
        key = _show_key(ep.get('SeriesName'))
        if key:
            groups.setdefault((key, int(ep['ParentIndexNumber'])), []).append(ep.get('MediaStreams'))
    out = {}
    for k, streams in groups.items():
        pics = {}
        for st in streams:
            p = best_picture(st)
            if p:
                pics[p] = pics.get(p, 0) + 1
        picture = min(pics, key=lambda p: (-pics[p], PICTURE_RANK.get(p, 9))) if pics else ''
        seen, chans = {}, {}
        for st in streams:
            for a in best_sound(st):
                seen[a['f']] = seen.get(a['f'], 0) + 1
                n = {'mono': 1, 'stereo': 2, '5.1': 6, '6.1': 7, '7.1': 8}.get(a['ch'], 0)
                if a['f'] not in chans or n > chans[a['f']][1]:
                    chans[a['f']] = (a['ch'], n)
        rank = {'atmos': 0, 'dtsx': 1, 'dtshd': 2}
        sound = [{'f': f, 'ch': chans[f][0]} for f in sorted(seen, key=rank.get) if seen[f] * 2 >= len(streams)]
        out[k] = {'picture': picture, 'sound': sound}
    return out


def jf_season_formats():
    """season_formats() for every episode in Jellyfin. {} if not connected."""
    tok = jf_conf().get('token')
    if not tok:
        return {}
    try:
        r = jf_req('/Items?userId=%s&IncludeItemTypes=Episode&Recursive=true&EnableUserData=false&EnableImages=false'
                   '&Fields=MediaStreams&Limit=20000' % urllib.parse.quote(jf_user_id() or ''), token=tok, timeout=90)
        return season_formats(r.get('Items'))
    except Exception as e:
        add_event('debug', "Could not read the episodes' sound and picture from Jellyfin: %s" % e, 'app')
        return {}


def tv_library(force=False):
    """Every show in TV Shows with its seasons. Pokémon: all 25 season sets with discs ripped; others: the seasons on the NAS."""
    with TVLIB_LOCK:
        if not force and TVLIB['data'] is not None and time.time() - TVLIB['t'] < LIB_TTL:
            return TVLIB['data']
        jf = jf_season_posters()
        history = read_all_history()
        shows = []
        try:
            names = sorted(os.listdir(TV), key=lambda s: fold(s))
        except Exception:
            names = []
        poke_dirs = []
        for n in names:
            full = os.path.join(TV, n)
            if n.startswith(('.', '@', '#')) or not os.path.isdir(full):
                continue
            key = _show_key(n)
            title = re.sub(r'\s*\(\d{4}\)$', '', n).strip()
            if key == 'pokemon':
                poke_dirs.append(full)
                continue
            eps = season_episodes(full)
            if not any(eps.values()):
                continue
            posters = (jf.get(key) or {}).get('seasons') or {}
            seasons = [{'season': s, 'title': (SEASON_TITLES.get(key) or {}).get(s), 'have': len(eps[s]),
                        'poster': posters.get(s) or (jf.get(key) or {}).get('poster')} for s in sorted(eps) if eps[s]]
            shows.append({'name': title, 'pokemon': False, 'seasons': seasons})
        # one Pokémon show, also before anything is ripped (the sets still to rip)
        shows.insert(0, {'name': 'Pokémon', 'pokemon': True, 'seasons': pokemon_seasons(poke_dirs, history)})
        shows.sort(key=lambda s: (not s['pokemon'], fold(s['name'])))
        fmt = jf_season_formats()
        for sh in shows:
            for se in sh['seasons']:
                f = fmt.get((_show_key(sh['name']), se['season'])) or {}
                se['picture'], se['sound'] = f.get('picture') or '', f.get('sound') or []
        data = {'shows': shows}
        TVLIB.update(t=time.time(), data=data)
        return data


# ---------------- Pokémon Queue: DVD episodes upscaled to 1080p on the gaming PC ----------------
# Pokémon TV discs are DVDs (480p). Each Pokémon DVD episode is filed as usual, named '... - 480p DVD.mkv', and put in
# this queue. A small program on a Windows gaming PC (the 'Pokémon Upscaler', pc-upscaler/) asks for the next
# episode, upscales it to 1080p on the graphics card and writes the result into TV Shows/.upscale (Jellyfin skips dot
# folders). Rip Station checks it, files it next to the DVD episode as '... - 1080p Upscale.mkv' and asks Jellyfin to
# show the two as one episode with two versions; Jellyfin picks the higher resolution by default. The DVD file is
# never changed. The PC is let in once: it asks, and the request is approved in the Pokémon tab (with the PIN).
UP_FILE = os.path.join(DATA, 'upscale.json')
UP_DIR = os.path.join(TV, '.upscale')                       # where the PC drops finished upscales
DVD_TAG = ' - 480p DVD'
UP_TAG = ' - 1080p Upscale'
UP_LEASE = int(os.environ.get('RS_UP_LEASE', '900'))        # no word from the PC this long = start that episode over
UP_LINK_TRIES = int(os.environ.get('RS_UP_LINK_TRIES', '40'))
UP_LINK_WAIT = float(os.environ.get('RS_UP_LINK_WAIT', '45'))
UP_SLOTS = 4                                                # most episodes one PC may work on at the same time
UP_LOCK = threading.RLock()
UP = {'data': None}
UP_PAIR = {}                                                # code -> {'name', 'until', 'token', 'denied'}
EP_CODE_RE = re.compile(r'(?i)\bS(\d+)E(\d+)(?:-E?(\d+))?')


def fold(s):
    """Lower-case letters and digits only, with accents removed ('Pokémon' -> 'pokemon')."""
    import unicodedata
    s = unicodedata.normalize('NFKD', s or '')
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in s if not unicodedata.combining(c)).lower())


def nfc(s):
    import unicodedata
    return unicodedata.normalize('NFC', s or '')


def is_pokemon(name):
    return 'pokemon' in fold(name)


def video_info(path, timeout=60):
    """(width, height, seconds) of a video file, or None if ffprobe can't tell."""
    exe = shutil.which('ffprobe')
    if not exe or not os.path.exists(path):
        return None
    try:
        out = subprocess.run([exe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration',
                              '-of', 'json', path], capture_output=True, text=True, timeout=timeout).stdout
        j = json.loads(out or '{}')
        st = (j.get('streams') or [{}])[0]
        return int(st.get('width') or 0), int(st.get('height') or 0), float((j.get('format') or {}).get('duration') or 0)
    except Exception:
        return None


def is_sd_file(path, meta=None):
    """A DVD-resolution video (576 lines or fewer)."""
    if meta and meta.get('sd') is not None:                 # test hook / set by the ripper
        return bool(meta['sd'])
    v = video_info(path)
    return bool(v and 0 < v[1] <= 576)


def up_data():
    with UP_LOCK:
        if UP['data'] is None:
            try:
                with open(UP_FILE, encoding='utf-8') as f:
                    UP['data'] = json.load(f)
            except Exception:
                UP['data'] = {}
            UP['data'].setdefault('paused', False)
            UP['data'].setdefault('items', [])
            UP['data'].setdefault('pcs', {})
            UP['data'].setdefault('atOnce', 2)          # episodes the PC upscales at the same time (page setting)
        return UP['data']


def up_save():
    with UP_LOCK:
        tmp = UP_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(up_data(), f)
        os.replace(tmp, UP_FILE)


def up_find(item_id):
    for it in up_data()['items']:
        if it['id'] == item_id:
            return it
    return None


def up_label(rel):
    parts = rel.replace('\\', '/').split('/')
    show = re.sub(r'\s*\(\d{4}\)$', '', parts[0]).strip()
    m = EP_CODE_RE.search(parts[-1])
    return '%s %s' % (show, m.group(0).upper()) if m else os.path.splitext(parts[-1])[0]


def up_add(path):
    """Put a filed DVD episode in the Pokémon Queue (once)."""
    rel = os.path.relpath(path, TV).replace(os.sep, '/')
    with UP_LOCK:
        d = up_data()
        iid = hashlib.sha1(nfc(rel).encode('utf-8')).hexdigest()[:12]
        if up_find(iid):
            return None
        it = {'id': iid, 'rel': rel, 'label': up_label(rel), 'status': 'waiting', 'added': now_str(), 'pct': 0, 'step': '',
              'error': '', 'note': '', 'tries': 0}
        d['items'].append(it)
        up_save()
    return it


def up_upscaled_name(rel):
    base, ext = os.path.splitext(rel)
    if base.endswith(DVD_TAG):
        base = base[:-len(DVD_TAG)]
    return base + UP_TAG + ext


def up_reap():
    """An episode the PC stopped reporting on goes back in line."""
    with UP_LOCK:
        changed = False
        for it in up_data()['items']:
            if it['status'] == 'working' and time.time() - it.get('heard', 0) > UP_LEASE:
                it.update(status='waiting', pct=0, step='', note='The PC stopped answering, so this episode starts over.')
                add_event('warn', '%s: the PC stopped answering - it goes back in the Pokémon Queue' % it['label'], 'app')
                changed = True
        if changed:
            up_save()


def up_public():
    """The short version for the page's state."""
    up_reap()
    with UP_LOCK:
        d = up_data()
        counts = collections.Counter(it['status'] for it in d['items'])
        working = sorted((it for it in d['items'] if it['status'] == 'working'), key=lambda it: (it.get('slot', 1), it.get('started', '')))
        pcs = sorted(d['pcs'].values(), key=lambda p: -p.get('seen', 0))
        pc = pcs[0] if pcs else None
        hw = (pc or {}).get('hw') if pc and time.time() - pc.get('hwAt', 0) < 60 else None
        cur = [dict({k: it.get(k) for k in ('id', 'label', 'pct', 'step', 'fps', 'eta', 'worker')}, slot=it.get('slot', 1), hw=hw)
               for it in working]
        pend = [{'code': c, 'name': p['name']} for c, p in UP_PAIR.items() if not p.get('token') and not p.get('denied') and time.time() < p['until']]
        return {'paused': d['paused'], 'atOnce': up_at_once(), 'total': len(d['items']), 'waiting': counts['waiting'], 'working': counts['working'],
                'filing': counts['filing'] + counts['linking'], 'done': counts['done'], 'failed': counts['failed'],
                'current': cur[0] if cur else None, 'currents': cur,
                'pc': {'name': pc['name'], 'ago': round(time.time() - pc.get('seen', 0))} if pc else None, 'pair': pend}


def up_at_once():
    try:
        return max(1, min(UP_SLOTS, int(up_data().get('atOnce') or 2)))
    except (TypeError, ValueError):
        return 2


def up_list():
    up_reap()
    with UP_LOCK:
        order = {'working': 0, 'filing': 1, 'linking': 1, 'failed': 2, 'waiting': 3, 'done': 4}
        items = sorted(up_data()['items'], key=lambda it: (order.get(it['status'], 5), it.get('finished', '') if it['status'] == 'done' else ''))
        done = [it for it in items if it['status'] == 'done']
        rest = [it for it in items if it['status'] != 'done']
        return {'summary': up_public(), 'items': rest + list(reversed(done))[:300], 'doneHidden': max(0, len(done) - 300)}


def up_merge(rel, out_rel):
    """Asks Jellyfin to show the DVD and the upscaled file as one episode. 'merged', 'waiting' (not scanned in yet) or
    'nojf'. Raises on a Jellyfin error."""
    c = jf_conf()
    tok = c.get('token')
    if not tok:
        return 'nojf'
    uid = jf_user_id()
    parts = rel.split('/')
    show_folder = nfc(parts[0])
    m = re.search(r'(?i)season\s*(\d+)', parts[1]) if len(parts) > 2 else None
    want = {nfc(os.path.basename(rel)), nfc(os.path.basename(out_rel))}
    r = jf_req('/Items?userId=%s&IncludeItemTypes=Series&Recursive=true&Fields=Path&Limit=2000' % urllib.parse.quote(uid or ''), token=tok, timeout=30)
    series = [i for i in r.get('Items') or [] if nfc(os.path.basename((i.get('Path') or '').rstrip('/\\'))) == show_folder]
    if not series:
        return 'waiting'
    q = '/Shows/%s/Episodes?userId=%s&Fields=Path,MediaSources' % (series[0]['Id'], urllib.parse.quote(uid or ''))
    if m:
        q += '&season=%d' % int(m.group(1))
    eps = jf_req(q, token=tok, timeout=40).get('Items') or []
    ids = []
    for e in eps:
        names = {nfc(os.path.basename(e.get('Path') or ''))} | {nfc(os.path.basename(s.get('Path') or '')) for s in e.get('MediaSources') or []}
        if want <= names:
            return 'merged'
        if names & want:
            ids.append(e['Id'])
    if len(ids) < 2:
        return 'waiting'
    jf_req('/Videos/MergeVersions?ids=%s' % ','.join(ids[:2]), 'POST', token=tok, timeout=40)
    return 'merged'


def up_finish(it, ok, msg):
    with UP_LOCK:
        it.update(status='done' if ok else 'failed', finished=now_str(), step='', note=msg if ok else '', error='' if ok else msg)
        up_save()
        left = sum(1 for x in up_data()['items'] if x['status'] in ('waiting', 'working', 'filing', 'linking'))
    add_event('ok' if ok else 'error', '%s: %s' % (it['label'], msg if ok else 'upscale not filed - ' + msg), 'app')
    if ok and not left:
        notify('Pokémon upscaling done', 'Every episode in the Pokémon Queue is upscaled to 1080p.')
    elif not ok:
        notify('Pokémon upscale problem', '%s: %s' % (it['label'], msg))


def up_file(item_id):
    """The PC finished an episode: check the file, file it next to the DVD episode, then link the two in Jellyfin."""
    it = up_find(item_id)
    if not it:
        return
    src = os.path.join(UP_DIR, item_id + '.mkv')
    orig = os.path.join(TV, it['rel'])
    try:
        if not os.path.isfile(src):
            raise RuntimeError("the upscaled file didn't arrive on the NAS")
        if not os.path.isfile(orig):
            raise RuntimeError('the DVD episode is no longer at %s' % it['rel'])
        a, b = video_info(orig), video_info(src)
        if b and b[1] and b[1] < 1000:
            raise RuntimeError('the upscaled file is only %dx%d' % (b[0], b[1]))
        if a and b and a[2] and b[2] and abs(a[2] - b[2]) > 3:
            raise RuntimeError('the upscaled file is %s long but the DVD episode is %s' % (fmt_time(b[2]), fmt_time(a[2])))
        out_rel = up_upscaled_name(it['rel'])
        dest = os.path.join(TV, out_rel)
        if os.path.exists(dest):                           # upscaled again (a retry): the new one replaces the old one
            os.remove(dest)
        move_verified(src, dest, TV)
        with UP_LOCK:
            it.update(status='linking', out=out_rel, step='Showing both versions as one episode in Jellyfin', pct=100)
            up_save()
        after_filed()
    except Exception as e:
        try: os.remove(src)
        except Exception: pass
        return up_finish(it, False, str(e))
    for n in range(UP_LINK_TRIES):
        time.sleep(UP_LINK_WAIT if n else min(UP_LINK_WAIT, 20))
        try:
            r = up_merge(it['rel'], out_rel)
        except urllib.error.HTTPError as e:
            r = 'error'
            add_event('debug', '%s: Jellyfin could not group the versions yet (%s)' % (it['label'], e), 'app')
        except Exception as e:
            r = 'error'
            add_event('debug', '%s: grouping the versions in Jellyfin failed (%s)' % (it['label'], e), 'app')
        if r == 'merged':
            return up_finish(it, True, 'upscaled to 1080p and added as a second version (the default)')
        if r == 'nojf':
            return up_finish(it, True, 'upscaled to 1080p. Connect Jellyfin in Settings so both versions show as one episode')
        if n in (2, 10):
            after_filed()
    up_finish(it, True, "upscaled to 1080p, but Jellyfin hasn't shown both versions as one episode yet. "
                        'Use Group Versions on the two episodes in the Jellyfin web page')


def up_scan():
    """Finds Pokémon DVD episodes already on the NAS that aren't in the queue (for example after a restore)."""
    n = 0
    try:
        shows = [d for d in os.listdir(TV) if is_pokemon(d) and os.path.isdir(os.path.join(TV, d))]
    except Exception:
        shows = []
    for show in shows:
        for root, _dirs, files in os.walk(os.path.join(TV, show)):
            for f in sorted(files):
                p = os.path.join(root, f)
                if f.lower().endswith('.mkv') and os.path.splitext(f)[0].endswith(DVD_TAG) and \
                        not os.path.exists(os.path.join(TV, up_upscaled_name(os.path.relpath(p, TV)))) and up_add(p):
                    n += 1
    add_event('info', 'Pokémon Queue: %s' % ('added %d DVD episode(s) that were not upscaled yet' % n if n else 'every Pokémon DVD episode is already in the queue'), 'app')


def up_cmd(name, arg):
    with UP_LOCK:
        d = up_data()
        if name == 'up-pause':
            d['paused'] = True
            for it in d['items']:
                if it['status'] == 'working':
                    it.update(status='waiting', pct=0, step='', note='Paused. This episode starts over when the queue is resumed.')
            add_event('info', 'Pokémon Queue paused: the PC stops upscaling now', 'app')
        elif name == 'up-resume':
            d['paused'] = False
            add_event('info', 'Pokémon Queue resumed', 'app')
        elif name == 'up-atonce' and str(arg).isdigit() and 1 <= int(arg) <= 3:
            n = int(arg)
            d['atOnce'] = n
            stopped = 0
            for it in d['items']:
                if it['status'] == 'working' and it.get('slot', 1) > n:
                    it.update(status='waiting', pct=0, step='', note='Stopped so the PC upscales fewer episodes at once. It starts over later.')
                    stopped += 1
            add_event('info', 'Pokémon Queue: the PC now upscales %d %s at the same time%s' % (n, 'episode' if n == 1 else 'episodes',
                      ' (%d stopped for now)' % stopped if stopped else ''), 'app')
        elif name == 'up-retry':
            for it in d['items']:
                if (arg == 'failed' and it['status'] == 'failed') or it['id'] == arg:
                    it.update(status='waiting', pct=0, step='', error='', note='', tries=0)
        elif name == 'up-remove':
            d['items'] = [it for it in d['items'] if not (it['id'] == arg and it['status'] in ('waiting', 'failed', 'done'))]
        elif name in ('up-allow', 'up-deny'):
            p = UP_PAIR.get(arg)
            if p and time.time() < p['until']:
                if name == 'up-allow':
                    tok = hashlib.sha256(('%s-%s-%s' % (time.time(), os.getpid(), arg)).encode() + os.urandom(16)).hexdigest()
                    d['pcs'][tok] = {'name': p['name'], 'added': now_str(), 'seen': time.time()}
                    p['token'] = tok
                    add_event('ok', "%s can now do the Pokémon upscaling" % p['name'], 'app')
                else:
                    p['denied'] = True
                    add_event('info', '%s was not let in' % p['name'], 'app')
        elif name == 'up-forget-pc':
            d['pcs'] = {}
            for it in d['items']:
                if it['status'] == 'working':
                    it.update(status='waiting', pct=0, step='')
            add_event('info', 'Pokémon Queue: the PC was disconnected. It has to ask again to be let in.', 'app')
        elif name == 'up-scan':
            threading.Thread(target=up_scan, daemon=True, name='up-scan').start()
            return
        up_save()


def up_worker(path, token, j):
    """The PC's calls. Returns (http code, reply)."""
    with UP_LOCK:
        d = up_data()
        pc = d['pcs'].get(token) if token else None
        name = str(j.get('name') or 'PC')[:60]
        if path == '/api/upscale/hello':
            if pc:
                pc.update(seen=time.time(), name=name)
                return 200, {'ok': True, 'paused': d['paused'], 'atOnce': up_at_once()}
            code = str(j.get('code') or '')
            p = UP_PAIR.get(code)
            if p and time.time() < p['until']:
                if p.get('token'):
                    UP_PAIR.pop(code, None)
                    return 200, {'token': p['token']}
                if p.get('denied'):
                    UP_PAIR.pop(code, None)
                    return 200, {'denied': True}
                return 200, {'pending': code}
            for c in [c for c, p in UP_PAIR.items() if time.time() >= p['until']]:
                UP_PAIR.pop(c, None)
            code = '%06d' % (int.from_bytes(os.urandom(4), 'big') % 1000000)
            UP_PAIR[code] = {'name': name, 'until': time.time() + 1800, 'token': None}
            add_event('warn', "The PC '%s' asks to do the Pokémon upscaling. Let it in from the Pokémon tab (code %s)." % (name, code), 'app')
            notify('Pokémon Upscaler', "%s asks to be let in. Open Rip Station, Pokémon tab (code %s)." % (name, code))
            return 200, {'pending': code}
        if not pc:
            return 401, {'error': 'not let in'}
        pc['seen'] = time.time()
        if path == '/api/upscale/next':
            up_reap()
            if d['paused']:
                return 200, {'item': None, 'paused': True, 'atOnce': up_at_once()}
            try:                                            # the PC can work on a few episodes at once, one per slot
                slot = max(1, min(UP_SLOTS, int(j.get('slot') or 1)))
            except (TypeError, ValueError):
                slot = 1
            if slot > up_at_once():                         # "Episodes at once" on the page is lower than this slot
                return 200, {'item': None, 'paused': False, 'atOnce': up_at_once(), 'slotOff': True}
            it = next((x for x in d['items'] if x['status'] == 'working' and x.get('pc') == token and x.get('slot', 1) == slot), None) or \
                next((x for x in d['items'] if x['status'] == 'waiting'), None)
            if not it:
                return 200, {'item': None, 'paused': False, 'atOnce': up_at_once()}
            it.update(status='working', pc=token, slot=slot, worker=pc['name'], started=now_str(), heard=time.time(), pct=0, step='Starting',
                      fps=0, eta=-1, note='', error='', tries=it.get('tries', 0) + 1)
            up_save()
            add_event('info', '%s: upscaling started on %s' % (it['label'], pc['name']), 'app')
            return 200, {'item': {'id': it['id'], 'rel': it['rel'], 'label': it['label']}, 'atOnce': up_at_once()}
        it = up_find(str(j.get('id') or ''))
        mine = bool(it and it['status'] == 'working' and it.get('pc') == token)
        if path == '/api/upscale/progress':
            if not mine or d['paused']:
                return 200, {'go': False}
            it.update(heard=time.time(), pct=round(float(j.get('pct') or 0), 1), step=str(j.get('step') or '')[:120],
                      fps=round(float(j.get('fps') or 0), 1), eta=int(j.get('eta') if j.get('eta') is not None else -1))
            hw = j.get('pc') if isinstance(j.get('pc'), dict) else {}
            hw = {k: round(float(hw[k]), 1) for k in ('cpu', 'cpuTemp', 'gpu', 'gpuTemp', 'gpuPower', 'vram', 'vramTotal')
                  if isinstance(hw.get(k), (int, float)) and not isinstance(hw[k], bool) and hw[k] >= 0}
            if hw or 'pc' in j:                             # with two slots, a report without readings keeps the last ones
                pc['hw'] = hw
                pc['hwAt'] = time.time()
            return 200, {'go': True}
        if path == '/api/upscale/done':
            if not mine:
                return 200, {'ok': False}
            it.update(status='filing', step='Checking the upscaled file', pct=100, eta=0)
            up_save()
            threading.Thread(target=up_file, args=(it['id'],), daemon=True, name='up-file').start()
            return 200, {'ok': True}
        if path == '/api/upscale/fail':
            if not mine:
                return 200, {'ok': False}
            why = str(j.get('error') or 'unknown problem')[:400]
            if it.get('tries', 0) < 2:
                it.update(status='waiting', pct=0, step='', note='Try %d failed (%s). Trying again.' % (it.get('tries', 0), why))
                add_event('warn', '%s: upscaling failed on the PC (%s) - trying again' % (it['label'], why), 'app')
                up_save()
            else:
                up_save()
                up_finish(it, False, 'upscaling failed on the PC: ' + why)
            return 200, {'ok': True}
    return 404, {'error': 'not found'}


def up_init():
    """At startup: the drop folder exists, and episodes left mid-filing are checked again."""
    try:
        if os.path.isdir(TV):
            make_dirs(UP_DIR, TV)
    except Exception as e:
        add_event('debug', 'Could not make the upscale folder: %s' % e, 'app')
    with UP_LOCK:
        for it in up_data()['items']:
            if it['status'] in ('filing', 'linking'):
                if it['status'] == 'filing' and os.path.isfile(os.path.join(UP_DIR, it['id'] + '.mkv')):
                    threading.Thread(target=up_file, args=(it['id'],), daemon=True, name='up-file').start()
                elif it['status'] == 'linking':
                    it.update(status='done', step='', note='upscaled to 1080p')
                else:
                    it.update(status='waiting', step='', pct=0)
        up_save()


def stop_now(and_eject):
    """Stop button / Eject during a rip: stop whatever is running right away, from the web thread."""
    busy = S.get('phase') in ('ripping', 'reading', 'deciding')
    if busy:
        R.cancel = True
        if and_eject:
            R.eject_after = True
        kill_makemkv()
        add_event('warn', 'Stopping this rip' + (' and ejecting the disc' if and_eject else ''))
        if and_eject:
            def fallback():
                # if the drive is so stuck that the rip can't wind down, open the tray anyway
                t0 = time.time()
                while time.time() - t0 < 25:
                    if S.get('phase') not in ('ripping', 'reading', 'deciding'):
                        return
                    kill_makemkv()
                    time.sleep(1)
                add_event('warn', 'The drive is not answering - trying to open the tray directly')
                eject()
            threading.Thread(target=fallback, daemon=True).start()
    return busy


def switch_method(arg):
    """The Method 1 / 2 / 3 switch on the page. A pick of Method 1 or 2 holds for the rest of this disc; a title that's
    ripping stops and goes on with the picked method. Method 3 (the whole disc in one run) stays on for the next discs
    until Method 1 or 2 is picked; on a disc that already has titles ripped it starts with the next disc."""
    if arg not in ('1', '2', '3'):
        return 'unknown method'
    want = int(arg)
    d = S.get('disc') or {}
    if S.get('phase') not in ('reading', 'deciding', 'ripping') or not d:
        return 'nothing is ripping'
    s = get_settings()
    if bool(s.get('method3')) != (want == 3):
        s['method3'] = want == 3
        save_settings(s)
    if want != 3:
        d.pop('m3note', None)
    if want == 3 and R.method != 3 and any(r.get('status') in ('done', 'kept') for r in d.get('titles') or []):
        d['want'] = 3
        d['m3note'] = 'Method 3 starts with the next disc, since this one already has titles ripped.'
        add_event('info', 'Method 3 picked on the page - it starts with the next disc, since this one already has titles ripped')
        return None
    d['want'] = want
    if R.method == want and not R.switch:
        return None
    R.method = want
    running = d.get('method')
    add_event('info', 'Method %d picked on the page' % want + (' - switching now' if running and running != want else ' for the rest of this disc')
              + (' (it stays on for the next discs too)' if want == 3 else ''))
    if running and running != want:
        R.switch = True
        kill_makemkv()
    return None


def handle_cmd(name, arg):
    if name in ('start', 'pause', 'cancel', 'eject', 'force', 'decide-yes', 'decide-no'):
        if name == 'cancel':
            stop_now(False)
            return
        if name == 'eject' and stop_now(True):
            return
        if name in ('decide-yes', 'decide-no'):
            R.decision = 'yes' if name == 'decide-yes' else 'no'
            return
        CMDS.put(name)
    elif name == 'method':
        return switch_method(arg)
    elif name == 'retry-review':
        COPY_CMDS.put(name)
    elif name == 'set-kind':
        err = set_disc_kind(arg)
        if err:
            add_event('warn', "Couldn't change what the disc is: " + err)
        return err
    elif name == 'set-movie':
        err = set_pick(arg)
        if err:
            add_event('warn', "Couldn't change the movie: " + err)
        return err
    elif name == 'move-home' and arg:
        COPY_CMDS.put(('move-home', arg))
    elif name == 'movie-to-tv' and arg:
        COPY_CMDS.put(('movie-to-tv', arg))
    elif name == 'renumber' and arg:
        COPY_CMDS.put(('renumber', arg))
    elif name == 'dv-convert' and arg:
        COPY_CMDS.put(('dv-convert', arg))
    elif name == 'cancel-copy':
        CS.cancel = True
    elif name == 'notify':
        if arg in ('all', 'important', 'off'):
            s = get_settings(); s['notify'] = arg; save_settings(s)
            add_event('info', 'Phone alerts: ' + arg, 'app')
    elif name == 'jellyfin-link':
        jf_link_start()
    elif name == 'jellyfin-unlink':
        jf_unlink()
    elif name == 'cooldown':
        mins = int(arg) if str(arg).isdigit() and int(arg) in (0, 10, 20, 30) else 20
        s = get_settings(); s['cooldown'] = mins; save_settings(s)
        add_event('info', 'Cool-down between long rips: ' + ('off' if not mins else '%d min' % mins), 'app')
    elif name == 'readspeed':
        s = get_settings(); s['readspeed'] = 'careful' if arg == 'careful' else 'auto'; save_settings(s)
        add_event('info', 'Reading: ' + ('slowly for every disc' if arg == 'careful' else 'full speed, slower only when a disc gives trouble'), 'app')
    elif name == 'twodisc':
        on = arg == 'on'
        s = get_settings(); s['twodisc'] = on; save_settings(s)
        add_event('info', 'Two-disc movies: ' + ('on - movie discs are paired up and joined into one movie' if on else 'off'), 'app')
    elif name == 'twodisc-release':
        COPY_CMDS.put('twodisc-release')
    elif name == 'homevideo':
        on = arg == 'on'
        s = get_settings(); s['homevideo'] = on; save_settings(s)
        add_event('info', 'Family discs: ' + ('every disc is treated as a family disc and goes to Home Stuff' if on else 'detected automatically'), 'app')
    elif name == 'dupes-scan':
        dup_run('scan')
    elif name == 'dupes-apply':
        dup_run('apply')
    elif name == 'dupes-all':
        dup_run('all')
    elif name == 'dupes-pair' and '|' in arg:
        dup_run('pair', arg)
    elif name == 'dupes-one' and arg:
        dup_run('one', arg)
    elif name == 'dupes-undo':
        dup_run('undo')
    elif name == 'dupes-cancel':
        DUP['cancel'] = True
    elif name.startswith('up-'):
        up_cmd(name, arg)
    elif name == 'restart-workers':
        for w in WORKERS.values():
            w['restart'] = True


def logo_names():
    """The logos in logos/, by name without the file type ('uhd', 'dts-light', ...)."""
    try:
        names = os.listdir(LOGO_DIR)
    except OSError:
        return []
    return sorted({os.path.splitext(n)[0] for n in names
                   if os.path.splitext(n)[1].lower() in LOGO_TYPES and re.fullmatch(r'[a-z0-9-]+', os.path.splitext(n)[0])})


def logo_file(name):
    """(path, content type) of a logo, or None. A missing light-page version falls back to the normal one."""
    if not re.fullmatch(r'[a-z0-9-]{1,40}', name or ''):
        return None
    for n in (name, name[:-6] if name.endswith('-light') else None):
        for ext, ctype in LOGO_TYPES.items():
            p = os.path.join(LOGO_DIR, n + ext) if n else ''
            if p and os.path.isfile(p):
                return p, ctype
    return None


# Shown in the browser tab when there's no favicon in logos/: a plain amber disc
DISC_ICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Ccircle cx='32' cy='32' "
             "r='29' fill='%23f0b44c'/%3E%3Ccircle cx='32' cy='32' r='19' fill='none' stroke='%23131519' stroke-opacity='.25' "
             "stroke-width='2'/%3E%3Ccircle cx='32' cy='32' r='7' fill='%23131519'/%3E%3C/svg%3E")


def page_html():
    """ui.html with the logo list and the page icons filled in."""
    with open(os.path.join(APP_DIR, 'ui.html'), encoding='utf-8') as f:
        page = f.read()
    names = logo_names()
    head = '<script>window.LOGOS=%s</script>\n' % json.dumps(names)
    head += '<link rel="icon" href="%s">' % ('/logo/favicon' if 'favicon' in names else DISC_ICON)
    if 'apple-touch' in names:
        head += '\n<link rel="apple-touch-icon" href="/logo/apple-touch">'
    return page.replace('<!--ICONS-->', head, 1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            if path == '/':
                self.send(200, page_html(), 'text/html; charset=utf-8')
            elif path.startswith('/logo/'):
                found = logo_file(path[6:])
                if not found:
                    return self.send(404, 'not found', 'text/plain')
                with open(found[0], 'rb') as f:
                    data = f.read()
                self.send_response(200)
                self.send_header('Content-Type', found[1])
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'max-age=86400')
                self.end_headers()
                self.wfile.write(data)
            elif path == '/api/state':
                self.send(200, json.dumps(build_state()))
            elif path == '/api/upscale':
                self.send(200, json.dumps(up_list()))
            elif path == '/api/dupes':
                self.send(200, json.dumps(dup_public()))
            elif path == '/api/library':
                self.send(200, json.dumps(library()))
            elif path == '/api/tvlibrary':
                self.send(200, json.dumps(tv_library()))
            elif path.startswith('/seasoncover/pokemon/'):
                m = re.match(r'^/seasoncover/pokemon/(\d{1,2})$', path)
                found = season_cover_file(int(m.group(1))) if m else None
                if not found:
                    return self.send(404, 'not found', 'text/plain')
                with open(found[0], 'rb') as f:
                    data = f.read()
                self.send_response(200)
                self.send_header('Content-Type', found[1])
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'max-age=604800')
                self.end_headers()
                self.wfile.write(data)
            elif path == '/api/movie-search':
                q = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('q') or [''])[0]
                self.send(200, json.dumps(movie_search(q)))
            elif path.startswith('/libposter/'):
                p = lib_poster_file(os.path.basename(path[11:])[:-4] if path.endswith('.jpg') else '')
                if not p:
                    return self.send(404, 'not found', 'text/plain')
                with open(p, 'rb') as f:
                    data = f.read()
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'max-age=604800')
                self.end_headers()
                self.wfile.write(data)
            elif path.startswith('/poster/'):
                leaf = os.path.basename(urllib.parse.unquote(path[8:]))
                p = os.path.join(POSTERS, leaf)
                if leaf.endswith('.jpg') and os.path.isfile(p):
                    with open(p, 'rb') as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'max-age=86400')
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send(404, 'not found', 'text/plain')
            elif path == '/disclogs':
                import html as _h
                rows = ''.join('<li><a href="/log/%s" target="_blank">%s</a><span>%s</span><small>%s KB</small></li>' % (
                    urllib.parse.quote(x['id']), _h.escape(x['name']), _h.escape(x['id'][:10] + ' ' + x['id'][11:].replace('.', ':')[:5]),
                    max(1, x['bytes'] // 1024)) for x in disc_logs())
                page = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<title>Disc logs</title><style>body{font:15px system-ui,sans-serif;margin:0;padding:16px;background:#16181c;color:#e8e6e1}'
                        'h1{font-size:20px}ul{list-style:none;padding:0;margin:0}li{display:grid;grid-template-columns:1fr auto auto;gap:12px;'
                        'padding:10px 0;border-bottom:1px solid #2c2f35}a{color:#f0b44c;text-decoration:none}span,small{color:#9a978f}</style>'
                        '<h1>Disc logs</h1><p>One log for each disc: reading, ripping, MakeMKV\'s messages and filing. Newest first.</p>'
                        '<ul>%s</ul>' % (rows or '<li>No disc logs yet. The next disc you rip will have one.</li>'))
                self.send(200, page, 'text/html; charset=utf-8')
            elif path == '/api/disclogs':
                self.send(200, json.dumps(disc_logs()))
            elif path.startswith('/log/'):
                fp = job_log_path(urllib.parse.unquote(path[5:]))
                if not fp:
                    return self.send(404, 'That log is gone.', 'text/plain; charset=utf-8')
                with open(fp, encoding='utf-8', errors='replace') as f:
                    self.send(200, f.read()[-4000000:], 'text/plain; charset=utf-8')
            elif path == '/logs':
                files = sorted(glob.glob(os.path.join(LOGS, 'rip-station-*.log')))[-3:]
                text = ''
                for fp in files:
                    with open(fp, encoding='utf-8', errors='replace') as f:
                        text += f.read()
                self.send(200, text[-2000000:] or 'No log yet.', 'text/plain; charset=utf-8')
            else:
                self.send(404, 'not found', 'text/plain')
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try: self.send(500, json.dumps({'error': str(e)}))
            except Exception: pass

    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(n) if n else b''
            path = urllib.parse.urlparse(self.path).path
            if path.startswith('/api/upscale/'):          # the Pokémon Upscaler on the PC (its own key, not the PIN)
                code, reply = up_worker(path, self.headers.get('X-RS-Worker') or '', json.loads(body.decode('utf-8') or '{}'))
                return self.send(code, json.dumps(reply))
            if path != '/api/cmd':
                return self.send(404, '{"error":"not found"}')
            if PIN and (self.headers.get('X-RS-Pin') or '') != PIN:
                return self.send(403, '{"error":"pin"}')
            j = json.loads(body.decode('utf-8') or '{}')
            err = handle_cmd(str(j.get('name', '')), str(j.get('arg', '')))
            if err:
                return self.send(400, json.dumps({'error': err}))
            self.send(200, '{"ok":true}')
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try: self.send(500, json.dumps({'error': str(e)}))
            except Exception: pass


# ---------------- status snapshot + start-up self-check (written to the data folder, read-only info) ----------------
def self_check():
    out = []
    def run(title, cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=90)
            out.append('== %s\n%s%s' % (title, r.stdout[-3000:], r.stderr[-800:]))
        except Exception as e:
            out.append('== %s\nfailed: %s' % (title, e))
    out.append('self-check ' + now_str())
    out.append('makemkvcon: %s' % MAKEMKV)
    if MAKEMKV:
        run('makemkv drive list', [MAKEMKV, '-r', '--cache=1', 'info', 'disc:9999'])
    run('blkid', ['blkid', DRIVE])
    try:
        fd = os.open(DRIVE, os.O_RDONLY | os.O_NONBLOCK)
        try: out.append('drive status code: %s (4 = disc ready, 1 = empty, 2 = tray open)' % fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT))
        finally: os.close(fd)
    except Exception as e:
        out.append('drive open failed: %s' % e)
    out.append('cd-read: %s' % (shutil.which('cd-read') or 'not installed'))
    for share in (MOVIES, TV, HOMEV):
        try:
            st = os.stat(share)
            du = shutil.disk_usage(share)
            names = sorted(os.listdir(share))
            out.append('%s: owner %d:%d mode %o, writable=%s, %.0f GB free, %d entries: %s' % (share, st.st_uid, st.st_gid, st.st_mode & 0o7777, os.access(share, os.W_OK), du.free / 2**30, len(names), ', '.join(names[:40])))
        except Exception as e:
            out.append('%s: %s' % (share, e))
    run('ls movies', ['ls', '-lan', MOVIES])
    run('ls tv', ['ls', '-lan', TV])
    try:
        first = [d for d in sorted(os.listdir(MOVIES)) if not d.startswith('.') and os.path.isdir(os.path.join(MOVIES, d))][:1]
        if first:
            run('ls inside ' + first[0], ['ls', '-lan', os.path.join(MOVIES, first[0])])
    except Exception:
        pass
    conf = read_lines(os.path.join(HOME, '.MakeMKV', 'settings.conf'))
    out.append('makemkv settings: ' + '; '.join(re.sub(r'(app_Key\s*=\s*"T-.{6}).*', r'\1..."', l) for l in conf))
    try:
        with open(os.path.join(DATA, 'selfcheck.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(out) + '\n')
    except Exception:
        pass


def snapshot_loop():
    while not R.quit:
        time.sleep(3)
        try:
            st = build_state(); st['events'] = st['events'][-80:]; st['history'] = st['history'][-10:]
            work = []
            for sd in stage_dirs():
                for fn in sorted(os.listdir(sd)):
                    try: work.append('%s/%s %d' % (os.path.basename(sd), fn, os.path.getsize(os.path.join(sd, fn))))
                    except Exception: pass
            st['work'] = work
            with open(os.path.join(DATA, 'state.json.tmp'), 'w', encoding='utf-8') as f:
                json.dump(st, f)
            os.replace(os.path.join(DATA, 'state.json.tmp'), os.path.join(DATA, 'state.json'))
        except Exception:
            pass


def main():
    add_event('info', 'Rip Station app started', 'app')
    if not MAKEMKV:
        add_event('error', 'makemkvcon was not found in this container', 'app')
    else:
        add_event('debug', 'Using ' + MAKEMKV, 'app')
        try:
            ensure_key()
        except Exception as e:
            add_event('debug', 'Key check failed: %s' % e, 'app')
    dup_restore_report()
    up_init()
    supervise('rip', rip_loop)
    supervise('copy', copy_loop)
    threading.Thread(target=snapshot_loop, daemon=True, name='snapshot').start()
    threading.Thread(target=self_check, daemon=True, name='selfcheck').start()
    name_seasons_later((30,))                      # seasons added while Rip Station was off
    threading.Thread(target=surround_sweep, daemon=True, name='surround').start()
    class QuietServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            # a phone or browser dropping its connection is normal - don't fill the log with it
            if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, OSError)):
                return
            super().handle_error(request, client_address)
    srv = QuietServer(('0.0.0.0', PORT), Handler)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        R.quit = True
        kill_makemkv()


if __name__ == '__main__':
    main()
