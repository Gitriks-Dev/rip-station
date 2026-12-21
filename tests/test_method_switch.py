#!/usr/bin/env python3
"""The Method 1 / Method 2 switch on the page (Revenge of the Sith 4K, Dec 2026): switching while Method 1 rips stops
MakeMKV and goes straight to Method 2; the pick holds for the rest of the disc; switching back during Method 2 runs
Method 1 again. Run: python3 tests/test_method_switch.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-method-')
for d in ('data', 'movies', 'tv', 'home', 'disc/BDMV/PLAYLIST', 'disc/BDMV/STREAM', 'disc/AACS'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_DRIVE=os.path.join(tmp, 'drive'), RS_FAKE_MOUNT=os.path.join(tmp, 'disc'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
events = []
rs.add_event = lambda lvl, msg, *a, **k: events.append(msg)
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


disc_dir = os.path.join(tmp, 'disc')
for rel, data in (('BDMV/PLAYLIST/00800.mpls', b'MPLS0200' + b'\x00' * 40 + b'00101M2TS'),
                  ('BDMV/PLAYLIST/00801.mpls', b'MPLS0200' + b'\x00' * 40 + b'00102M2TS'),
                  ('BDMV/STREAM/00101.m2ts', b'a' * 5000), ('BDMV/STREAM/00102.m2ts', b'b' * 5000),
                  ('BDMV/index.bdmv', b'i'), ('AACS/Content000.cer', b'\x00\x80rest')):    # 4K-style: locked, tried anyway
    open(os.path.join(disc_dir, rel), 'wb').write(data)

disc = {'name': 'TWO TITLES', 'titles': [
    {'id': 0, 'dur': 5740, 'chapters': 20, 'segs': ['0'], 'bytes': 1000, 'streams': [], 'src': '00800.mpls'},
    {'id': 1, 'dur': 5800, 'chapters': 20, 'segs': ['1'], 'bytes': 1000, 'streams': [], 'src': '00801.mpls'}]}
log = []
plan = {'switch_in_m1': '2', 'switch_in_m2': None}


def fake(args, on_progress=None, minlen=None):
    src = args[1]
    if args[0] == 'backup':
        open(os.path.join(args[2], 'discatt.dat'), 'wb').write(b'key')
        return [], 1, 1
    if args[0] == 'info' and src.startswith('file:'):
        return ['TINFO:0,9,0,"1:35:40"', 'TINFO:0,16,0,"00800.mpls"', 'TINFO:1,9,0,"1:36:40"', 'TINFO:1,16,0,"00801.mpls"'], 0, 1
    if args[0] == 'info':
        return [], 0, 1
    if args[0] == 'mkv' and src.startswith('file:'):
        log.append('m2 #' + args[2])
        open(os.path.join(args[-1], 'title_t0%s.mkv' % args[2]), 'wb').write(b'x' * 1000)
        return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
    if args[0] == 'mkv':                          # straight from the drive: switched to Method 2 on the page mid-rip
        log.append('m1 #' + args[2])
        open(os.path.join(args[-1], '%s_t0%s.mkv' % (disc['name'], args[2])), 'wb').write(b'x' * 10)
        if plan['switch_in_m1']:
            rs.S['phase'] = 'ripping'
            check('the switch answers', rs.handle_cmd('method', plan['switch_in_m1']), None)
            plan['switch_in_m1'] = None
            return ['MSG:2003,0,0,"killed"'], -9, 1
        open(os.path.join(args[-1], '%s_t0%s.mkv' % (disc['name'], args[2])), 'wb').write(b'x' * 1000)
        return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
    return [], 0, 1


rs.run_makemkv = fake
killed = []
rs.kill_makemkv = lambda: killed.append(1)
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
check('Method 1 stopped on the switch, then Method 2 for the rest of the disc', log, ['m1 #0', 'm2 #0', 'm2 #1'])
check('MakeMKV was stopped', len(killed), 1)
check('both titles made', [r['status'] for r in d['titles']], ['done', 'done'])
check('no "did not finish cleanly" warning for a switch', [e for e in events if 'did not finish cleanly' in e or 'try 1 failed' in e], [])
check('a locked (4K) disc is still tried with Method 2', any('trying anyway' in e for e in events), True)
check('the page knows the pick', d.get('want'), 2)

check('nothing ripping: the switch says so', (rs.S.update(phase='waiting'), rs.handle_cmd('method', '2'))[1], 'nothing is ripping')
print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)
