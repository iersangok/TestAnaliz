# -*- coding: utf-8 -*-
"""Canli olaylar, akisli cevap, zaman asimi ve yerel arayuz sunucusu."""
import json
import os
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

import agent_decide
import live

sys.path.insert(0, os.path.join(agent_decide.PROJECT_ROOT, 'app'))
import keystore  # noqa: E402
import server  # noqa: E402

KEY = 'sk-cok-gizli'


@pytest.fixture
def api():
    """Senaryolu OpenAI uyumlu sunucu: replies listesindeki her oge bir istege cevaptir."""
    state = {'replies': [], 'seen': []}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['seen'].append(dict(body, auth=self.headers['Authorization']))
            r = state['replies'].pop(0)
            if isinstance(r, list):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                for part in r:
                    if isinstance(part, (int, float)):
                        time.sleep(part)
                        continue
                    text = part if isinstance(part, str) else 'data: ' + json.dumps(part)
                    self.wfile.write((text + '\n\n').encode())
                    self.wfile.flush()
                return
            code, obj = r
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state['cfg'] = {'base_url': 'http://127.0.0.1:%d/v1' % srv.server_address[1], 'api_key': KEY,
                    'model': 'm', 'max_tokens': 9, 'timeout': 5, 'max_retries': 3, 'stream': True}
    agent_decide._NO_STREAM.clear()
    yield state
    srv.shutdown()


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    real = time.sleep
    monkeypatch.setattr(agent_decide.time, 'sleep', lambda s: real(0) if s >= 2 else real(s))


def delta(**d):
    return {'choices': [{'delta': d}]}


def end(reason='stop'):
    return {'choices': [{'delta': {}, 'finish_reason': reason}]}


def call(args, **fn):
    return delta(tool_calls=[dict({'index': 0, 'function': dict(fn, arguments=args)},
                                  **({'id': 'c1'} if fn else {}))])


PLAIN = (200, {'choices': [{'message': {'content': 'tam'}, 'finish_reason': 'stop'}]})


def test_stream_is_joined_into_one_answer(api):
    api['replies'] = [[delta(reasoning_content='düş'), delta(reasoning_content='ün'),
                       call('{"net": ', name='get_net'), call('"/VIN"}'), end('tool_calls'),
                       {'choices': [], 'usage': {'prompt_tokens': 7}}, 'data: [DONE]']]
    d = agent_decide.chat(api['cfg'], [])
    m = d['choices'][0]['message']
    assert m['reasoning_content'] == 'düşün' and d['usage']['prompt_tokens'] == 7
    assert m['tool_calls'][0]['function'] == {'name': 'get_net', 'arguments': '{"net": "/VIN"}'}


@pytest.mark.parametrize('first', [
    (400, {'error': 'stream desteklenmiyor'}),
    [call('{"net": ', name='get_net'), end('tool_calls'), 'data: [DONE]'],
    [end('tool_calls'), 'data: [DONE]']])
def test_unusable_stream_is_repeated_without_streaming(api, first):
    api['replies'] = [first, PLAIN]
    assert agent_decide.chat(api['cfg'], [])['choices'][0]['message']['content'] == 'tam'
    assert [bool(s.get('stream')) for s in api['seen']] == [True, False]


def test_cut_stream_is_retried(api):
    api['replies'] = [[delta(content='yar')], [delta(content='tam'), end(), 'data: [DONE]']]
    assert agent_decide.chat(api['cfg'], [])['choices'][0]['message']['content'] == 'tam'


def test_limit_is_silence_not_total_time(api):
    api['replies'] = [[x for _ in range(6) for x in (delta(content='a'), .1)] + [end()]]
    cfg = dict(api['cfg'], timeout=.4)
    assert agent_decide.chat(cfg, [])['choices'][0]['message']['content'] == 'aaaaaa'
    assert len(api['seen']) == 1


@pytest.mark.parametrize('growth,limits', [(2, [900, 1800, 3600, 7200]), (1, [14400, 14400])])
def test_timeout_grows_only_for_timeouts(monkeypatch, growth, limits):
    seen = []

    def post(*a, timeout=None, **k):
        seen.append(timeout)
        raise requests.ReadTimeout('timed out')
    monkeypatch.setattr(agent_decide.requests, 'post', post)
    cfg = {'base_url': 'http://x', 'api_key': KEY, 'model': 'm', 'max_tokens': 1, 'max_retries': 3,
           'timeout': limits[0], 'timeout_growth': growth}
    with pytest.raises(RuntimeError):
        agent_decide.chat(cfg, [])
    assert seen == limits


