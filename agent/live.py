# -*- coding: utf-8 -*-
"""Canli durum olaylari: motor yazar, arayuz (app/) okur.

TESTANALIZ_EVENTS bir dosya yolu gosteriyorsa her olay o dosyaya bir JSON satiri olarak eklenir;
yoksa hicbir sey yapilmaz. Olay yazilamamasi analizi durdurmaz.
Is (task) = bir ajanin tek bir gorevi. `lane`, isi yuruten paralel kanalin numarasidir.
"""
import contextlib
import itertools
import json
import os
import queue
import threading
import time

BEAT_S = 5
_lock, _ids, _local = threading.Lock(), itertools.count(1), threading.local()
_file, _path = None, None
_calls = []
interrupts = False      # kosu surerken "Yeniden baslat" kabul ediliyor mu (restarts.py acar)
_passes = {}            # kesilebilen isler: ad -> acik gecislerin iptal isaretleri


def start(path=None):
    """Olay dosyasini acar, nabiz atmaya baslar. Yol verilmezse ortam degiskeninden okunur."""
    global _file, _path
    path = path or os.environ.get('TESTANALIZ_EVENTS')
    if not path or _file:
        return False
    _file, _path = open(path, 'a', encoding='utf-8'), path
    threading.Thread(target=_beat, daemon=True, name='nabiz').start()
    threading.Thread(target=_watch_stop, daemon=True, name='durdur').start()
    return True


def stop():
    global _file
    with _lock:
        if _file:
            _file.close()
        _file = None


def _beat():
    """Nabiz: arayuz surecin yasadigini buradan anlar."""
    while _file:
        emit('beat')
        time.sleep(BEAT_S)


def _watch_stop():
    """`stop` dosyasi gorulurse surec kapanir; biten turlar kayitli oldugu icin sonraki kosu
    kaldigi yerden devam eder. Olay yazimi takilsa bile kapanir."""
    flag = os.path.join(os.path.dirname(_path), 'stop')
    while _file:
        if os.path.exists(flag):
            t = threading.Thread(target=emit, args=('stopped',), daemon=True)
            t.start()
            t.join(2)
            os._exit(3)
        time.sleep(1)


def emit(type_, **data):
    global _file
    if not _file:
        return
    line = json.dumps(dict({'t': round(time.time(), 2), 'type': type_}, **data),
                      ensure_ascii=False, default=str)
    with _lock:
        try:
            if _file:
                _file.write(line + '\n')
                _file.flush()
                if type_ == 'stopped':      # son satir bu kalir: arayuz kosunun bittigini buradan anlar
                    _file = None
        except (OSError, ValueError):
            pass


def _ctx():
    return getattr(_local, 'ctx', {})


def current_key():
    """Bu is parcaciginda islenen testin ic anahtari."""
    return _ctx().get('key')


def current_round():
    """Islenen testin turu (1, 2, 3...); test turu olmayan iste None."""
    return _ctx().get('round')


@contextlib.contextmanager
def context(**kw):
    """Bu is parcaciginda acilan islere eklenecek alanlar (key, round, source)."""
    old = _ctx()
    _local.ctx = dict(old, **kw)
    try:
        with abortable(kw['key']) if 'key' in kw else contextlib.nullcontext():
            yield
    finally:
        _local.ctx = old


@contextlib.contextmanager
def restarted(on=True):
    """Icindeki model cagrilari, kullanicinin yeniden baslattigi ise aittir (sicaklik: agent_decide.temperature)."""
    old = is_restarted()
    _local.restarted = old or bool(on)
    try:
        yield
    finally:
        _local.restarted = old


def is_restarted():
    return getattr(_local, 'restarted', False)


class Aborted(Exception):
    """Kullanici testi yeniden baslatti; surmekte olan gecis birakildi."""


@contextlib.contextmanager
def abortable(*names):
    """Icindeki model cagrilari, adlardan biriyle abort(ad) denince kesilir."""
    token, old = threading.Event(), getattr(_local, 'token', None)
    with _lock:
        for name in names:
            _passes.setdefault(name, []).append(token)
    if old and old.is_set():        # distaki is, bu acilirken kesildi
        token.set()
    _local.token = token
    try:
        yield
    finally:
        _local.token = old
        with _lock:
            for name in names:
                _passes[name].remove(token)
                if not _passes[name]:
                    del _passes[name]


def abort(name):
    """Bu adla suren is varsa keser (once distaki). Donen: surmekte olan is var miydi?"""
    with _lock:
        tokens = list(_passes.get(name, ()))
    for t in tokens:
        t.set()
    return bool(tokens)


def check():
    token = getattr(_local, 'token', None)
    if token and token.is_set():
        raise Aborted('yeniden başlatıldı')


def pause(seconds):
    token = getattr(_local, 'token', None)
    if token and interrupts:
        token.wait(seconds)
        check()
    else:
        time.sleep(seconds)


