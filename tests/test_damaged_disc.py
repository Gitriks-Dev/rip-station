#!/usr/bin/env python3
"""Method 2 on damaged discs, the way disc_copy.py saved Revenge of the Sith and A New Hope (4K, Dec 2026): it
copies around the spots the drive can't read, checks every piece against the disc's checksums, gets the drive back when
it drops out, carries on from an unfinished copy, says where the gap is and asks before filing a big one.
Run: python3 tests/test_damaged_disc.py"""
import os, sys, json, random, shutil, struct, hashlib, tempfile

tmp = tempfile.mkdtemp(prefix='rs-damaged-')
for d in ('data', 'movies', 'tv', 'home', 'disc/BDMV/PLAYLIST', 'disc/BDMV/STREAM', 'disc/BDMV/CLIPINF', 'disc/AACS'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_DRIVE=os.path.join(tmp, 'drive'), RS_FAKE_MOUNT=os.path.join(tmp, 'disc'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

events, alerts, bad = [], [], 0
open(os.path.join(tmp, 'drive'), 'w').close()
rs.own_like = lambda *a, **k: None
rs.add_event = lambda lvl, msg, *a, **k: events.append(msg)
rs.notify = lambda title, text, kind='important': alerts.append(title)


def check(what, got, want=True):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


# ---- a small Blu-ray: file 00055 (3 pieces) then 00066 (40 pieces, a full picture every 5 seconds), 1 piece = 5 seconds
BLOCK, UNIT = rs.SALV_BLOCK, rs.SALV_UNIT
disc_dir = os.path.join(tmp, 'disc')
rnd = random.Random(4)
data = {'00055': rnd.randbytes(3 * BLOCK), '00066': rnd.randbytes(40 * BLOCK - 5000), '00058': b'not in the movie'}


def put(rel, b):
    with open(os.path.join(disc_dir, rel), 'wb') as f:
        f.write(b)


def mpls(items):
    body = b''.join(struct.pack('>H', 20) + c.encode() + b'M2TS' + b'\0' * 3 + struct.pack('>II', a * 45000, b * 45000) for c, a, b in items)
    return b'MPLS0300' + struct.pack('>I', 40) + b'\0' * 28 + struct.pack('>IHHH', 0, 0, len(items), 0) + body


def clpi(pieces, start):
    """A full picture at the start of each piece, 5 seconds apart."""
    coarse, fine = b'', b''
    for i in range(pieces):
        pts, spn = (start + 5 * i) * 45000, i * BLOCK // 192
        coarse += struct.pack('>II', (i << 14) | ((pts >> 18) & 0x3ffe), spn)
        fine += struct.pack('>I', (((pts & 0x7ffff) >> 8) << 17) | (spn & 0x1ffff))
    table = struct.pack('>I', 4 + len(coarse)) + coarse + fine
    bits = (1 << 34) | (pieces << 18) | pieces
    ep = b'\0\1' + struct.pack('>H', 0x1011) + bits.to_bytes(6, 'big') + struct.pack('>I', 14) + table
    return b'HDMV0300' + struct.pack('>IIII', 0, 0, 40, 0) + b'\0' * 16 + struct.pack('>IH', len(ep) + 2, 1) + ep


for c, x in data.items():
    put('BDMV/STREAM/%s.m2ts' % c, x)
put('BDMV/PLAYLIST/00800.mpls', mpls([('00055', 10, 25), ('00066', 100, 300)]))
put('BDMV/CLIPINF/00055.clpi', clpi(3, 10))
put('BDMV/CLIPINF/00066.clpi', clpi(40, 100))
put('BDMV/index.bdmv', b'index')
put('AACS/Unit_Key_RO.inf', b'keys')
sums = {c: b''.join(hashlib.sha256(x[i:i + UNIT]).digest()[-8:] for i in range(0, len(x) - UNIT + 1, UNIT)) for c, x in data.items()}
put('AACS/ContentHash000.tbl', struct.pack('>III', 0, 55, 0) + sums['00055'])
half = 100 * 8                                                    # 00066 crosses the layer break: its sums are in both tables
put('AACS/ContentHash000.tbl', struct.pack('>IIIIII', 0, 55, 0, 30, 66, 0) + sums['00055'] + sums['00066'][:half])
put('AACS/ContentHash001.tbl', struct.pack('>III', 130, 66, 100) + sums['00066'][half:])
size66 = len(data['00066'])
check('checksums across both layers', b''.join(rs.content_hashes(os.path.join(disc_dir, 'AACS'), 66, size66)) == sums['00066'])
check('no checksums for a file', rs.content_hashes(os.path.join(disc_dir, 'AACS'), 77, size66), None)

# ---- a drive that acts up
real_pread = os.pread
sim = {}


def reset_sim(**k):
    sim.clear()
    sim.update(bad=set(), drops=set(), down=False, locked=False, lock_after_drop=False, resets_help=True, reads=[], status=rs.CDS_DISC_OK,
               resets=0, infos=0, tray=0, ejects=0, tray_works=True, gone_polls=0, key=True)
    sim.update(k)
    events.clear()
    alerts.clear()
    rs.R.cancel = rs.R.switch = False


def pread(fd, n, pos):
    if sim['down']:
        raise OSError(5, 'Input/output error')
    b = pos // BLOCK
    if os.fstat(fd).st_size == size66:
        sim['reads'].append(b)
        if b in sim['drops']:
            sim['down'] = True
            raise OSError(5, 'Input/output error')
        if b in sim['bad']:
            raise OSError(5, 'Input/output error')
    x = real_pread(fd, n, pos)
    return bytes(len(x)) if sim['locked'] else x


def usb_reset(dev):
    sim['resets'] += 1
    if sim['resets_help']:
        sim['down'] = False
        sim['locked'] = sim['lock_after_drop']
    return True


def eject():
    sim['ejects'] += 1
    if sim['tray_works']:
        sim['tray'] = 3                                           # open for a few looks, then someone pushes it in


def drive_status():
    if sim['tray']:
        sim['tray'] -= 1
        if not sim['tray']:
            sim['down'] = False
        return 2
    if sim['down'] and 'Replug the disc drive' in alerts:         # it's unplugged and plugged back in
        sim['gone_polls'] += 1
        if sim['gone_polls'] > 2:
            sim['down'] = False
            sim['gone_polls'] = 0
    return -1 if sim['down'] else rs.CDS_DISC_OK


def makemkv(args, on_progress=None, minlen=None):
    if args[0] == 'backup':
        if sim['key']:
            with open(os.path.join(args[2], 'discatt.dat'), 'wb') as f:
                f.write(b'key')
        return [], 1, 1
    if args[0] == 'info' and args[1].startswith('dev:'):
        sim['infos'] += 1
        sim['locked'] = False
        return [], 0, 1
    if args[0] == 'info':
        return ['TINFO:0,9,0,"0:03:35"', 'TINFO:0,16,0,"00800.mpls"'], 0, 1
    work = args[1][5:]
    sim['files'] = sorted(os.listdir(os.path.join(work, 'BDMV', 'STREAM')))
    with open(os.path.join(work, 'BDMV', 'STREAM', '00066.m2ts'), 'rb') as f:
        sim['copy'] = f.read()
    with open(os.path.join(args[-1], 'title_t00.mkv'), 'wb') as f:
        f.write(b'x' * 1000)
    return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1


rs.disc_pread, rs.usb_reset, rs.drive_status, rs.run_makemkv, rs.eject = pread, usb_reset, drive_status, makemkv, eject
rs.drive_ready = lambda *a, **k: True
real_time = rs.time
clock = [1000.0]


class FastTime:                                                    # waiting for the drive takes no real time
    def __getattr__(self, n):
        return getattr(real_time, n)

    def time(self):
        return clock[0]

    def sleep(self, s):
        clock[0] += s


rs.time = FastTime()
rs.chapter_starts = lambda p, timeout=0: ([], 215.0)


def title():
    return {'id': 0, 'dur': 215, 'bytes': 1000, 'segs': ['55', '66'], 'src': '00800.mpls', 'streams': [], 'chapters': 1}


def run(name, show=lambda *a, **k: None, **k):
    reset_sim(**k)
    st = os.path.join(tmp, name)
    os.makedirs(st, exist_ok=True)
    t = title()
    return rs.rip_from_copy(t, st, os.path.join(st, 'out.mkv'), show), t, st


def missing():
    """The pieces of 00066 that aren't in the copy."""
    x, y = sim['copy'], data['00066']
    return [b for b in range(40) if x[b * BLOCK:(b + 1) * BLOCK] != y[b * BLOCK:(b + 1) * BLOCK]]


f, t, st = run('good')
check('a good disc: made, nothing missing', (bool(f), missing(), t.get('gap')), (True, [], None))
check('only the files of this movie', sim['files'], ['00055.m2ts', '00066.m2ts'])
check('the copy is cleaned up', os.listdir(st), ['out.mkv'])

f, t, st = run('spot', bad={10})
check('one bad spot: only that piece is missing', (bool(f), missing()), (True, [10]))
check('says where in the movie', t['gap'], 'about 5 seconds are missing at 0:01:05')
check('no question for a small gap', 'Part of the movie is missing' in alerts, False)

f, t, st = run('wide', bad={10, 11, 12, 13})
check('a wider spot: worked back to from the far side', (bool(f), missing()), (True, [10, 11, 12, 13]))

f, t, st = run('drop', drops={20})
check('the drive drops out and a USB restart helps', (bool(f), missing(), sim['resets'] > 0, alerts), (True, [20], True, []))

f, t, st = run('relock', drops={20}, lock_after_drop=True)
check('the 4K lock is back after a drop: the disc is opened in MakeMKV again', (bool(f), missing(), sim['infos'] > 0), (True, [20], True))

f, t, st = run('tray', drops={20, 21}, resets_help=False)
check('the drive locks up: its tray is opened, and it carries on once that is pushed in', (bool(f), missing(), set(alerts)), (True, [20, 21], {'Push the disc tray back in'}))

f, t, st = run('replug', drops={20, 21}, resets_help=False, tray_works=False)
check('needs a replug: the tray does not open: the phone is told, then it carries on by itself', (bool(f), missing(), 'Replug the disc drive' in alerts), (True, [20, 21], True))

# Blade Runner, Dec 29, 2026: a locked-up drive says the disc is ready, but nothing opens. No USB restart then, just the tray
real_reopen = rs.reopen_disc
rs.reopen_disc = lambda work, tick: real_reopen(work, tick) if sim['ejects'] and not sim['tray'] else None
reset_sim()
check('locked up but "ready": straight to the tray', (rs.recover_drive(os.path.join(tmp, 'nothing'), lambda *a: None), sim['resets'], alerts),
      (disc_dir, 0, ['Push the disc tray back in']))
rs.reopen_disc = real_reopen

# the replugged drive said the disc was ready, but MakeMKV couldn't open it yet because it
# was still spinning up. It was tried once and then another replug was asked for, over and over.
real_reopen = rs.reopen_disc


def spinning_up(fails):
    left = [fails]
    def reopen(work, tick):
        if 'Replug the disc drive' in alerts and left[0] > 0:
            left[0] -= 1
            return None
        return real_reopen(work, tick) if 'Replug the disc drive' in alerts else None
    return reopen


rs.reopen_disc = spinning_up(5)
f, t, st = run('spinup', drops={20}, resets_help=False, tray_works=False)
check('a replugged drive that takes a while to read the disc: asked once, then carries on', (bool(f), missing(), alerts.count('Replug the disc drive')), (True, [20], 1))

# the drive never looks unplugged (the replug went unseen, or it recovered by itself): it's tried anyway
rs.reopen_disc = spinning_up(2)
rs.drive_status, status_was = (lambda: rs.CDS_DISC_OK), rs.drive_status
reset_sim(tray_works=False)
t0 = clock[0]
check('works again without a replug being seen: carries on by itself', rs.recover_drive(os.path.join(tmp, 'nothing'), lambda *a: None), disc_dir)
check('and within minutes', clock[0] - t0 < 1200)
rs.drive_status, rs.reopen_disc = status_was, real_reopen

f, t, st = run('nokey', key=False)
check("no key file though the disc opens: gives up and says why, no replug asked", (f, alerts, any('key file' in e for e in events)), (None, [], True))

real_small = rs.copy_small_files
def full(*a):
    raise OSError(28, 'No space left on device')
rs.copy_small_files = full
f, t, st = run('full')
check('the NAS is full: says so, no replug asked', (f, alerts, any("can't be saved on the NAS" in e for e in events)), (None, [], True))
rs.copy_small_files = real_small

f, t, st = run('lastdrop', drops={35}, resets_help=False)
check('it drops on the very last piece: no replug needed, the copy is done', (bool(f), missing(), sim['resets'], alerts), (True, [35], 0, []))

reset_sim(locked=True)
real_mk = rs.run_makemkv
rs.run_makemkv = lambda a, *b, **k: ([], 0, 1) if a[0] == 'info' and a[1].startswith('dev:') else real_mk(a, *b, **k)
st = os.path.join(tmp, 'stays-locked')
os.makedirs(st)
check('a lock that stays on: gives up and says why', (rs.rip_from_copy(title(), st, os.path.join(st, 'out.mkv'), lambda *a, **k: None),
                                                      any('4K lock stays on' in e for e in events)), (None, True))
rs.run_makemkv = real_mk

# never comes back: gives up after the wait, keeps the copy; the next try carries on and the bad spot gets another chance
reset_sim(drops={20}, resets_help=False, tray_works=False)
rs.drive_status = lambda: -1 if sim['down'] else rs.CDS_DISC_OK
st = os.path.join(tmp, 'later')
os.makedirs(st)
check('no replug: gives up after the wait', rs.rip_from_copy(title(), st, os.path.join(st, 'out.mkv'), lambda *a, **k: None), None)
rs.drive_status = drive_status
check('the unfinished copy is kept', os.path.isdir(os.path.join(st, '.discfiles')))
f, t, _ = run('later')
check('the disc again, cleaned: nothing is missing', (bool(f), missing(), t.get('gap')), (True, [], None))
check('only what was missing is read', set(sim['reads']) & {36, 37, 38, 39, 0, 5}, set())


# Stop and Method 1 on the page work in the middle of the copy, and keep what's copied
def stopper(step, frac=None, mbps=0, eta=-1):
    if frac and frac > 0.3:
        raise rs.SwitchMethod()


try:
    run('stop', stopper)
    check('a switch stops the copy', False)
except rs.SwitchMethod:
    check('a switch stops the copy and keeps it', os.path.isdir(os.path.join(tmp, 'stop', '.discfiles')))

# a different disc with the same name doesn't mix with a kept copy
with open(os.path.join(tmp, 'stop', '.discfiles', 'AACS', 'Unit_Key_RO.inf'), 'wb') as fh:
    fh.write(b'other')
f, t, _ = run('stop')
check('a kept copy of another disc is thrown away', (bool(f), missing(), len(set(sim['reads']))), (True, [], 40))

# a drive that hangs in the middle of a read
reset_sim()
hang = {'n': 0}


def hanging(fd, n, pos):
    if os.fstat(fd).st_size == size66 and pos // BLOCK == 7 and not hang['n']:
        hang['n'] = 1
        real_time.sleep(4)
    return pread(fd, n, pos)


rs.disc_pread, rs.SALV_READ_SECS = hanging, 1
rs.time = real_time
rd = rs.SpotReader(os.path.join(disc_dir, 'BDMV', 'STREAM', '00066.m2ts'))
try:
    rd.read(7 * BLOCK, BLOCK, lambda: None)
    check('a hanging read is given up on', False)
except OSError:
    check('a hanging read is given up on', rd.dead)
rs.disc_pread, rs.SALV_READ_SECS = pread, 240
rs.time = FastTime()

# big gaps: asked first
for answer, want in (('yes', True), ('no', False)):
    reset_sim(bad=set(range(10, 20)))
    rs.poll_cmds_during_rip = lambda a=answer: setattr(rs.R, 'decision', a if rs.S.get('decision') else None)
    st = os.path.join(tmp, 'big-' + answer)
    os.makedirs(st)
    try:
        got = bool(rs.rip_from_copy(title(), st, os.path.join(st, 'out.mkv'), lambda *a, **k: None))
    except rs.GapRefused:
        got = False
    check('50 seconds missing, answered %s' % answer, (got, os.path.exists(os.path.join(st, 'out.mkv')), 'Part of the movie is missing' in alerts), (want, want, True))
rs.poll_cmds_during_rip = lambda: None

# old unfinished copies are cleaned up, recent ones stay
for name, days in (('old', 20), ('new', 2)):
    d = os.path.join(tmp, 'movies', rs.STAGE_DIR, name, '.discfiles')
    os.makedirs(d)
    os.utime(d, (clock[0] - days * 86400,) * 2)
rs.clear_old_copies()
check('old copies cleaned up', [os.path.isdir(os.path.join(tmp, 'movies', rs.STAGE_DIR, n, '.discfiles')) for n in ('old', 'new')], [False, True])

# the whole way: Method 1 fails, Method 2 fills in, the gap is on the row and in the history
rs.S.update(volume='MOVIE', phase='disc')
disc = {'name': 'DAMAGED MOVIE', 'titles': [dict(title(), dur=5731)]}
rs.chapter_starts = lambda p, timeout=0: ([], 5731.0)
reset_sim(bad={10})
rs.parse_info = (lambda real: lambda lines: json.loads(json.dumps(disc)) if not lines or not lines[0].startswith('TINFO') else real(lines))(rs.parse_info)
rs.run_makemkv = lambda a, *b, **k: (['MSG:2003,0,0,"Read error"'], 1, 1) if a[0] == 'mkv' and a[1].startswith('dev:') else real_mk(a, *b, **k)
for n in ('set_read_speed', 'eject', 'ensure_key', 'start_probe', 'note_long_rip', 'mark_careful'):
    setattr(rs, n, lambda *a, **k: None)
rs.CAREFUL_SPEEDS = []
rs.get_poster = lambda *a, **k: None
rs.movie_year = lambda *a, **k: None
hist = []
rs.add_history = lambda kind, label, text, *a, **k: hist.append(text)
rs.set_disc_kind(json.dumps({'kind': 'movies'}))
rs.rip_disc('DAMAGED MOVIE|1')
row = rs.S['disc']['titles'][0]
check('the page says what is missing', (row['status'], row['note']), ('done', 'about 5 seconds are missing at 0:01:05'))
check('so does the history', 'damaged disc: about 5 seconds are missing at 0:01:05' in hist[-1])


# the disc again after a restart in the middle of the copy: Method 2 carries on, without Method 1 locking up the drive first
disc['name'] = 'CUT SHORT'
stage = os.path.join(tmp, 'movies', rs.STAGE_DIR, 'CUT SHORT')
os.makedirs(os.path.join(stage, '.discfiles-map'), exist_ok=True)
with open(os.path.join(stage, '.discfiles-map', '00055'), 'wb') as fh:
    fh.write(bytes([rs.S_TODO]) * 3)
reset_sim()
direct = []
mk_was = rs.run_makemkv
rs.run_makemkv = lambda a, *b, **k: (direct.append(a) if a[0] == 'mkv' and a[1].startswith('dev:') else None, mk_was(a, *b, **k))[1]
rs.rip_disc('CUT SHORT|1')
check('an unfinished copy: straight to Method 2', (direct, rs.S['disc']['titles'][0]['status'], any('unfinished Method 2 copy' in e for e in events)), ([], 'done', True))

shutil.rmtree(tmp, ignore_errors=True)
print('\nall passed' if not bad else '\n%d failed' % bad)
sys.stdout.flush()
os._exit(1 if bad else 0)