def test_other_errors_keep_the_limit_and_hide_the_key(api, monkeypatch):
    limits, real = [], requests.post
    monkeypatch.setattr(agent_decide.requests, 'post',
                        lambda *a, **k: limits.append(k['timeout']) or real(*a, **k))
    api['replies'] = [(503, {'error': 'anahtar ' + KEY})] * 4
    with pytest.raises(RuntimeError) as e:
        agent_decide.chat(dict(api['cfg'], timeout_growth=2), [])
    assert limits == [5] * 4 and KEY not in str(e.value) and '***' in str(e.value)


def test_call_times_are_recorded_without_content(api, tmp_path, monkeypatch):
    monkeypatch.setenv('TESTANALIZ_OUTPUT', str(tmp_path))
    monkeypatch.setattr(live, '_calls', [])
    api['replies'] = [PLAIN]
    with live.context(key='2003', round=1), live.task('analist'):
        agent_decide.chat(dict(api['cfg'], stream=False), [{'role': 'user', 'content': 'kart bilgisi'}])
    text = (tmp_path / 'call_times.jsonl').read_text(encoding='utf-8')
    row = json.loads(text)
    assert (row['kind'], row['key'], row['status']) == ('analist', '2003', 'tamam')
    assert 'kart bilgisi' not in text and KEY not in text
    assert live.call_times()['analist']['calls'] == 1


def test_block_controller_model_and_timeout(tmp_path):
    env = tmp_path / '.env'
    base = 'WORKER_BASE_URL=http://a/v1\nWORKER_API_KEY=%s\nWORKER_MODEL=ana\n' % KEY
    env.write_text(base, encoding='utf-8')
    b = agent_decide.role_cfg(agent_decide.load_env(str(env)), 'block')
    assert (b['model'], b['timeout'], b['timeout_growth'], b['api_key']) == ('ana', 14400, 1, KEY)
    env.write_text(base + 'BLOCK_BASE_URL=http://b/v1\nBLOCK_MODEL=guclu\n', encoding='utf-8')
    cfg = agent_decide.load_env(str(env))
    b = agent_decide.role_cfg(cfg, 'block')
    assert b['model'] == 'guclu' and b['api_key'] == ''      # ana anahtar baska sunucuya gitmez
    assert agent_decide.role_cfg(cfg, 'final')['timeout'] == cfg['timeout'] == 900


# ---- arayuz sunucusu -----------------------------------------------------------------------

