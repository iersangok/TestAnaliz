# -*- coding: utf-8 -*-
"""Karta Ozel Bilgiler: test tasarim muhendisinin analizden once yazdigi serbest metin.

Sematikte gorunmeyen gercekleri tasir (dizilmeyen malzeme, disaridan verilen sinyal, yerine lehim).
Kartin metni butun ajanlara, testin metni yalniz o testi degerlendiren ajanlara verilir; ikisi de
sematikten ustundur. Metin yoksa hicbir girdi degismez.
Gizli kart bilgisi icerebilir: data/card_info/ git'e eklenmez.
"""
import hashlib
import json
import os
import re
import threading

import evidence

MAX_CHARS = 8000
MAX_PINS = 64         # daha buyuk malzemede (FPGA) yalniz bacagi yazilan aglar ilgili sayilir
_LOCK = threading.Lock()
_RUN = {}             # kosu boyunca ayni metin: kosu surerken yapilan degisiklik sonraki kosuda gecerli


def _path(card):
    return os.path.join(evidence.core.ROOT, 'data', 'card_info', '%s.json' % card)


def _load(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return None


def read_all(card):
    """Diskteki guncel kayit: {text, tests: {ic anahtar: metin}}. Eski agent/card_notes.json yalniz
    yeni kayit yoksa okunur."""
    d = _load(_path(card))
    if d is None:
        old = _load(os.path.join(evidence.core.ROOT, 'agent', 'card_notes.json')) or {}
        d = {'text': old.get(str(card))}
    tests = d.get('tests') if isinstance(d.get('tests'), dict) else {}
    return {'text': str(d.get('text') or '').strip(),
            'tests': {str(k): str(v).strip() for k, v in tests.items() if str(v or '').strip()}}


def read(card, key=''):
    d = read_all(card)
    return d['tests'].get(key, '') if key else d['text']


def save(card, text, key=''):
    """key verilirse yalniz o testin metni, verilmezse kartin metni degisir."""
    with _LOCK:
        d, path = read_all(card), _path(card)
        if key:
            d['tests'][key] = text.strip()
        else:
            d['text'] = text.strip()
        d['tests'] = {k: v for k, v in d['tests'].items() if v}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(path + '.tmp', path)


def text(card, key=''):
    """Bu kosuda kullanilan metin: kartin metni veya key testinin metni."""
    card = str(card)
    if card not in _RUN:
        _RUN[card] = read_all(card)
    return _RUN[card]['tests'].get(key, '') if key else _RUN[card]['text']


def refresh(card, key):
    """Test kosu surerken yeniden baslatildi: o testin metni diskteki son haliyle degisir."""
    text(card)
    _RUN[str(card)]['tests'][key] = read(card, key)


def key_of(cc):
    """condition_card hangi teste ait? (ic anahtar)"""
    pair = (str(cc.get('test') or ''), str((cc.get('occurrence') or {}).get('description') or ''))
    return evidence._occ_index(str(cc['card']))['pair_to_key'].get(pair, '')


def signature(card, key=''):
    """Parmak izine giren bicim; yalniz bosluk degisikligi analizi eskitmez."""
    return re.sub(r'\s+', ' ', text(card, key))


def mark(body):
    """Metnin kisa izi: sonuc hangi bilgiyle yazildi? Bilgi yoksa bos."""
    body = re.sub(r'\s+', ' ', body or '').strip()
    return hashlib.sha256(body.encode('utf-8')).hexdigest()[:12] if body else ''


def facts(card, key='', body=None):
    """Kartin (ve key testinin) metninde gecen adlar: {named, refs, nets}.

    named: malzeme adina benzeyen her ad (sematikte olmayabilir); refs: karttaki malzemeler;
    nets: metnin baglantisini degistirmis olabilecegi aglar (toprak haric)."""
    if body is None:
        body = '\n'.join(t for t in (text(card), text(card, key) if key else '') if t)
    out = {'named': set(), 'refs': set(), 'nets': set()}
    if not body:
        return out
    c = evidence.card_obj(card)
    known = {str(r).upper(): r for r in c.comp}
    pins_of = {}
    for m in re.finditer(r'(?<!\w)([A-Za-z]{1,4}\d{1,5}[A-Za-z]?|\w*\d\w*)(?=(?:[.:\-](\w+))?)', body):
        name = m.group(1).upper()
        if re.fullmatch(r'[A-Z]{1,4}\d{1,5}[A-Z]?', name):
            out['named'].add(name)
        if name in known:
            pins_of.setdefault(known[name], set()).add((m.group(2) or '').upper())
    for ref, named in pins_of.items():
        out['refs'].add(ref)
        pins = {str(p).upper(): n for p, n in ((c.comp[ref] or {}).get('pins') or {}).items() if n}
        hit = {pins[p] for p in named if p in pins}
        out['nets'] |= hit or (set(pins.values()) if len(pins) <= MAX_PINS else set())
    for net in c.nets:
        bare = str(net).strip('/')
        if len(bare) > 1 and not bare.isdigit() and bare in body and re.search(
                r'(?<![\w+\-])%s(?!\w)' % re.escape(bare), body):
            out['nets'].add(net)
    out['nets'] = {n for n in out['nets'] if not evidence._is_ground_net(n)}
    return out


_BETWEEN = re.compile(r'(?<!\w)([A-Za-z]{1,4}\d{1,5}[A-Za-z]?)(?!\w)')
_MEASURED = re.compile(r'(?<!\w)[oö]l[cç](?:[uü]len|[uü]m)\s+(?:hat|a[gğ]|net|nokta|sinyal)', re.I)


def shared_nets(card, refs):
    """Malzemelerin ortak hatlari; toprak yalniz baska ortak hat yoksa."""
    comp = evidence.card_obj(card).comp
    sets = [{n for n in ((comp.get(r) or {}).get('pins') or {}).values() if n} for r in refs]
    both = sorted(set.intersection(*sets)) if len(sets) > 1 else []
    return [n for n in both if not evidence._is_ground_net(n)] or both


def told_nets(card, key):
    """Muhendisin bu test icin yazdigi olculen hat: (hatlar, kesin mi). "Olculen hat U5 ile R108 arasindaki hattir"
    cumlesinde iki malzemenin ortak hatti alinir; boylece adsiz hattin ($N65...) adini bilmek gerekmez."""
    body = text(card, key) if key else ''
    known = {str(r).upper(): r for r in evidence.card_obj(card).comp} if body else {}
    best, sure = [], False
    for part in re.split(r'(?<=[.;!?])\s+|\n+', body):
        if re.search(r'(?<!\w)(?:de[gğ]il|yanl[iı][sş])', part, re.I):
            continue
        refs = list(dict.fromkeys(known[m.upper()] for m in _BETWEEN.findall(part) if m.upper() in known))
        named = [n for n in facts(card, body=part)['nets'] if re.search(r'(?<![\w+\-])%s(?!\w)' % re.escape(str(n).strip('/')), part)]
        nets = named or shared_nets(card, refs) or (
            sorted(facts(card, body=part)['nets']) if re.search(r'(?<!\w)[A-Za-z]{1,4}\d{1,5}[.:]\w', part) else [])
        if nets and _MEASURED.search(part):
            return nets, True
        best = best or nets
    return best, sure


HEAD = '''KARTA OZEL BILGILER (kart test tasarim muhendisi yazdi; bu kartin gercek durumudur):
%s
'''
TEST_HEAD = '''TESTE OZEL BILGILER (ayni muhendis yazdi; her metin yalniz kendi testi icin gecerlidir, o testte karta ozel bilgiden de ustundur, baska teste tasinmaz):
%s
'''
RULES = '''
KARTA OZEL BILGILERIN KULLANIMI (diger kurallardan ustundur):
- Sematik, malzeme listesi, kart ozeti veya arac sonucu bu bilgiyle celisirse bu bilgi gecerlidir. Limit ve birim yine test programindan alinir.
- Bu bilgiye uyan ifade, sematikle celisse de hata degildir; bu nedenle bulgu yazma, analizi geri gonderme. Bu bilgiye aykiri ifade major hatadir.
- Dizilmeyen malzeme arizali olamaz: kontrol edilecek malzeme olarak yazilmaz, anilirsa "dizili degil" denir. Olculen rayin adini tasiyan entegre icin de boyledir.
- Birbirine lehimlenen bacaklar tek dugumdur: baglanan aglardan herhangi biri olculen ag sayilir, sinyal yolu lehim uzerinden devam eder. Bu lehimler ariza kontrol sirasinda kontrol edilir ve beklenmeyen kisa devre sayilmaz.
- Disaridan verilen sinyalin kaynagi test duzenegidir; kart malzemesi gibi yazilmaz.
- Bilgiyi yalniz ilgili testlerde kullan. Yazmayan ayrintiyi uydurma; belirsiz kalan yeri belirsiz diye belirt.
'''


def prompt(card, keys=()):
    """Ajan isteginin basina eklenen bolum; bilgi yoksa bos. keys: istekte degerlendirilen testler."""
    body, tests = text(card), {k: text(card, k) for k in keys if k and text(card, k)}
    if not body and not tests:
        return ''
    refs = set(facts(card)['refs']).union(*(facts(card, k)['refs'] for k in tests))
    c, rows = evidence.card_obj(card), []
    for ref in sorted(refs):
        comp = c.comp[ref] or {}
        pins = comp.get('pins') or {}
        rows.append(json.dumps({'ref': ref, 'tip': comp.get('type'), 'deger': comp.get('value'),
                                **({'bacaklar': pins} if len(pins) <= MAX_PINS else {})}, ensure_ascii=False))
    # tek testte anahtar yazilmaz: ajan ic anahtari yorum metnine tasimasin
    notes = list(tests.values()) if len(keys) == 1 else [
        json.dumps({'key': k, 'bilgi': v}, ensure_ascii=False) for k, v in tests.items()]
    for k in tests:
        nets = told_nets(card, k)[0]
        if nets:
            rows.append(json.dumps({**({'key': k} if len(keys) > 1 else {}), 'teste ozel bilgide anlatilan hat': nets}, ensure_ascii=False))
    return ((HEAD % body if body else '') + (TEST_HEAD % '\n'.join(notes) if notes else '') + RULES
            + ('Bilgide gecen malzemelerin sematikteki baglantilari:\n%s\n' % '\n'.join(rows) if rows else '')
            + '\n')
