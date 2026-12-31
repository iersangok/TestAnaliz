# -*- coding: utf-8 -*-
"""KartAI - Test Analiz Asistani arayuzu: yalniz bu bilgisayardan erisilen yerel uygulama sunucusu.

  python -X utf8 app/server.py            (Windows'ta baslat.bat)

Analiz ayri surecte (agent/run_agentic.py) kosar; durum, olay dosyasindan okunur. Pencere veya
sunucu kapansa da analiz surer, yeniden acilinca kaldigi yerden gosterilir. Internet gerekmez.
"""
import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'app'), os.path.join(ROOT, 'agent'),
                os.path.join(ROOT, 'docs', 'analysis')]
import agent_decide  # noqa: E402
import card_files  # noqa: E402
import agentic  # noqa: E402
import card_info  # noqa: E402
import demo_model  # noqa: E402
import evidence  # noqa: E402
import keystore  # noqa: E402
import manual  # noqa: E402

STATIC = os.path.join(ROOT, 'app', 'static')
DATA = os.path.join(ROOT, 'data')
OUTPUT = os.path.join(ROOT, 'output', 'agent')
DEMO_OUTPUT = os.path.join(OUTPUT, 'demo')
DEMO_CARD = '90000001'
ALIVE_S = 20            # nabiz 5 saniyede bir atar
ROLES = ('main', 'block', 'final')
MAX_WORKERS = 10        # ayni anda calisan ajan ust siniri (index.html ile ayni)
DEFAULTS = {'connections': [], 'workers': 6, 'card_context': True,
            'timeouts': {'main': 900, 'block': 14400, 'final': 900},
            'roles': {'main': {'conn': '', 'model': ''}, 'block': None, 'final': None}}
_proc = {}              # run id -> Popen (bu sunucunun baslattiklari)
_start_lock, _data_lock, _preview_lock = threading.Lock(), threading.Lock(), threading.Lock()


class Bad(Exception):
    """Kullaniciya gosterilecek hata."""
    def __init__(self, message, code=400, **extra):
        super().__init__(message)
        self.code, self.extra = code, extra


def runs_dir():
    return os.path.join(OUTPUT, 'runs')


def safe(name, what='ad'):
    name = str(name or '')
    if not re.fullmatch(r'[\w.\-]{1,120}', name) or name.strip('.') == '':
        raise Bad('Geçersiz %s: %s' % (what, name[:60]))
    return name


# ---- ayarlar -------------------------------------------------------------------------------

def settings():
    s = dict(DEFAULTS, **keystore.read_json('settings.json', {}))
    s['workers'] = min(MAX_WORKERS, s['workers'])      # sinir dusmeden once kaydedilmis olabilir
    s.pop('block_workers', None)        # eski surumde bloklarin ayri sayisi vardi
    s['timeouts'] = dict(DEFAULTS['timeouts'], **s['timeouts'])
    s['roles'] = dict(DEFAULTS['roles'], **s['roles'])
    if not s['connections']:            # ilk acilis: varsa .env ayarlariyla basla
        env = _dotenv()
        if env:
            s['connections'] = [{'id': 'env', 'name': '.env ayarları', 'url': env['base_url'],
                                 'thinking_style': env['thinking_style'], 'ssl': env['ssl']}]
            s['roles']['main'] = {'conn': 'env', 'model': env['model']}
    return s


def _dotenv():
    try:
        env = agent_decide.load_env()
    except (OSError, KeyError, ValueError):
        return None
    return None if env['base_url'] == 'https://sunucu/v1' else env


def key_of(cid):
    key, source = keystore.get_key(cid)
    if not key and cid == 'env':
        env = _dotenv()
        return (env['api_key'], 'env') if env and env['api_key'] else ('', 'none')
    return key, source


def public_settings():
    s = settings()
    s['connections'] = [dict(c, key_source=key_of(c['id'])[1]) for c in s['connections']]
    s['key_persistent'] = sys.platform == 'win32'
    return s


def save_settings(new):
    s = settings()
    known = {c['id'] for c in s['connections']}
    roles = dict(s['roles'])
    for r in ROLES:
        if r in (new.get('roles') or {}):
            v = new['roles'][r]
            if v and v.get('conn') and v['conn'] not in known:
                raise Bad('Seçilen bağlantı artık yok.')
            roles[r] = ({'conn': str(v.get('conn') or ''), 'model': str(v.get('model') or '').strip()}
                        if v else None)
    roles['main'] = roles['main'] or DEFAULTS['roles']['main']
    s['roles'] = roles
    try:
        s['workers'] = min(MAX_WORKERS, max(1, int(new.get('workers', s['workers']))))
        s['timeouts'] = {r: min(86400, max(10, int((new.get('timeouts') or {}).get(r, t))))
                         for r, t in s['timeouts'].items()}
    except (TypeError, ValueError):
        raise Bad('Paralel sayısı ve süre sınırı sayı olmalı.') from None
    s['card_context'] = bool(new.get('card_context', s['card_context']))
    keystore.write_json('settings.json', s)


def _connection(d):
    url = str(d.get('url') or '').strip().rstrip('/')
    url = re.sub(r'/chat/completions$', '', url)
    if not re.match(r'https?://[^/\s]+', url):
        raise Bad('Adres http:// veya https:// ile başlamalı.')
    ssl = str(d.get('ssl') or agent_decide.SSL_DEFAULT).strip()
    if ssl not in ('0', '1') and not os.path.isfile(ssl):
        raise Bad('CA dosyası bulunamadı: %s' % ssl)
    return {'id': str(d.get('id') or '') or uuid.uuid4().hex[:8],
            'name': str(d.get('name') or '').strip()[:60] or urlsplit(url).hostname, 'url': url,
            'thinking_style': 'api' if d.get('thinking_style') == 'api' else 'template', 'ssl': ssl}