@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setenv('TESTANALIZ_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('TESTANALIZ_DEMO_SPEED', '400')
    monkeypatch.setattr(server.demo_model, 'SPEED', 400)
    monkeypatch.setattr(server, 'OUTPUT', str(tmp_path / 'out'))
    monkeypatch.setattr(server, 'DEMO_OUTPUT', str(tmp_path / 'out' / 'demo'))
    monkeypatch.setattr(server, '_dotenv', lambda: None)
    monkeypatch.setattr(keystore, '_session', {})
    srv = server.serve(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%d' % srv.server_address[1]

    def req(path, body=None, **headers):
        r = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(),
                                   dict({'X-TestAnaliz': '1'}, **headers))
        try:
            with urllib.request.urlopen(r, timeout=30) as f:
                return f.status, json.load(f)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    yield req
    srv.shutdown()


def test_other_sites_cannot_use_the_server(ui):
    assert ui('/api/state', Host='kotu.example')[0] == 403
    assert ui('/api/stop', {}, **{'X-TestAnaliz': ''})[0] == 403
    assert ui('/../server.py')[0] == 404
    assert ui('/api/test?card=..&key=x')[0] == 400


def test_key_never_returns_to_the_browser_or_settings_file(ui, tmp_path):
    code, r = ui('/api/connection', {'url': 'http://a/v1', 'key': KEY})
    assert code == 200
    _c, state = ui('/api/state')
    assert KEY not in json.dumps(state)
    assert state['settings']['connections'][0]['key_source'] in ('session', 'file')
    assert all(KEY not in p.read_text(encoding='utf-8') for p in (tmp_path / 'cfg').iterdir())
    # adres degisince eski anahtar yeni sunucuya gonderilmez
    c = {'id': r['id'], 'url': 'http://b/v1'}
    assert server._conn_cfg(c)[1]['api_key'] == '' and ui('/api/connection', c)[0] == 400


def test_start_needs_a_model(ui):
    code, r = ui('/api/start', {'card': '90000001'})
    assert code == 400 and r['need'] == 'models'


def test_demo_run_reports_every_stage_and_test(ui, tmp_path):
    code, r = ui('/api/start', {'demo': True})
    assert code == 200, r
    assert ui('/api/start', {'demo': True})[0] == 409
    rows, since, t0 = [], 0, time.time()
    while time.time() - t0 < 60:
        _c, d = ui('/api/events?run=%s&since=%d' % (r['id'], since))
        rows, since = rows + d['events'], d['next']
        if not d['alive'] and not d['events']:
            break
        time.sleep(.2)
    kinds = {e['type'] for e in rows}
    assert rows[-1]['type'] == 'run_end' and rows[-1]['code'] == 0, d.get('console')
    assert {'run', 'task', 'task_end', 'test', 'block', 'report', 'timing', 'sent_back'} <= kinds
    assert [e['name'] for e in rows if e['type'] == 'stage'] == ['hazirlik', 'on_analiz', 'test',
                                                                 'blok', 'son', 'blok', 'son']
    # son kontrolun iki bulgusu once bloga gider: biri onaylanip analiste doner, oburunden vazgecilir
    assert {e['key']: e['verdict'] for e in rows if e['type'] == 'final_verdict'} == {'2001': 'yanlis', '3001': 'dogru'}
    assert [e['key'] for e in rows if e['type'] == 'sent_back' and e['source'] == 'final_control'] == ['2001']
    done = {e['key'] for e in rows if e['type'] == 'test' and not e['incomplete']}
    assert done == {t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']}
    tasks = [e for e in rows if e['type'] == 'task']
    assert {e['id'] for e in tasks} == {e['id'] for e in rows if e['type'] == 'task_end'}
    assert len({e['lane'] for e in tasks if e['kind'] == 'analist'}) > 1      # paralel kanallar
    assert ui('/api/test?card=90000001&key=2003&demo=1')[1]['rounds'] == 2
    # geri gonderilen testin nedeni ve istenen duzeltme once olaylarda, sonra sonucta durur
    f = next(e for e in rows if e['type'] == 'block' and e['findings'])['findings'][0]
    sent = next(e for e in rows if e['type'] == 'sent_back')
    assert f['correction'] and f['issue'] in sent['feedback'] and f['correction'] in sent['feedback']
    t = ui('/api/test?card=90000001&key=2002&demo=1')[1]['triggers'][0]
    assert t['feedback'] == sent['feedback'] and t['at'] and t['source'] == 'block_controller'
    assert ui('/api/report?card=90000001&demo=1')[1]['counts']['missing'] == 0
    assert ui('/api/report?card=90000001&demo=1')[1]['handoff'] == {'ready': True, 'reasons': []}
    # demo gercek sonuclara karismaz
    assert ui('/api/tests?card=90000001')[1]['tests'][0]['done'] is False


def test_stop_ends_the_run(ui, monkeypatch):
    monkeypatch.setattr(server.demo_model, 'SPEED', .2)
    rid = ui('/api/start', {'demo': True})[1]['id']
    t0 = time.time()
    while not ui('/api/events?run=%s&since=0' % rid)[1]['events'] and time.time() - t0 < 20:
        time.sleep(.2)
    ui('/api/stop', {'id': rid})
    while ui('/api/events?run=%s&since=0' % rid)[1]['alive'] and time.time() - t0 < 30:
        time.sleep(.2)
    d = ui('/api/events?run=%s&since=0' % rid)[1]
    assert not d['alive'] and d['events'][-1]['type'] == 'stopped'


def test_stop_works_while_event_writing_is_stuck(tmp_path):
    code = ('import sys, time; sys.path.insert(0, %r); import live; live.start(%r); live._lock.acquire(); '
            'print("hazir", flush=True); time.sleep(20)' % (
                os.path.join(agent_decide.PROJECT_ROOT, 'agent'), str(tmp_path / 'events.jsonl')))
    p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline().strip() == b'hazir'
        (tmp_path / 'stop').touch()
        assert p.wait(8) == 3
    finally:
        p.kill()


def test_run_can_be_stopped_after_the_server_restarts(ui, monkeypatch):
    """Sunucu kapanip acilinca analizi o baslatmis olmaz; ekran surdurebilmeli ve durdurabilmeli."""
    monkeypatch.setenv('TESTANALIZ_DEMO_SPEED', '1')
    monkeypatch.setattr(server.demo_model, 'SPEED', 1)
    rid = ui('/api/start', {'demo': True})[1]['id']
    p = server._proc.pop(rid)
    try:
        t0 = time.time()
        while not ui('/api/events?run=%s&since=0' % rid)[1]['events'] and time.time() - t0 < 10:
            time.sleep(.1)
        assert ui('/api/state')[1]['run']['alive']
        assert ui('/api/stop', {'id': rid})[0] == 200 and p.wait(8) == 3
        assert not ui('/api/state')[1]['run']['alive']
    finally:
        p.kill()


def test_card_info_is_saved_per_card_and_names_are_recognised(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(server.card_info, '_path', lambda card: str(tmp_path / 'info' / (card + '.json')))
    assert ui('/api/card_info?card=90000001')[1]['text'] == ''
    code, r = ui('/api/card_info', {'card': '90000001', 'text': 'U1 dizilmiyor, yerine U99 var.\n'})
    assert code == 200 and [f['ref'] for f in r['found']] == ['U1'] and r['unknown'] == ['U99']
    assert ui('/api/card_info?card=90000001')[1]['text'] == 'U1 dizilmiyor, yerine U99 var.'
    assert ui('/api/card_info', {'card': 'yok', 'text': 'x'})[0] == 404
    assert ui('/api/card_info', {'card': '90000001', 'text': 'x' * 8001})[0] == 400


def _demo_files(card='90000001'):
    out = []
    for folder, suffix in server.CARD_FILES.values():
        with open(os.path.join(server.ROOT, 'data', folder, card + suffix), encoding='utf-8') as f:
            out.append(json.load(f))
    return out


def test_new_card_is_checked_and_stored_under_the_standard_name(ui, tmp_path, monkeypatch):
    sch, seq = _demo_files()
    monkeypatch.setattr(server, 'DATA', str(tmp_path / 'data'))
    assert ui('/api/card', {'card': '../x', 'schematic': sch, 'testseq': seq})[0] == 400
    assert ui('/api/card', {'card': '7', 'schematic': seq, 'testseq': sch})[0] == 400     # dosyalar ters
    assert not (tmp_path / 'data').exists()
    assert ui('/api/card', {'card': '7', 'schematic': sch, 'testseq': seq})[0] == 200
    saved = tmp_path / 'data' / 'testseqs' / '7_full.json'
    assert json.loads(saved.read_text(encoding='utf-8')) == seq
    new = dict(seq, aciklama='yeni')
    code, r = ui('/api/card', {'card': '7', 'testseq': new})
    assert code == 409 and r['exists'] and json.loads(saved.read_text(encoding='utf-8')) == seq
    assert ui('/api/card', {'card': '7', 'testseq': new, 'overwrite': True})[0] == 200
    assert json.loads(saved.read_text(encoding='utf-8')) == new


def test_card_number_and_errors_come_from_the_content(ui):
    def check(**files):
        code, r = ui('/api/card_check', files)
        assert code == 200
        return r
    sch, seq = _demo_files()
    r = check(schematic=sch, testseq=seq)
    assert r['card'] == '90000001' and r['same'] and not r['warnings']
    assert r['files']['testseq'] == {'error': '', 'info': '7 test, 12 adım'}
    sch2, seq2 = _demo_files('90000002')                # sematikte yalniz ad var, numara test akisinda
    r = check(schematic=sch2, testseq=seq2)
    assert r['card'] == '90000002' and not r['same'] and not r['warnings']
    r = check(schematic=sch, testseq=seq2)              # iki ayri kart
    assert 'farklı' in r['warnings'][0]
    named = dict(sch, meta={'board_name': '8001-1234'})
    assert check(schematic=named, testseq=dict(seq, source_file='C:\\test\\8001_1234_20261201.seq'))['card'] == '8001-1234'
    assert 'geçmiyor' in check(schematic={'components': [{'refdes': 'X77', 'pins': [{'pin': 1, 'net': '/BASKA'}]}]},
                               testseq=seq)['warnings'][0]
    assert 'tamamlanmamış' in check(schematic=dict(sch, meta=dict(sch['meta'], complete=False)))['warnings'][0]
    assert 'eksik olabilir' in check(testseq=dict(seq, step_count=40))['warnings'][0]
    for bad in ({}, [], {'components': []}, {'components': ['x']}, {'components': [{'type': 'IC'}]}, seq,
                {'components': [{'refdes': 'U1', 'pins': []}]}, dict(sch, verified_rails=[{'type': 'x'}])):
        assert check(schematic=bad)['files']['schematic']['error'], bad
    for bad in ({'steps': [{'order': 0}]}, {'steps': [1]}, sch):
        assert check(testseq=bad)['files']['testseq']['error'], bad


def test_card_names_come_from_the_schematic(ui):
    code, r = ui('/api/names?card=90000001')
    assert code == 200 and {'FB1', 'D1'} <= set(r['refs']) and {'/VIN', '/VIN_FILT'} <= set(r['nets'])
    assert ui('/api/names?card=yok')[0] == 400


def test_test_note_is_saved_next_to_card_info(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(server.card_info, '_path', lambda card: str(tmp_path / 'info' / (card + '.json')))
    ui('/api/card_info', {'card': '90000001', 'text': 'kart metni'})
    code, r = ui('/api/card_info', {'card': '90000001', 'test': '2003', 'text': 'U1 dizilmiyor'})
    assert code == 200 and r['text'] == 'U1 dizilmiyor' and [f['ref'] for f in r['found']] == ['U1']
    r = ui('/api/card_info?card=90000001')[1]
    assert r['text'] == 'kart metni' and r['tests'] == {'2003': 'U1 dizilmiyor'}
    assert ui('/api/card_info', {'card': '90000001', 'test': 'yok', 'text': 'x'})[0] == 404
    assert ui('/api/card_info', {'card': '90000001', 'test': '2003', 'text': ''})[1]['tests'] == {}


def test_certificate_default_is_off_and_saved_choice_stays(ui, tmp_path):
    env = tmp_path / '.env'
    env.write_text('WORKER_BASE_URL=https://x/v1\nWORKER_API_KEY=k\nWORKER_MODEL=m\n', encoding='utf-8')
    assert agent_decide.ssl_verify(agent_decide.load_env(str(env))) is False
    env.write_text(env.read_text() + 'WORKER_SSL_VERIFY=1\n', encoding='utf-8')
    assert agent_decide.ssl_verify(agent_decide.load_env(str(env))) is True
    ui('/api/connection', {'url': 'https://yeni/v1'})
    ui('/api/connection', {'url': 'https://eski/v1', 'ssl': '1'})
    ui('/api/settings', {'workers': 3})
    saved = {c['url']: c['ssl'] for c in ui('/api/state')[1]['settings']['connections']}
    assert saved == {'https://yeni/v1': '0', 'https://eski/v1': '1'}


def test_window_opens_maximised(tmp_path, monkeypatch):
    exe = tmp_path / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
    exe.parent.mkdir(parents=True)
    exe.write_text('')
    seen = []
    monkeypatch.setenv('ProgramFiles(x86)', str(tmp_path))
    monkeypatch.setattr(server.subprocess, 'Popen', seen.append)
    server.open_window('http://127.0.0.1:1/')
    assert seen == [[str(exe), '--app=http://127.0.0.1:1/#buyut', '--start-maximized']]


def test_six_tests_at_once_unless_saved_otherwise(ui, tmp_path, monkeypatch):
    monkeypatch.delenv('TEST_WORKERS', raising=False)
    env = tmp_path / '.env'
    env.write_text('WORKER_BASE_URL=https://x/v1\nWORKER_API_KEY=k\nWORKER_MODEL=m\n', encoding='utf-8')
    assert agent_decide.load_env(str(env))['test_workers'] == 6
    assert ui('/api/state')[1]['settings']['workers'] == 6
    ui('/api/settings', {'workers': 4})
    assert ui('/api/state')[1]['settings']['workers'] == 4


def test_at_most_ten_run_at_once(ui):
    ui('/api/settings', {'workers': 50})
    s = ui('/api/state')[1]['settings']
    assert s['workers'] == 10
    keystore.write_json('settings.json', dict(server.settings(), workers=64, block_workers=3))    # eski kayit
    env = server._run_env(server.settings(), True, 1)
    assert env['TEST_WORKERS'] == '10' and 'block_workers' not in server.settings()
    page = open(server.os.path.join(server.STATIC, 'index.html'), encoding='utf-8').read()
    assert page.count('min="1" max="%d"' % server.MAX_WORKERS) == 1


def test_latest_run_is_right_when_two_start_in_the_same_second(ui, monkeypatch):
    class Done:
        def __init__(self, *a, **k): pass
        def poll(self): return 0
    monkeypatch.setattr(server.subprocess, 'Popen', Done)
    clock = types.SimpleNamespace(localtime=lambda s=1798520000: time.localtime(s))
    clock.strftime = lambda f, t=None: time.strftime(f, t or clock.localtime())
    monkeypatch.setattr(server, 'time', clock)
    # rastgele son ek ters sirada: siralamayi yalniz baslama ani belirlemeli
    for part, tail in ((0.005, 'ffff'), (0.040, '8888'), (0.900, '0000')):
        clock.time = lambda: 1798520000 + part
        monkeypatch.setattr(server.uuid, 'uuid4', lambda: types.SimpleNamespace(hex=tail))
        rid = server.start_run({'demo': True}, 1)['id']
        assert server.latest_run()['id'] == rid


def _follow(ui, rid, until=None):
    rows, since, t0 = [], 0, time.time()
    while time.time() - t0 < 60:
        d = ui('/api/events?run=%s&since=%d' % (rid, since))[1]
        rows, since = rows + d['events'], d['next']
        if (until and any(map(until, d['events']))) or not d['alive'] and not d['events']:
            return rows
        time.sleep(.1)
    raise AssertionError('süre doldu')


def test_restart_joins_the_running_analysis_or_starts_a_small_one(ui):
    again = {'card': '90000001', 'test': '2003', 'demo': True}
    rid = ui('/api/start', {'demo': True})[1]['id']
    _follow(ui, rid, lambda e: e['type'] == 'task' and e.get('key') == '2003')
    assert ui('/api/restart', dict(again, demo=False))[0] == 409          # baska analiz suruyor
    assert ui('/api/restart', dict(again, test='yok'))[0] == 404
    assert ui('/api/restart', again) == (200, {'id': rid, 'started': False})
    rows = _follow(ui, rid)
    assert [e['key'] for e in rows if e['type'] == 'restart'] == ['2003'] and rows[-1]['code'] == 0
    assert ui('/api/report?card=90000001&demo=1')[1]['handoff']['ready']
    # kosu bitti: ayni liste ekranda kalir, yalniz istenen test islenir
    keys = [t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']]
    code, r = ui('/api/restart', dict(again, tests=keys))
    assert code == 200 and r['started'] and r['id'] != rid
    rows = _follow(ui, r['id'])
    assert {e['key'] for e in rows if e['type'] == 'task' and e['kind'] == 'analist'} == {'2003'}
    assert len([e for e in rows if e['type'] == 'test' and e.get('cached')]) == len(keys)
    assert ui('/api/report?card=90000001&demo=1')[1]['handoff']['ready']


def test_block_and_final_control_can_be_restarted_from_the_screen(ui):
    me = {'card': '90000001', 'demo': True}
    rid = ui('/api/start', {'demo': True})[1]['id']
    assert ui('/api/restart', dict(me, what='kart'))[0] == 400 and ui('/api/restart', dict(me, what='blok', test='yok'))[0] == 404
    _follow(ui, rid, lambda e: e['type'] == 'task' and e['kind'] == 'blok')
    assert ui('/api/restart', dict(me, what='blok', test='2001')) == (200, {'id': rid, 'started': False})
    rows = _follow(ui, rid)
    assert [e['key'] for e in rows if e['type'] == 'restart_block'][:1] == ['2001'] and rows[-1]['code'] == 0
    keys = [t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']]
    for ask in ({'what': 'blok', 'test': '2001'}, {'what': 'son'}):
        code, r = ui('/api/restart', dict(me, tests=keys, **ask))
        assert code == 200 and r['started']
        rows = _follow(ui, r['id'])
        assert not [e for e in rows if e['type'] == 'task' and e['kind'] in ('analist', 'verifier')] and rows[-1]['code'] == 0
        assert sum(e['type'] == 'block' for e in rows) == 4 and [e['reviewed'] for e in rows if e['type'] == 'report'] == [True]


def test_only_the_verifier_restarts_from_the_screen(ui, monkeypatch):
    monkeypatch.setattr(server.demo_model, 'SPEED', 6)
    me = {'card': '90000001', 'demo': True, 'test': '2001', 'what': 'verifier'}
    assert ui('/api/restart', me)[0] == 409
    rid = ui('/api/start', {'demo': True})[1]['id']
    _follow(ui, rid, lambda e: e['type'] == 'task' and e['kind'] == 'verifier' and e['key'] == '2001')
    assert ui('/api/restart', me) == (200, {'id': rid, 'started': False})
    rows = _follow(ui, rid)
    assert [(e['key'], e['late']) for e in rows if e['type'] == 'restart_verifier'] == [('2001', False)] and rows[-1]['code'] == 0
    assert [e['kind'] for e in rows if e['type'] == 'task' and e.get('key') == '2001'][:3] == ['analist', 'verifier', 'verifier']


def test_all_tests_left_for_review_restart_together(ui):
    """Kosu surerken de bittikten sonra da: elle onaylanan metne dokunulmaz, tekrar eden test bir kez islenir."""
    me = {'card': '90000001', 'demo': True}
    rid = ui('/api/start', {'demo': True})[1]['id']
    _follow(ui, rid, lambda e: e['type'] == 'task' and e['kind'] == 'blok')
    assert ui('/api/restart', dict(me, keys='2003'))[0] == 400 and ui('/api/restart', dict(me, keys=['yok']))[0] == 409
    assert ui('/api/restart', dict(me, keys=['2003', '2001', '2003'])) == (
        200, {'id': rid, 'started': False, 'keys': ['2001', '2003']})
    rows = _follow(ui, rid)
    assert sorted(e['key'] for e in rows if e['type'] == 'restart') == ['2001', '2003'] and rows[-1]['code'] == 0
    keys = [t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']]
    assert ui('/api/manual', dict(me, test='2002', action='approve'))[0] == 200
    assert ui('/api/restart', dict(me, keys=['2002']))[0] == 409
    code, r = ui('/api/restart', dict(me, tests=keys, keys=['2001', '2002', '2003']))
    assert code == 200 and r['started'] and r['keys'] == ['2001', '2003']
    rows = _follow(ui, r['id'])
    assert {e['key'] for e in rows if e['type'] == 'task' and e['kind'] == 'analist'} == {'2001', '2003'}
    assert rows[-1]['code'] == 0
    assert next(t for t in ui('/api/report?card=90000001&demo=1')[1]['tests'] if t['key'] == '2002')['manual']['approved']


def test_several_blocks_restart_together_from_the_screen(ui):
    """Kosu surerken de bittikten sonra da: yalniz istenen bloklar denetlenir, testler analiz edilmez, elle onay durur."""
    me = {'card': '90000001', 'demo': True, 'what': 'blok'}
    rid = ui('/api/start', {'demo': True})[1]['id']
    _follow(ui, rid, lambda e: e['type'] == 'task' and e['kind'] == 'blok')
    assert ui('/api/restart', dict(me, keys='2001'))[0] == 400 and ui('/api/restart', dict(me, keys=['yok']))[0] == 409
    assert ui('/api/restart', dict(me, keys=['3001', '2001', '3001'])) == (
        200, {'id': rid, 'started': False, 'keys': ['2001', '3001']})
    rows = _follow(ui, rid)
    assert {e['key'] for e in rows if e['type'] == 'restart_block'} == {'2001', '3001'} and rows[-1]['code'] == 0
    keys = [t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']]
    assert ui('/api/manual', dict(me, test='2001', action='approve'))[0] == 200
    code, r = ui('/api/restart', dict(me, tests=keys, keys=['2001', '3001']))
    assert code == 200 and r['started'] and r['keys'] == ['2001', '3001']
    rows = _follow(ui, r['id'])
    assert not [e for e in rows if e['type'] == 'task' and e['kind'] in ('analist', 'verifier')] and rows[-1]['code'] == 0
    assert next(t for t in ui('/api/report?card=90000001&demo=1')[1]['tests'] if t['key'] == '2001')['manual']['approved']


def test_edit_and_approval_from_the_screen(ui):
    """Kosu surerken kapali; bitince duzenleme denetlenir, onay hicbir kosu baslatmaz, yeniden analiz once sorar."""
    me = {'card': '90000001', 'test': '2003', 'demo': True}
    q = '/api/test?card=90000001&key=2003&demo=1'
    rid = ui('/api/start', {'demo': True})[1]['id']
    assert ui('/api/manual', dict(me, action='approve'))[0] == 409
    rows = _follow(ui, rid)
    me['tests'] = [t['key'] for t in next(e for e in rows if e['type'] == 'run')['tests']]
    d = ui(q)[1]
    assert d['locked'] == '' and d['manual'] is None and not d['new_info'] and not d['new_model']
    assert ui('/api/manual', dict(me, action='edit', fields={'q1': d['analysis']['q1']}))[0] == 400
    code, r = ui('/api/manual', dict(me, action='edit', fields={'q3': 'Benim metnim.'}))
    assert code == 200 and r['started']
    rows = _follow(ui, r['id'])
    assert {e['kind'] for e in rows if e['type'] == 'task'} == {'verifier', 'blok', 'son'} and rows[-1]['code'] == 0
    assert [e['tests'] for e in rows if e['type'] == 'task' and e.get('changed') == ['2003']]
    new = ui(q)[1]
    assert new['analysis']['q3'] == 'Benim metnim.' and new['original']['q3'] == d['analysis']['q3']
    assert new['locked'] == '' and 'edited' in new['manual'] and not new['recheck']
    assert ui('/api/manual', dict(me, action='approve')) == (200, {'status': 'onayli'})
    assert ui('/api/state')[1]['run']['id'] == r['id'] and ui('/api/state')[1]['run']['alive'] is False
    last = ui('/api/events?run=%s&since=0' % r['id'])[1]['events'][-1]
    assert (last['type'], last['approved'], last['handoff']['ready']) == ('manual', True, True)
    code, x = ui('/api/restart', me)
    assert code == 409 and x['manual'] and ui('/api/start', {'demo': True})[1]['manual']
    code, r = ui('/api/restart', dict(me, drop_manual=True))
    assert code == 200
    _follow(ui, r['id'])
    assert ui(q)[1]['manual'] is None


def test_screen_knows_when_a_result_used_other_info_or_model(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(server.card_info, '_path', lambda card: str(tmp_path / 'info' / (card + '.json')))
    keystore.write_json('settings.json', {'roles': {'main': {'conn': 'x', 'model': 'yeni'}}})
    meta = {'model': 'eski', 'test_info': server.card_info.mark('')}
    p = tmp_path / 'out' / 'results' / '90000001' / '2003.json'
    p.parent.mkdir(parents=True)

    def look(m):
        p.write_text(json.dumps({'test': '2003', 'analysis': {'q1': 'a', '_meta': m}}))
        d = ui('/api/test?card=90000001&key=2003')[1]
        return d['new_model'], d['new_info'], bool(d['locked'])
    assert look(meta) == ('yeni', False, True)
    server.card_info.save('90000001', 'U1 dizilmiyor', '2003')
    assert look(dict(meta, model='yeni')) == ('', True, True)
    assert look({}) == ('', False, True)            # eski kayit: bilinmiyor


def test_parallel_numbers_change_during_the_run(ui, monkeypatch, tmp_path):
    assert ui('/api/lanes', {'id': 'yok', 'workers': 2})[0] == 404
    monkeypatch.setattr(server.demo_model, 'SPEED', 10)
    rid = ui('/api/start', {'demo': True})[1]['id']
    assert ui('/api/lanes', {'id': rid, 'workers': 'x'})[0] == 400
    assert ui('/api/lanes', {'id': rid, 'workers': 3}) == (200, {'workers': 3})
    s = ui('/api/state')[1]['settings']
    assert s['workers'] == 3
    rows = _follow(ui, rid)
    assert [e['workers'] for e in rows if e['type'] == 'lanes'] == [3] and rows[-1]['code'] == 0
    assert ui('/api/lanes', {'id': rid, 'workers': 3})[0] == 409


def test_stopped_run_shows_and_downloads_the_current_results(ui):
    """Rapor yalniz kosunun sonunda yazilir; yarida kalan kosuda ekran ve indirilen dosya kayitli sonuclardan gelir."""
    q = '?card=90000001&demo=1'
    _follow(ui, ui('/api/start', {'demo': True})[1]['id'])
    official = server._report('90000001', True)
    before = open(official, encoding='utf-8').read()
    assert server.current_report('90000001', True) == official
    assert server.download('90000001', 'json', True)[0] == 'agentic_90000001.json'
    path = os.path.join(server.DEMO_OUTPUT, 'results', '90000001', '2003.json')
    r = json.load(open(path, encoding='utf-8'))
    r['analysis']['q3'], r['at'] = 'Yeni amaç.', '2099-01-01 00:00:00'
    for p in (path, path.replace(os.sep + 'results' + os.sep, os.sep + 'cache' + os.sep)):
        json.dump(r, open(p, 'w', encoding='utf-8'))
    doc = ui('/api/report' + q)[1]
    t = next(t for t in doc['tests'] if t['key'] == '2003')
    assert t['analysis']['q3'] == 'Yeni amaç.' and t['status'] == 'onayli' and not doc['handoff']['ready']
    assert doc['final_control']['note'] and '2003' in doc['final_control']['unread_tests']
    name, body = server.download('90000001', 'json', True)
    assert name == 'agentic_90000001_son_kontrol_eksik.json' and json.loads(body) == doc
    assert 'Son kontrol tamamlanmadı' in server.download('90000001', 'md', True)[1].decode('utf-8')
    assert ui('/api/report' + q)[1]['generated_at'] == doc['generated_at']         # degisiklik yoksa yeniden uretilmez
    # incele varken aktarma kapali, guncel JSON yine iner
    r['verifier'] = {'pass': False, 'issues': [{'severity': 'major', 'message': 'hata'}]}
    json.dump(r, open(path, 'w', encoding='utf-8'))
    body = json.loads(server.download('90000001', 'json', True)[1])
    assert body['counts']['needs_review'] == 1 and not body['handoff']['ready']
    assert '1 test incelenmeli.' in body['handoff']['reasons']
    # motorun raporu durur: blok ve son kontrolun okumadigi metin duzenlemeye acilmaz
    assert open(official, encoding='utf-8').read() == before
    d = ui('/api/test%s&key=2003' % q)[1]
    assert d['analysis']['q3'] == 'Yeni amaç.' and 'henüz okumadı' in d['locked']
    assert ui('/api/test%s&key=2001' % q)[1]['locked'] == ''


def test_results_open_before_the_first_report(ui):
    rid = ui('/api/start', {'demo': True})[1]['id']
    assert ui('/api/report?card=90000001&demo=1')[0] == 404
    _follow(ui, rid)
    os.remove(server._report('90000001', True))
    assert ui('/api/report?card=90000001&demo=1')[1]['counts'] == {'tests': 10, 'needs_review': 0, 'no_info': 0, 'missing': 0}
