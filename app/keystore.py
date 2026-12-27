# -*- coding: utf-8 -*-
"""API anahtarlari ve ayar klasoru.

Anahtar Windows'ta DPAPI ile sifrelenir: dosyayi yalniz ayni Windows kullanicisi ayni bilgisayarda
cozebilir. Diger sistemlerde anahtar yalniz uygulama acikken bellekte durur. Anahtar repoya, loga,
olay veya cikti dosyasina yazilmaz ve tarayiciya geri gonderilmez.
"""
import base64
import json
import os
import sys

_session = {}


def config_dir():
    base = os.environ.get('TESTANALIZ_CONFIG_DIR') or os.path.join(
        os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config'), 'KartAI', 'TestAnaliz')
    os.makedirs(base, exist_ok=True)
    return base


def read_json(name, default):
    try:
        with open(os.path.join(config_dir(), name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(name, obj):
    path = os.path.join(config_dir(), name)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def _dpapi(data, encrypt):
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    lib = ctypes.windll.crypt32
    fn = lib.CryptProtectData if encrypt else lib.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        return None
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(out.data, ctypes.c_void_p))


def set_key(cid, value):
    """'file' (sifreli, kalici) veya 'session' (yalniz bellekte) dondurur."""
    delete_key(cid)
    enc = _dpapi(value.encode('utf-8'), True)
    if enc:
        write_json('keys.dat', dict(read_json('keys.dat', {}),
                                    **{cid: base64.b64encode(enc).decode('ascii')}))
        return 'file'
    _session[cid] = value
    return 'session'


def get_key(cid):
    """(anahtar, kaynak); kaynak: file, session veya none."""
    enc = read_json('keys.dat', {}).get(cid)
    raw = _dpapi(base64.b64decode(enc), False) if enc else None
    if raw:
        return raw.decode('utf-8'), 'file'
    return (_session[cid], 'session') if cid in _session else ('', 'none')


def delete_key(cid):
    _session.pop(cid, None)
    keys = read_json('keys.dat', {})
    if keys.pop(cid, None):
        write_json('keys.dat', keys)