def interruptible(fn, *args):
    """fn'i calistirir; is kesilirse model hic veri gondermese de hemen doner. Birakilan istek,
    ilk gelen veride veya kendi sure sinirinda kapanir."""
    token = getattr(_local, 'token', None)
    if not token or not interrupts:
        return fn(*args)
    check()
    out, state = queue.Queue(), dict(_local.__dict__)

    def work():
        _local.__dict__.update(state)
        try:
            out.put((True, fn(*args)))
        except BaseException as e:
            out.put((False, e))
    threading.Thread(target=work, daemon=True, name='istek').start()
    while True:
        try:
            ok, value = out.get(timeout=.5)
        except queue.Empty:
            check()
            continue
        check()
        if ok:
            return value
        raise value


def note(type_, **data):
    """Baglamdaki test ve turla birlikte olay yazar."""
    emit(type_, **dict(_ctx(), **data))


@contextlib.contextmanager
def lane(n):
    """Icinde acilan isler ekranda bu kanalda gorunur."""
    _local.lane = n
    try:
        yield
    finally:
        _local.lane = None


def _lane():
    if getattr(_local, 'lane', None) is not None:
        return _local.lane
    tail = threading.current_thread().name.rsplit('_', 1)[-1]
    return int(tail) if tail.isdigit() else 0


class Task:
    def __init__(self, kind):
        self.id, self.kind, self.result = next(_ids), kind, {}
        self.calls = self.tokens_in = self.tokens_out = 0
        self.t0 = self.sent = 0.0
        self.total = 0


@contextlib.contextmanager
def task(kind, **info):
    tk, old = Task(kind), getattr(_local, 'task', None)
    tk.t0 = time.time()
    _local.task = tk
    emit('task', id=tk.id, kind=kind, lane=_lane(), **dict(_ctx(), **info))
    err = None
    try:
        yield tk
    except Aborted:
        tk.result = {'aborted': True}
        raise
    except Exception as e:
        err = str(e)[:300]
        raise
    finally:
        _local.task = old
        emit('task_end', id=tk.id, error=err, calls=tk.calls, tokens_in=tk.tokens_in,
             tokens_out=tk.tokens_out, **tk.result)


def usage(tokens_in, tokens_out):
    tk = getattr(_local, 'task', None)
    if tk:
        tk.calls += 1
        tk.tokens_in += tokens_in or 0
        tk.tokens_out += tokens_out or 0


def step(type_, **data):
    """Acik ise ait olay: call (model cagrisi), tool (arac), retry (yeniden deneme)."""
    tk = getattr(_local, 'task', None)
    if type_ == 'call':
        check()
    if tk:
        tk.sent = tk.total = 0
        emit(type_, id=tk.id, **data)


def _times_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.environ.get('TESTANALIZ_OUTPUT') or os.path.join(root, 'output', 'agent')
    return os.path.join(out, 'call_times.jsonl')


def record_call(**data):
    """Model cagrisinin suresi: output/agent/call_times.jsonl. Bir ajan isi disinda yazilmaz."""
    tk = getattr(_local, 'task', None)
    if not tk:
        return
    row = dict({'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'kind': tk.kind}, **dict(_ctx(), **data))
    with _lock:
        _calls.append(row)
        try:
            os.makedirs(os.path.dirname(_times_path()), exist_ok=True)
            with open(_times_path(), 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
        except OSError:
            pass


def call_times():
    """Bu kosunun ajan basina sure ozeti (saniye)."""
    out = {}
    with _lock:
        for r in _calls:
            out.setdefault(r['kind'], []).append(r)
    rows = {}
    for kind, rs in out.items():
        ok = sorted(r['seconds'] for r in rs if r['status'] == 'tamam')
        rows[kind] = {'calls': len(rs), 'median': ok[len(ok) // 2] if ok else None,
                      'max': ok[-1] if ok else None,
                      'timeouts': sum(r['status'] == 'zaman_asimi' for r in rs)}
    return rows


def progress(chars, think_chars, text, thinking, last=False):
    """Akan cevap. Ilk dakika saniyede bir, uzun islerde seyrek yazilir ki dosya sismesin.
    tail son olaydan beri gelen metindir; ekran parcalari birlestirip tum metni gosterir."""
    tk, now = getattr(_local, 'task', None), time.time()
    if not tk or not _file:
        return
    age = now - tk.t0
    if chars + think_chars == tk.total:
        return
    if last or now - tk.sent >= (1 if age < 60 else 2 if age < 600 else 5):
        tk.sent, new = now, chars + think_chars - tk.total
        tk.total = chars + think_chars
        emit('progress', id=tk.id, chars=chars, think=think_chars, thinking=thinking,
             tail=text[-max(400, min(new, 6000)):])
