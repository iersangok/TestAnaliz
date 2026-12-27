# -*- coding: utf-8 -*-
"""Karta Ozel Bilgiler: test tasarim muhendisinin analizden once yazdigi serbest metin.

Sematikte gorunmeyen gercekleri tasir (dizilmeyen malzeme, disaridan verilen sinyal, yerine lehim).
Butun ajanlara ayni metinle verilir ve sematikten ustundur. Metin yoksa hicbir girdi degismez.
Gizli kart bilgisi icerebilir: data/card_info/ git'e eklenmez.
"""
import json
import os
import re

import evidence

MAX_CHARS = 8000
MAX_PINS = 64         # daha buyuk malzemede (FPGA) yalniz bacagi yazilan aglar ilgili sayilir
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


def read(card):
    """Diskteki guncel metin. Eski agent/card_notes.json yalniz yeni kayit yoksa okunur."""
    d = _load(_path(card))
    if d is None:
        old = _load(os.path.join(evidence.core.ROOT, 'agent', 'card_notes.json')) or {}
        d = {'text': old.get(str(card))}
    return str(d.get('text') or '').strip()


def save(card, text):
    path = _path(card)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump({'text': text.strip()}, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def text(card):
    """Bu kosuda kullanilan metin."""
    card = str(card)
    if card not in _RUN:
        _RUN[card] = read(card)
    return _RUN[card]


def signature(card):
    """Parmak izine giren bicim; yalniz bosluk degisikligi analizi eskitmez."""
    return re.sub(r'\s+', ' ', text(card))


def facts(card, body=None):
    """Metinde gecen adlar: {named, refs, nets}.

    named: malzeme adina benzeyen her ad (sematikte olmayabilir); refs: karttaki malzemeler;
    nets: metnin baglantisini degistirmis olabilecegi aglar (toprak haric)."""
    body = text(card) if body is None else body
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


RULES = '''KARTA OZEL BILGILER (kart test tasarim muhendisi yazdi; bu kartin gercek durumudur):
%s

KARTA OZEL BILGILERIN KULLANIMI (diger kurallardan ustundur):
- Sematik, malzeme listesi, kart ozeti veya arac sonucu bu bilgiyle celisirse bu bilgi gecerlidir. Limit ve birim yine test programindan alinir.
- Bu bilgiye uyan ifade, sematikle celisse de hata degildir; bu nedenle bulgu yazma, analizi geri gonderme. Bu bilgiye aykiri ifade major hatadir.
- Dizilmeyen malzeme arizali olamaz: kontrol edilecek malzeme olarak yazilmaz, anilirsa "dizili degil" denir. Olculen rayin adini tasiyan entegre icin de boyledir.
- Birbirine lehimlenen bacaklar tek dugumdur: baglanan aglardan herhangi biri olculen ag sayilir, sinyal yolu lehim uzerinden devam eder. Bu lehimler ariza kontrol sirasinda kontrol edilir ve beklenmeyen kisa devre sayilmaz.
- Disaridan verilen sinyalin kaynagi test duzenegidir; kart malzemesi gibi yazilmaz.
- Bilgiyi yalniz ilgili testlerde kullan. Yazmayan ayrintiyi uydurma; belirsiz kalan yeri belirsiz diye belirt.
'''


def prompt(card):
    """Ajan isteginin basina eklenen bolum; bilgi yoksa bos."""
    body = text(card)
    if not body:
        return ''
    c, rows = evidence.card_obj(card), []
    for ref in sorted(facts(card)['refs']):
        comp = c.comp[ref] or {}
        pins = comp.get('pins') or {}
        rows.append(json.dumps({'ref': ref, 'tip': comp.get('type'), 'deger': comp.get('value'),
                                **({'bacaklar': pins} if len(pins) <= MAX_PINS else {})}, ensure_ascii=False))
    return RULES % body + ('Bilgide gecen malzemelerin sematikteki baglantilari:\n%s\n' % '\n'.join(rows)
                           if rows else '') + '\n'
