#!/usr/bin/env python3
"""When the drive can't rip a Blu-ray title directly, Rip Station copies the disc's files the ordinary way, adds
MakeMKV's disc key file (discatt.dat) and makes the title from the copy (Pokémon Black and White disc 1).
Run: python3 tests/test_rip_from_copy.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-copyrip-')
for d in ('data', 'movies', 'tv', 'home', 'disc/BDMV/PLAYLIST', 'disc/BDMV/STREAM', 'disc/BDMV/CLIPINF', 'disc/AACS'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_DRIVE=os.path.join(tmp, 'drive'), RS_FAKE_MOUNT=os.path.join(tmp, 'disc'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
rs.add_event = lambda *a, **k: None
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


disc_dir = os.path.join(tmp, 'disc')
for rel, data in (('BDMV/PLAYLIST/00000.mpls', b'MPLS0200' + b'\x00' * 40 + b'00102M2TS' + b'\x00' * 20),
                  ('BDMV/PLAYLIST/00800.mpls', b'MPLS0200' + b'\x00' * 40 + b'00101M2TS'),
                  ('BDMV/STREAM/00101.m2ts', b'a' * 5000), ('BDMV/STREAM/00102.m2ts', b'b' * 7000),
                  ('BDMV/CLIPINF/00102.clpi', b'c'), ('BDMV/index.bdmv', b'i'), ('AACS/Unit_Key_RO.inf', b'k')):
    open(os.path.join(disc_dir, rel), 'wb').write(data)

check('no certificate: unknown', rs.bus_encrypted(disc_dir), None)
open(os.path.join(disc_dir, 'AACS', 'Content000.cer'), 'wb').write(b'\x00\x80rest')
check('4K-style certificate: locked between drive and computer', rs.bus_encrypted(disc_dir), True)
open(os.path.join(disc_dir, 'AACS', 'Content000.cer'), 'wb').write(b'\x00\x00rest')
check('regular certificate: not locked', rs.bus_encrypted(disc_dir), False)
check('playlist clips', rs.playlist_clips(os.path.join(disc_dir, 'BDMV/PLAYLIST/00000.mpls')), ['00102'])
check('not a playlist', rs.playlist_clips(os.path.join(disc_dir, 'BDMV/index.bdmv')), [])

title1 = {'id': 1, 'dur': 5731, 'chapters': 20, 'segs': ['1'], 'bytes': 1000, 'streams': [], 'src': '00000.mpls'}
disc = {'name': 'POKEMON BLACK AND WHITE DISC 1', 'titles': [
    {'id': 0, 'dur': 5740, 'chapters': 20, 'segs': ['0'], 'bytes': 1000, 'streams': [], 'src': '00800.mpls'}, title1]}
seen = {}


def fake(args, on_progress=None, minlen=None):
    src = args[1]
    if args[0] == 'backup':
        seen['backup_src'] = src
        open(os.path.join(args[2], 'discatt.dat'), 'wb').write(b'key')
        return [], 1, 1
    if args[0] == 'info' and src.startswith('file:'):
        work = src[5:]
        seen['files'] = sorted(os.path.relpath(os.path.join(r, n), work) for r, _d, ns in os.walk(work) for n in ns)
        return ['TINFO:0,9,0,"1:35:31"', 'TINFO:0,16,0,"00000.mpls"', 'TINFO:1,9,0,"0:01:00"', 'TINFO:1,16,0,"00009.mpls"'], 0, 1
    if args[0] == 'info':
        return [], 0, 1
    if args[0] == 'mkv' and src.startswith('file:'):
        seen['made_from'] = (src[5:].endswith('.discfiles'), args[2])
        open(os.path.join(args[-1], 'title_t00.mkv'), 'wb').write(b'x' * 1000)
        return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
    if args[0] == 'mkv':                          # straight from the drive: title 0 works, title 1 never does
        if args[2] == '0':
            open(os.path.join(args[-1], '%s_t00.mkv' % disc['name']), 'wb').write(b'x' * 1000)
            return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
        return ['MSG:2003,0,0,"Hash check failed"'], 1, 1
    return [], 0, 1


rs.run_makemkv = fake
for n in ('set_read_speed', 'eject', 'notify', 'ensure_key', 'start_probe', 'note_long_rip', 'drive_ready', 'umount_disc', 'mark_careful'):
    setattr(rs, n, lambda *a, **k: None)
rs.CAREFUL_SPEEDS = []
rs.get_poster = lambda *a, **k: None
rs.disc_name = lambda name, vol: name
rs.parse_info = (lambda real: lambda lines: json.loads(json.dumps(disc)) if not lines or not lines[0].startswith('TINFO:0,9,0,"1:35') else real(lines))(rs.parse_info)
rs.S.update(volume=disc['name'], phase='disc')
rs.set_disc_kind(json.dumps({'kind': 'movies'}))
rs.rip_disc(disc['name'] + '|1')
d = rs.S['disc']
check('both titles ripped', [r['status'] for r in d['titles']], ['done', 'done'])
check('copied only what movie 2 needs, plus the key file', seen.get('files'),
      sorted(['AACS/Content000.cer', 'AACS/Unit_Key_RO.inf', 'BDMV/CLIPINF/00102.clpi', 'BDMV/PLAYLIST/00000.mpls', 'BDMV/PLAYLIST/00800.mpls',
              'BDMV/STREAM/00102.m2ts', 'BDMV/index.bdmv', 'discatt.dat']))
check("asked MakeMKV for the key with a disc number (it refuses 'dev:')", seen.get('backup_src', '')[:5], 'disc:')
check('made from the copy, the same playlist', seen.get('made_from'), (True, '0'))
q = []
while not rs.SORT_Q.empty():
    q.append(rs.SORT_Q.get())
st = q[-1]
check('the copy is cleaned up', sorted(x for x in os.listdir(st) if x.startswith('.')), [])
check('movie 2 filed under its usual name', [f['name'] for f in rs.read_job(st)['files']],
      ['POKEMON BLACK AND WHITE DISC 1_t00.mkv', 'POKEMON BLACK AND WHITE DISC 1_t01.mkv'])


# the drive can't read one spot even with a plain file copy (Revenge of the Sith 4K): Method 2 gives up cleanly
events = []
rs.add_event = lambda lvl, msg, *a, **k: events.append(msg)
real_open = open
def bad_open(path, mode='r', *a, **k):
    fh = real_open(path, mode, *a, **k)
    if 'b' in mode and 'r' in mode and str(path).endswith('00102.m2ts'):
        class F:
            def __enter__(s): return s
            def __exit__(s, *x): fh.close()
            def read(s, n=-1): raise OSError(5, 'Input/output error')
        return F()
    return fh
rs.open = bad_open
st2 = os.path.join(tmp, 'stage2'); os.makedirs(st2)
got = rs.rip_from_copy(dict(title1), st2, os.path.join(st2, 'x.mkv'), lambda *a, **k: None)
rs.__dict__.pop('open')
check('unreadable spot: Method 2 returns nothing', got, None)
check('unreadable spot: says where it stopped', any('couldn\'t read the disc at 0.0 of' in e for e in events), True)
check('unreadable spot: copy cleaned up', os.path.exists(os.path.join(st2, '.discfiles')), False)

print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)