def _conn_cfg(d):
    """Formdaki (kaydedilmemis olabilir) baglantidan model istemcisi ayari."""
    c = _connection(d)
    key = str(d.get('key') or '').strip()
    if not key and d.get('id'):
        old = next((x for x in settings()['connections'] if x['id'] == d['id']), None)
        if old and old['url'] == c['url']:      # kayitli anahtar baska adrese gonderilmez
            key = key_of(d['id'])[0]
    return c, {'base_url': c['url'], 'api_key': key, 'thinking_style': c['thinking_style'],
               'ssl': c['ssl'], 'max_tokens': 2048, 'timeout': 180, 'max_retries': 0, 'stream': True}


def models_of(d):
    _c, cfg = _conn_cfg(d)
    try:
        return {'models': agent_decide.list_models(cfg)}
    except RuntimeError as e:
        raise Bad('Model listesi alınamadı: %s' % _friendly(e)) from None


def _friendly(e):
    t = str(e)
    if 'HTTP 401' in t or 'HTTP 403' in t:
        return 'sunucu anahtarı kabul etmedi (%s)' % t[:8]
    if 'CERTIFICATE' in t.upper():
        return 'sertifika doğrulanamadı; şirket CA dosyasını seçin'
    if 'timed out' in t.lower():
        return 'sunucu zamanında cevap vermedi'
    if 'refused' in t.lower() or 'resolve' in t.lower() or 'Max retries' in t:
        return 'sunucuya ulaşılamadı; adresi ve ağı kontrol edin'
    return t[:300]


def save_connection(d):
    s = settings()
    old = next((x for x in s['connections'] if x['id'] == d.get('id')), None)
    if d.get('id') and not old:
        raise Bad('Bağlantı artık yok.')
    c, key = _connection(d), str(d.get('key') or '').strip()
    if old and old['url'] != c['url'] and not key and key_of(c['id'])[1] != 'none':
        raise Bad('Adres değişti; anahtarı yeniden girin.')
    s['connections'] = ([c if x['id'] == c['id'] else x for x in s['connections']] if old
                        else s['connections'] + [c])
    if key:
        keystore.set_key(c['id'], key)
    keystore.write_json('settings.json', s)
    return {'id': c['id']}


def delete_connection(cid):
    s = settings()
    s['connections'] = [c for c in s['connections'] if c['id'] != cid]
    for r, v in s['roles'].items():
        if v and v['conn'] == cid:
            s['roles'][r] = {'conn': '', 'model': ''} if r == 'main' else None
    keystore.delete_key(cid)
    keystore.write_json('settings.json', s)


def probe(d):
    """Arac cagrisi ve dusunme ayari bu modelde calisiyor mu?"""
    _c, cfg = _conn_cfg(d)
    cfg['model'] = str(d.get('model') or '')
    if not cfg['model']:
        raise Bad('Önce model seçin.')
    r = agent_decide.probe(cfg)
    err = (r['auto'] or {}).get('error') or (r['forced'] or {}).get('error')
    tools = bool((r['auto'] or {}).get('has_tool_calls'))
    if err and not tools:
        raise Bad('Model denemesi başarısız: %s' % _friendly(err))
    return {'tools': tools, 'thinking': bool(r['thinking_ok']),
            'seconds': (r['auto'] or {}).get('elapsed_s')}


# ---- kartlar -------------------------------------------------------------------------------

def cards():
    d, out = os.path.join(DATA, 'testseqs'), []
    for f in sorted(os.listdir(d) if os.path.isdir(d) else []):
        if f.endswith('_full.json'):
            card = f[:-len('_full.json')]
            try:
                evidence.core.schematic_path(card)
                err = ''
            except FileNotFoundError as e:
                err = 'Şematik analiz dosyası eksik.' if 'yok' in str(e) else str(e)
            out.append({'card': card, 'error': err, 'report': os.path.exists(_report(card, False)) or bool(_changed(card, False))})
    return out


def card_tests(card):
    with _data_lock:
        # dosya degismis olabilir: kartin bellekteki kopyasi atilir
        for cache in (evidence._CARDS, evidence._OCC_INDEX, evidence._INFER_CACHE,
                      evidence._EXEC_RANK):
            for k in list(cache):
                if k == card or (isinstance(k, tuple) and k[0] == card):
                    cache.pop(k, None)
        try:
            specs = {s['key']: s for s in evidence.occurrence_specs(card, include_headers=True)}
            order = [k for k in evidence.execution_order_keys(card) if k in specs]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise Bad('Kart okunamadı: %s' % str(e)[:200]) from None
    done = os.path.join(OUTPUT, 'results', card)
    return {'card': card, 'tests': [{
        'key': k, 'test': specs[k]['test'], 'sequence': specs[k]['sequence'],
        'desc': specs[k]['description'], 'group': specs[k]['is_container'],
        'done': os.path.exists(os.path.join(done, k + '.json'))}
        for k in order + [k for k in specs if k not in order]]}


