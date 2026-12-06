#!/usr/bin/env python3
"""Smoke test: start Rip Station with no drive and no MakeMKV, check the page,
the state API, the PIN check and one settings command. Run: python3 tests/smoke_test.py"""
import json, os, re, socket, subprocess, sys, tempfile, time, urllib.parse, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


def call(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main():
    tmp = tempfile.mkdtemp(prefix='rs-smoke-')
    for d in ('data', 'movies', 'tv', 'home'):
        os.makedirs(os.path.join(tmp, d))
    port = free_port()
    env = dict(os.environ, RS_DATA=f'{tmp}/data', RS_MOVIES=f'{tmp}/movies', RS_TV=f'{tmp}/tv',
               RS_HOME=f'{tmp}/home', RS_PORT=str(port), RS_DRIVE=f'{tmp}/no-drive', RS_PIN='0000', RS_NTFY='')
    log = open(os.path.join(tmp, 'app.log'), 'w')
    p = subprocess.Popen([sys.executable, '-u', os.path.join(ROOT, 'ripstation.py')], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(50):
            try:
                call(base + '/api/state'); break
            except Exception:
                time.sleep(0.2)
        code, page = call(base + '/')
        assert code == 200 and b'Rip Station' in page, f'page: {code}'
        code, body = call(base + '/api/state')
        st = json.loads(body)
        assert code == 200 and re.fullmatch(r'\d+\.\d+\.\d+', str(st.get('version'))), f'state: {code} {body[:200]}'
        # per-disc logs: the list page works, a real log opens, a bad id doesn't
        os.makedirs(f'{tmp}/data/logs/discs', exist_ok=True)
        with open(f'{tmp}/data/logs/discs/2026-01-02 03.04.05 Test Movie (2020).log', 'w') as f:
            f.write('hello from the disc log\n')
        page = urllib.request.urlopen(base + '/disclogs', timeout=5).read().decode()
        assert 'Test Movie (2020)' in page, 'disc log list is missing the log'
        got = urllib.request.urlopen(base + '/log/' + urllib.parse.quote('2026-01-02 03.04.05'), timeout=5).read().decode()
        assert 'hello from the disc log' in got, 'disc log did not open'
        try:
            urllib.request.urlopen(base + '/log/..%2F..%2Fsettings', timeout=5)
            raise AssertionError('a bad log id was served')
        except urllib.error.HTTPError as e:
            assert e.code == 404, 'bad log id gave %s' % e.code
        cmd = json.dumps({'name': 'notify', 'arg': 'important'}).encode()
        code, _ = call(base + '/api/cmd', cmd, {'Content-Type': 'application/json'})
        assert code == 403, f'command without PIN should be refused, got {code}'
        code, _ = call(base + '/api/cmd', cmd, {'Content-Type': 'application/json', 'X-RS-Pin': '0000'})
        assert code == 200, f'command with PIN: {code}'
        time.sleep(0.5)
        _, body = call(base + '/api/state')
        assert json.loads(body)['settings'].get('notify') == 'important', 'setting did not stick'
        assert p.poll() is None, 'app exited'
        print(f"ok - Rip Station v{st['version']} starts, serves the page and the API, PIN check works")
    finally:
        p.terminate()
        try: p.wait(5)
        except Exception: p.kill()
        log.close()
        if os.environ.get('RS_SMOKE_SHOW_LOG'):
            print(open(os.path.join(tmp, 'app.log')).read())


if __name__ == '__main__':
    main()