def card_details(card, text=None, key=''):
    """Karta (key verilirse o teste) ozel metin ve icinde taninan malzemeler (yazim hatasi gorunsun diye)."""
    if text is not None:
        if not isinstance(text, str) or len(text) > card_info.MAX_CHARS:
            raise Bad('Bilgi en çok %d karakter olabilir.' % card_info.MAX_CHARS)
        if card not in {c['card'] for c in cards()}:
            raise Bad('Kart bulunamadı.', 404)
        # metin silinebilir: test akisi degisince kartta kalmayan testin notu temizlenebilsin
        if key and text.strip() and key not in {t['key'] for t in card_tests(card)['tests']}:
            raise Bad('Test bulunamadı.', 404)
    try:
        if text is not None:
            card_info.save(card, text, key)
        saved = card_info.read_all(card)
    except (OSError, ValueError) as e:
        raise Bad('Özel bilgiler okunamadı veya kaydedilemedi: %s' % str(e)[:200]) from None
    body = saved['tests'].get(key, '') if key else saved['text']
    try:
        with _data_lock:
            f, comp = card_info.facts(card, body=body), evidence.card_obj(card).comp
            found = [{'ref': r, 'type': comp[r].get('type') or ''} for r in sorted(f['refs'])]
            unknown = sorted(f['named'] - {str(r).upper() for r in f['refs']})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        found, unknown = [], []         # sematik okunamasa da metin gorunur
    return {'card': card, 'text': body, 'tests': saved['tests'], 'found': found, 'unknown': unknown}


def card_names(card):
    """Kartin malzeme ve hat adlari: arayuz bunlari sonuc metninde renklendirir."""
    try:
        with _data_lock:
            c = evidence.card_obj(card)
            return {'refs': sorted(map(str, c.comp)), 'nets': sorted(map(str, c.nets))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise Bad('Kart okunamadı: %s' % str(e)[:200]) from None


CARD_FILES = {'schematic': ('analyzedschems', '_analyzedschems.json'), 'testseq': ('testseqs', '_full.json')}


def check_card(d):
    """Secilen dosyalarin icerigi dogru mu, hangi karta ait? fix: test akisi zaten klasorde olan kart."""
    files = {k: d[k] for k in CARD_FILES if d.get(k) is not None}
    if d.get('fix'):
        folder, suffix = CARD_FILES['testseq']
        try:
            with open(os.path.join(DATA, folder, safe(d['fix'], 'kart numarası') + suffix), encoding='utf-8-sig') as f:
                files.setdefault('testseq', json.load(f))
        except (OSError, ValueError):
            pass
    with _data_lock:
        return card_files.check(files)


def add_card(d):
    """Dosyalar hangi adla secilirse secilsin uygulamanin bekledigi adla kaydedilir."""
    card, checked = safe(d.get('card'), 'kart numarası'), check_card(d)['files']
    if not checked:
        raise Bad('Dosya seçilmedi.')
    for k, r in checked.items():
        if r['error']:
            raise Bad('%s: %s' % (card_files.TITLES[k], r['error']))
    files = {os.path.join(DATA, CARD_FILES[k][0], card + CARD_FILES[k][1]): d[k] for k in checked if k in d}
    old = [os.path.basename(p) for p in files if os.path.exists(p)]
    if old and not d.get('overwrite'):
        raise Bad('Bu dosya zaten var: %s' % ', '.join(old), 409, exists=True)
    for path, obj in files.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(path + '.tmp', path)
    return {'card': card}


# ---- kosu ----------------------------------------------------------------------------------

def _run_env(s, demo, port):
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    # .env dosyasindaki baska bir modelin ayari kosuya karismasin
    env.update({p + k: '' for p in ('BLOCK_', 'FINAL_') for k in (
        'BASE_URL', 'API_KEY', 'MODEL', 'THINKING_STYLE', 'SSL_VERIFY')})
    env['ANALYST_CARD_CONTEXT_TOKENS'] = (env.get('ANALYST_CARD_CONTEXT_TOKENS') or '2000'
                                          ) if s['card_context'] else '0'
    env.update(TEST_WORKERS=str(s['workers']),
               WORKER_STREAM='1', WORKER_TIMEOUT=str(s['timeouts']['main']),
               BLOCK_TIMEOUT=str(s['timeouts']['block']), FINAL_TIMEOUT=str(s['timeouts']['final']))
    if demo:
        env.update(WORKER_BASE_URL='http://127.0.0.1:%d/demo/v1' % port, WORKER_API_KEY='demo',
                   WORKER_MODEL='demo-model', WORKER_THINKING_STYLE='template',
                   WORKER_SSL_VERIFY='1', BLOCK_MODEL='demo-kontrol', TESTANALIZ_OUTPUT=DEMO_OUTPUT,
                   NO_PROXY='127.0.0.1', no_proxy='127.0.0.1')
        return env
    conns = {c['id']: c for c in s['connections']}
    for role, prefix in (('main', 'WORKER_'), ('block', 'BLOCK_'), ('final', 'FINAL_')):
        r = s['roles'][role]
        if not r:
            continue
        c = conns.get(r['conn'])
        if not c or not r['model']:
            raise Bad('%s için bağlantı ve model seçin.' % {
                'main': 'Ana model', 'block': 'Blok kontrol', 'final': 'Son kontrol'}[role],
                need='models')
        env.update({prefix + 'BASE_URL': c['url'], prefix + 'API_KEY': key_of(c['id'])[0],
                    prefix + 'MODEL': r['model'], prefix + 'THINKING_STYLE': c['thinking_style'],
                    prefix + 'SSL_VERIFY': c['ssl']})
    return env


def run_info(rid):
    d = os.path.join(runs_dir(), safe(rid, 'koşu'))
    meta = keystore.read_json(os.path.join(d, 'meta.json'), None)
    if meta is None:
        raise Bad('Koşu bulunamadı.', 404)
    p = _proc.get(rid)
    try:
        beat = time.time() - os.path.getmtime(os.path.join(d, 'events.jsonl'))
    except OSError:
        beat = 1e9
    last = ''
    if p is None and beat < ALIVE_S:
        last = _last_type(os.path.join(d, 'events.jsonl'))
    meta['alive'] = (p.poll() is None if p else beat < ALIVE_S and last not in ('run_end', 'stopped', 'manual'))
    return meta


def _last_type(path):
    with open(path, 'rb') as f:
        f.seek(max(0, os.path.getsize(path) - 65536))
        lines = f.read().strip().split(b'\n')
    try:
        return json.loads(lines[-1]).get('type')
    except ValueError:
        return ''


def latest_run():
    d = runs_dir()
    for rid in sorted(os.listdir(d) if os.path.isdir(d) else [], reverse=True):
        try:
            return run_info(rid)
        except Bad:
            continue
    return None


def start_run(d, port):
    demo = bool(d.get('demo'))
    card = DEMO_CARD if demo else safe(d.get('card'), 'kart numarası')
    with _start_lock:
        cur = latest_run()
        if cur and cur['alive']:
            raise Bad('Bir analiz zaten sürüyor (%s).' % cur['card'], 409)
        env = _run_env(settings(), demo, port)
        known = [t['key'] for t in card_tests(card)['tests']]
        args = ['--cards', card]
        tests = d.get('tests')
        if tests:
            tests = [t for t in known if t in set(map(str, tests))]
            if not tests:
                raise Bad('Seçilen testler kartta yok.')
        if tests and len(tests) < len(known):
            args += ['--exact-keys', '--tests', ','.join(tests)]
        else:
            args.append('--all-numbered')
        by_hand = d.get('manual')       # elle duzenlenen veya ozgune donen test: yalniz denetimi yenilenir
        # yalniz bu testler islenir, digerleri kayitli haliyle ekranda durur
        again = [by_hand['test']] if by_hand else d.get('restart') or []
        block, final = d.get('restart_block') or [], bool(d.get('restart_final'))    # hicbir test analiz edilmez
        if block or final:
            if not set(block) <= set(tests or known):
                raise Bad('Test bulunamadı.', 404)
            args += ['--restart-block', ','.join(block)] if block else ['--restart-final']
        elif again:
            if not set(again) <= set(tests or known):
                raise Bad('Test bulunamadı.', 404)
            args += [] if by_hand else ['--restart', ','.join(again)]
        elif demo:
            _ask_before_losing(card, known, demo, d)
            demo_model.reset()
            shutil.rmtree(DEMO_OUTPUT, ignore_errors=True)
        lost = again if again and not by_hand else (tests or known) if d.get('force') and not demo else []
        _ask_before_losing(card, lost, demo, d)
        if (d.get('force') or demo) and not (again or block or final):
            args.append('--force')
        now = time.time()       # milisaniye: ayni saniyede acilan iki kosunun sirasi karismasin
        rid = '%s-%03d%s' % (time.strftime('%Y%m%d-%H%M%S', time.localtime(now)), now % 1 * 1000, uuid.uuid4().hex[:4])
        rd = os.path.join(runs_dir(), rid)
        os.makedirs(os.path.join(rd, 'restart'))        # kosu surerken yeniden baslatma istekleri
        if by_hand:
            keystore.write_json(os.path.join(rd, 'manual.json'), by_hand)
            args += ['--manual', os.path.join(rd, 'manual.json')]
        env['TESTANALIZ_EVENTS'] = os.path.join(rd, 'events.jsonl')
        open(env['TESTANALIZ_EVENTS'], 'w').close()
        flags = {}
        if sys.platform == 'win32':     # pencere kapansa da analiz surer
            flags['creationflags'] = (subprocess.CREATE_NO_WINDOW
                                      | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            flags['start_new_session'] = True
        with open(os.path.join(rd, 'console.log'), 'w', encoding='utf-8') as log:
            p = subprocess.Popen(
                [sys.executable, '-X', 'utf8', '-u', os.path.join(ROOT, 'agent', 'run_agentic.py')]
                + args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, **flags)
        _proc[rid] = p
        keystore.write_json(os.path.join(rd, 'meta.json'), {
            'id': rid, 'card': card, 'demo': demo, 'started': time.time()})
    return {'id': rid}


def restart_test(d, port):
    """Testi bastan analiz ettirir: analiz suruyorsa ona iletilir, surmuyorsa yeni kosu acilir.
    keys: toplu istek; elle duzenlenen veya onaylanan testler sorulmadan atlanir. 'blok' ile: her bloktan bir test.
    what 'blok': icinde bu test olan blogun denetimi, 'son': son kontrol; testler yeniden analiz edilmez.
    'verifier': testin suren denetimi; analistin metni korunur, yalniz analiz surerken."""
    card, demo, what = safe(d.get('card'), 'kart numarası'), bool(d.get('demo')), d.get('what') or 'test'
    if what not in ('test', 'blok', 'son', 'verifier'):
        raise Bad('Geçersiz işlem.')
    many = what in ('test', 'blok') and d.get('keys') is not None
    key = '' if what == 'son' or many else safe(d.get('test'), 'test')
    keys = _many(card, d['keys'], demo, what) if many else [key]
    out = {'keys': keys} if many else {}
    cur = latest_run()
    if not cur or not cur['alive']:
        if what == 'verifier':
            raise Bad('Analiz sürmüyor; yeniden başlatılacak verifier yok.', 409)
        job = {'test': {'restart': keys}, 'blok': {'restart_block': keys}, 'son': {'restart_final': True}}[what]
        return dict(start_run(dict({'card': card, 'demo': demo, 'tests': d.get('tests') or ([k for k in keys if k] or None),
                                    'drop_manual': d.get('drop_manual')}, **job), port), started=True, **out)
    if cur['card'] != card or cur['demo'] != demo:
        raise Bad('Şu an başka bir analiz sürüyor (%s). O bitince yeniden başlatabilirsiniz.' % cur['card'], 409)
    if key and key not in {t['key'] for t in card_tests(card)['tests']}:
        raise Bad('Test bulunamadı.', 404)
    if what == 'test':
        _ask_before_losing(card, keys, demo, d)
    try:
        for k in keys:
            open(os.path.join(runs_dir(), cur['id'], 'restart', {'test': '', 'blok': 'blok@', 'son': 'son@', 'verifier': 'verifier@'}[what] + k), 'w').close()
    except OSError:         # motor klasoru sildi: artik istek almiyor
        raise Bad('Analiz şu an kapanıyor. Birkaç saniye sonra yeniden deneyin.', 409) from None
    return dict(out, id=cur['id'], started=False)


def _many(card, keys, demo, what):
    """Toplu yeniden baslatmada islenecek testler, kart sirasiyla ve birer kez. Blok denetimi metni silmez:
    'blok' isteginde elle duzenlenen test atlanmaz."""
    if not isinstance(keys, list):
        raise Bad('Geçersiz istek.')
    want = set(map(str, keys))
    out = [t['key'] for t in card_tests(card)['tests']
           if t['key'] in want and (what == 'blok' or not manual.marks(_result(card, t['key'], demo) or {}))]
    if not out:
        raise Bad('Yeniden başlatılacak %s kalmadı.' % what, 409)
    return out


def _ask_before_losing(card, keys, demo, d):
    """Yeniden analiz elle yapilan duzenleme ve onayi siler: kullanici bilerek istemis olmali."""
    if d.get('drop_manual'):
        return
    mine = [k for k in keys if manual.marks(_result(card, k, demo) or {})]
    if mine:
        raise Bad('Yeniden analiz, elle yaptığınız düzenlemeyi veya onayı siler (%s).' % ', '.join(
            k.split('__')[0] for k in mine[:10]) + (' ve %d test daha.' % (len(mine) - 10) if len(mine) > 10 else ''),
            409, manual=True)


def _why_locked(r, rep):
    """Duzenle ve Onayla neden kapali? Aciksa bos. Rapor, blok kontrolcu ve son kontrol bittikten sonra yazilir:
    icinde bu sonuc varsa hicbir ajan metni artik degistirmeyecektir."""
    if r.get('incomplete') or (r.get('analysis') or {}).get('error'):
        return 'Bu testin tamamlanmış bir sonucu yok.'
    if not rep or (rep.get('analyzed_at'), rep.get('text_version')) != (r.get('at'), r.get('edited_at')):
        return 'Blok kontrol ve son kontrol bu sonucu henüz okumadı; analiz tamamlanınca açılır.'
    if rep.get('input_changed'):
        return 'Testin girdisi değişmiş; önce yeniden analiz edin.'
    return ''


def _reported(card, key, demo, latest=False):
    """Testin rapordaki hali; latest: kosu yarida kaldiysa ekrandaki guncel rapordan. Yeni rapor uretmez."""
    paths = [p for p in (_report(card, demo), latest and _report(card, demo, preview=True)) if p and os.path.exists(p)]
    try:
        return next((t for t in _read_report(max(paths, key=_mtime))['tests'] if t['key'] == key), None) if paths else None
    except (OSError, ValueError):
        return None


def by_hand(d, port):
    """Duzenle, ozgune don, yeniden kontrol et: verifier, blok ve son kontrol calisir. Onayla ve geri al:
    hicbir model calismaz, yalniz rapor yenilenir."""
    card, key, demo = safe(d.get('card'), 'kart numarası'), safe(d.get('test'), 'test'), bool(d.get('demo'))
    action = d.get('action')
    if action not in ('edit', 'restore', 'check', 'approve', 'unapprove'):
        raise Bad('Geçersiz işlem.')
    cur = latest_run()
    if cur and cur['alive']:
        raise Bad('Analiz sürüyor. Bitince düzenleyebilir veya onaylayabilirsiniz.', 409)
    r = _result(card, key, demo)
    if not r:
        raise Bad('Bu testin sonucu henüz yok.', 404)
    why = _why_locked(r, _reported(card, key, demo)) if action in ('edit', 'approve') else ''
    if why:
        raise Bad(why, 409)
    job = {'test': key, 'action': action}
    if action in ('approve', 'unapprove'):
        return _approve(card, job, demo)
    if action == 'edit':
        try:
            manual.merge(r['analysis'], d.get('fields'))
        except ValueError as e:
            raise Bad(str(e)) from None
        job['fields'] = d['fields']
    return dict(start_run({'card': card, 'demo': demo, 'tests': d.get('tests') or [key], 'manual': job}, port),
                started=True)


def _approve(card, job, demo):
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1', **(
        {'TESTANALIZ_OUTPUT': DEMO_OUTPUT} if demo else {}))
    env.pop('TESTANALIZ_EVENTS', None)
    path = os.path.join(OUTPUT, 'elle_onay.json')
    with _start_lock:
        cur = latest_run()
        if cur and cur['alive']:
            raise Bad('Analiz sürüyor. Bitince onaylayabilirsiniz.', 409)
        keystore.write_json(path, job)
        p = subprocess.run([sys.executable, '-X', 'utf8', os.path.join(ROOT, 'agent', 'run_agentic.py'), '--cards', card,
                            '--render-only', '--manual', path], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, encoding='utf-8', errors='replace',
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        if p.returncode:
            raise Bad('Kaydedilemedi: %s' % (p.stderr or p.stdout).strip()[-200:], 500)
        doc = _read_report(_report(card, demo))
        t = next(t for t in doc['tests'] if t['key'] == job['test'])
        if cur and cur['card'] == card and cur['demo'] == demo:     # canli ekran da yeni durumu gostersin
            row = {'t': round(time.time(), 2), 'type': 'manual', 'key': job['test'], 'status': t['status'],
                   'approved': bool((t['manual'] or {}).get('approved')), 'counts': doc['counts'],
                   'handoff': doc['handoff']}
            with open(os.path.join(runs_dir(), cur['id'], 'events.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return {'status': t['status']}


def set_lanes(d):
    """Suren kosunun paralel sayisi: motor dosyayi saniyede bir okur (agent/lanes.py). Sonraki analizde de gecerlidir."""
    rid = safe(d.get('id'), 'koşu')
    try:
        new = {'workers': min(MAX_WORKERS, max(1, int(d.get('workers'))))}
    except (TypeError, ValueError):
        raise Bad('Paralel sayısı sayı olmalı.') from None
    if not run_info(rid)['alive']:
        raise Bad('Analiz bitti; sayıyı Yeni analiz ekranından değiştirebilirsiniz.', 409)
    keystore.write_json(os.path.join(runs_dir(), rid, 'paralel.json'), new)
    save_settings(new)
    return new


def stop_run(rid):
    if not run_info(rid)['alive']:
        return {}
    open(os.path.join(runs_dir(), rid, 'stop'), 'w').close()
    p = _proc.get(rid)
    if p:
        def kill():
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        threading.Thread(target=kill, daemon=True).start()
    return {}


def events(rid, since):
    info = run_info(rid)            # once canlilik: sonra yazilan olaylar kacmaz
    path = os.path.join(runs_dir(), rid, 'events.jsonl')
    with open(path, 'rb') as f:
        f.seek(since)
        raw = f.read()
    raw = raw[:raw.rfind(b'\n') + 1]
    rows = []
    for line in raw.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    out = {'events': rows if since else _compact(rows), 'next': since + len(raw), 'alive': info['alive'],
           'now': time.time()}
    if not info['alive']:
        with open(os.path.join(runs_dir(), rid, 'console.log'), encoding='utf-8',
                  errors='replace') as f:
            out['console'] = f.read()[-4000:]
    return out


def _compact(rows):
    """Ilk yuklemede eski akis parcalarini seyreltir; suren iste son 40 parcanin,
    biten iste son 3 parcanin metni kalir."""
    ended = {r['id'] for r in rows if r['type'] == 'task_end'}
    prog = {}
    for i, r in enumerate(rows):
        if r['type'] == 'progress':
            prog.setdefault(r['id'], []).append(i)
    drop, beats = set(), [i for i, r in enumerate(rows) if r['type'] == 'beat']
    drop.update(beats[:-1])
    for tid, idx in prog.items():
        step = len(idx) // 150 + 1
        for n, i in enumerate(idx[:-3 if tid in ended else -40]):
            if n % step:
                drop.add(i)
            else:
                rows[i] = {k: v for k, v in rows[i].items() if k != 'tail'}
    return [r for i, r in enumerate(rows) if i not in drop]


# ---- sonuclar ------------------------------------------------------------------------------

def _report(card, demo, ext='json', preview=False):
    out = DEMO_OUTPUT if demo else OUTPUT
    base = (os.path.join(out, 'guncel') if preview else os.path.join(out, 'docs') if demo
            else os.path.join(ROOT, 'docs', 'analysis'))
    return os.path.join(base, card, 'agentic_%s.%s' % (card, ext))


def _read_report(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _changed(card, demo):
    """Test sonuclari, blok ozeti ve son kontrol kaydinin son yazilma ani. Hic sonuc yoksa 0."""
    out = DEMO_OUTPUT if demo else OUTPUT
    d = os.path.join(out, 'results', card)
    tests = [_mtime(os.path.join(d, f)) for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith('.json')]
    return max(tests + [_mtime(os.path.join(out, 'block_controller', 'block_controller_summary_%s.json' % card)),
                        _mtime(os.path.join(out, 'cache', card, '_final_control.json'))]) if tests else 0


def current_report(card, demo):
    """Guncel raporun yolu. Motor raporu kosunun sonunda yazar; kosu suruyorsa veya yarida kaldiysa ayni rapor
    kayitli sonuclardan, model calistirmadan ayri bir klasore uretilir. Motorun raporuna dokunulmaz: Duzenle ve
    Onayla ona bakar (_why_locked)."""
    path, new = _report(safe(card, 'kart numarası'), demo), _report(card, demo, preview=True)
    with _preview_lock:
        at = _changed(card, demo)
        if os.path.exists(path) and _mtime(path) >= at:
            return path
        if not at:
            raise Bad('Bu kart için henüz sonuç yok.', 404)
        if _mtime(new) != at:
            env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1', TESTANALIZ_OUTPUT=DEMO_OUTPUT if demo else OUTPUT)
            env.pop('TESTANALIZ_EVENTS', None)
            p = subprocess.run([sys.executable, '-X', 'utf8', os.path.join(ROOT, 'agent', 'run_agentic.py'), '--cards', card,
                                '--preview', os.path.join(DEMO_OUTPUT if demo else OUTPUT, 'guncel')], cwd=ROOT, env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace',
                               creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if p.returncode or not os.path.exists(new):
                raise Bad('Güncel rapor hazırlanamadı: %s' % (p.stderr or p.stdout).strip()[-200:], 500)
            os.utime(new, ns=(at, at))      # hangi kayitlardan uretildigi: biri degisince yeniden uretilir
    return new


def report(card, demo):
    try:
        return _read_report(current_report(card, demo))
    except (OSError, ValueError):
        raise Bad('Rapor okunamadı.', 500) from None


def download(card, kind, demo):
    """(dosya adi, icerik). Son kontrol eksikse dosyanin adi da bunu soyler."""
    path = current_report(card, demo)
    done = (_read_report(path).get('final_control') or {}).get('reviewed')
    name = 'agentic_%s%s' % (card, '' if done else '_son_kontrol_eksik')
    with open(path[:-len('json')] + kind, 'rb') as f:
        return '%s.%s' % (name, kind), f.read()


def _result(card, key, demo):
    path = os.path.join(DEMO_OUTPUT if demo else OUTPUT, 'results', safe(card, 'kart numarası'), safe(key, 'test') + '.json')
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def test_result(card, key, demo):
    r = _result(card, key, demo)
    if r is None:
        raise Bad('Bu testin sonucu henüz yok.', 404)
    cc, a, v = r.get('condition_card') or {}, r.get('analysis') or {}, r.get('verifier') or {}
    f, ex = cc.get('facts') or {}, cc.get('execution_step') or {}
    final, rep = _reported(card, key, demo), _reported(card, key, demo, latest=True)
    if rep and (rep.get('analyzed_at'), rep.get('text_version')) == (r.get('at'), r.get('edited_at')):
        a = dict(rep['analysis'], _meta=a.get('_meta'))     # son kontrolun dil duzeltmeleri de gorunsun
    else:
        rep = None
    read = bool(final) and (final.get('analyzed_at'), final.get('text_version')) == (r.get('at'), r.get('edited_at'))
    meta, model = a.get('_meta') or {}, (settings()['roles']['main'] or {}).get('model')
    first, gone = (r.get('edit') or {}).get('original') or {}, v.get('info_missing')
    nets = list(dict.fromkeys((cc.get('nets') or []) + ([(a.get('measured_net') or {}).get('net')] if isinstance(
        a.get('measured_net'), dict) and a['measured_net'].get('net') and not cc.get('nets') else [])))
    return {
            'manual': manual.marks(r), 'locked': _why_locked(r, final), 'reasons': (rep or {}).get('review_reasons') or [],
            **{k: (rep or {}).get(k) for k in ('review_source', 'review_issue', 'final_talk')},
            'recheck': bool(r.get('edit')) and (bool(v.get('pending')) or not read),
            'original': {k: x for k, x in (first.get('analysis') or {}).items() if k != '_meta'} or None,
            # sonuc hangi modelle ve hangi teste ozel bilgiyle yazildi? Eski kayitta yoksa bilinmez.
            'new_model': model if not demo and model and meta.get('model') and meta['model'] != model else '',
            'new_info': 'test_info' in meta and meta['test_info'] != card_info.mark(card_info.read(card, key)),
            'info_missing': gone and dict(gone, candidates=agentic.candidates(cc)),
            'key': key, 'test': r.get('test'), 'description': ex.get('description'),
            'sequence': (cc.get('occurrence') or {}).get('sequence'), 'mode': cc.get('mode'),
            'nets': nets, 'limit': agentic.limit_of(r), 'questions': agentic.questions(dict(r, analysis=a)),
            'instrument': (cc.get('instrument') or {}).get('device'),
            'analysis': {k: x for k, x in a.items() if k != '_meta'}, 'verifier_pass': v.get('pass'),
            'issues': v.get('issues') or [], 'rules': r.get('deterministic_issues') or [],
            'rounds': (r.get('repair_rounds') or 0) + 1, 'incomplete': r.get('incomplete'),
            'triggers': [{'source': t.get('source'), 'at': t.get('at'), 'feedback': t.get('feedback')}
                         for t in r.get('triggers') or [] if isinstance(t, dict)],
            'tools': len(r.get('tool_evidence') or []), 'at': r.get('at')}


# ---- HTTP ----------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def _send(self, body, ctype='application/json; charset=utf-8', code=200, **headers):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        for k, v in dict({
                'Content-Type': ctype, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store',
                'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
                'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'"},
                **{k.replace('_', '-'): v for k, v in headers.items()}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self, post=False):
        """Baska bir web sitesinin bu yerel sunucuyu kullanmasini engeller."""
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
        if host not in ('127.0.0.1', 'localhost'):
            raise Bad('Erişim yok.', 403)
        if post and self.headers.get('X-TestAnaliz') != '1':
            raise Bad('Erişim yok.', 403)

    def _run(self, fn):
        try:
            fn()
        except Bad as e:
            self._send(dict(e.extra, error=str(e)), code=e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            self._send({'error': 'Beklenmeyen hata: %s' % str(e)[:200]}, code=500)

    def do_GET(self):
        self._run(self._get)

    def do_POST(self):
        self._run(self._post)

    def _get(self):
        self._guard()
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        demo, p = q.get('demo') == '1', u.path
        if p == '/api/ping':
            return self._send({'app': 'testanaliz'})
        if p == '/api/state':
            return self._send({'settings': public_settings(), 'cards': cards(), 'run': latest_run()})
        if p == '/api/tests':
            return self._send(card_tests(safe(q.get('card'), 'kart numarası')))
        if p == '/api/card_info':
            return self._send(card_details(safe(q.get('card'), 'kart numarası'), key=q.get('test') or ''))
        if p == '/api/names':
            return self._send(card_names(safe(q.get('card'), 'kart numarası')))
        if p == '/api/events':
            return self._send(events(safe(q.get('run'), 'koşu'), int(q.get('since') or 0)))
        if p == '/api/report':
            return self._send(report(q.get('card'), demo))
        if p == '/api/test':
            return self._send(test_result(q.get('card'), q.get('key'), demo))
        if p == '/api/download':
            name, body = download(q.get('card'), 'md' if q.get('kind') == 'md' else 'json', demo)
            return self._send(body, 'application/octet-stream', Content_Disposition=
                              'attachment; filename="%s"' % name.encode('ascii', 'replace').decode())
        name = 'index.html' if p == '/' else p.lstrip('/')
        path = os.path.realpath(os.path.join(STATIC, name))
        if not path.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(path):
            raise Bad('Bulunamadı.', 404)
        ctype = {'.js': 'text/javascript', '.woff2': 'font/woff2'}.get(
            os.path.splitext(path)[1]) or mimetypes.guess_type(path)[0] or 'text/plain'
        with open(path, 'rb') as f:
            self._send(f.read(), ctype + ('; charset=utf-8' if 'text' in ctype else ''))

    def _post(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 200e6:
            self.close_connection = True
            raise Bad('Dosya çok büyük.', 413)
        raw = self.rfile.read(n)
        demo = self.path == '/demo/v1/chat/completions'
        self._guard(post=not demo)
        try:
            d = json.loads(raw or b'{}')
        except ValueError:
            raise Bad('Geçersiz istek.') from None
        if demo:
            return self._demo(d)
        port = self.server.server_address[1]
        fn = {'/api/settings': lambda: save_settings(d), '/api/connection': lambda: save_connection(d),
              '/api/connection/delete': lambda: delete_connection(d.get('id')),
              '/api/models': lambda: models_of(d), '/api/probe': lambda: probe(d),
              '/api/card': lambda: add_card(d), '/api/card_check': lambda: check_card(d),
              '/api/card_info': lambda: card_details(safe(d.get('card'), 'kart numarası'), d.get('text') or '',
                                                     str(d.get('test') or '')),
              '/api/start': lambda: start_run(d, port),
              '/api/restart': lambda: restart_test(d, port),
              '/api/manual': lambda: by_hand(d, port),
              '/api/lanes': lambda: set_lanes(d),
              '/api/stop': lambda: stop_run(safe(d.get('id'), 'koşu'))}.get(self.path)
        if not fn:
            raise Bad('Bulunamadı.', 404)
        self._send(fn() or {'ok': True})

    def _demo(self, body):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        for part in demo_model.chunks(body):
            self.wfile.write(b'data: ' + json.dumps(part).encode() + b'\n\n')
            self.wfile.flush()
        self.wfile.write(b'data: [DONE]\n\n')


def serve(port):
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def _running(port):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:%d/api/ping' % port, timeout=2) as r:
            return json.load(r).get('app') == 'testanaliz'
    except (OSError, ValueError):
        return False


def open_window(url):
    """Windows'ta Edge'i adres cubugu olmadan, ekrani kaplayan ayri pencere olarak acar.

    Edge acikken veya eski pencere boyutunu hatirlarken --start-maximized'i yok sayabilir; '#buyut'
    gorunce sayfa kendi penceresini buyutur (app.js)."""
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles')):
        exe = os.path.join(base or '', 'Microsoft', 'Edge', 'Application', 'msedge.exe')
        if base and os.path.exists(exe):
            subprocess.Popen([exe, '--app=' + url + '#buyut', '--start-maximized'])
            return
    webbrowser.open(url)


def main():
    ap = argparse.ArgumentParser(description='KartAI - Test Analiz Asistani')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-window', action='store_true')
    args = ap.parse_args()
    for port in range(args.port, args.port + 10):
        url = 'http://127.0.0.1:%d/' % port
        if _running(port):
            print('KartAI - Test Analiz Asistanı zaten açık: %s' % url)
            return args.no_window or open_window(url)
        try:
            srv = serve(port)
            break
        except OSError:
            continue
    else:
        sys.exit('Boş port bulunamadı.')
    print('KartAI - Test Analiz Asistanı: %s\nBu pencereyi açık bırakın: kapanırsa ekranın bağlantısı kopar, süren analiz kapanmaz.\n'
          'Kapatmak için Ctrl+C.' % url, flush=True)
    if not args.no_window:
        threading.Timer(.4, open_window, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
