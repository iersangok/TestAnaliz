# -*- coding: utf-8 -*-
"""Yeni kart dosyalarinin icerik denetimi. Dosya adina bakilmaz: tur, kart numarasi ve iki dosyanin
ayni karta ait olup olmadigi icerikten anlasilir."""
import json
import re

import evidence

TITLES = {'schematic': 'Şematik analiz', 'testseq': 'Test akışı'}
NEEDS = {'schematic': 'components', 'testseq': 'steps'}
READ_ERRORS = (KeyError, TypeError, AttributeError, ValueError, IndexError)
DATE = re.compile(r'20\d\d(0[1-9]|1[0-2])([0-2]\d|3[01])$')
_TMP = '?denetim'       # gecerli bir kart numarasi olamaz


def _tests(an, full):
    """Dosyalari analizin kullandigi okuyucudan gecirir; test sayisini dondurur. Kilit cagirandadir."""
    caches = (evidence._CARDS, evidence._OCC_INDEX, evidence._INFER_CACHE, evidence._EXEC_RANK)
    try:
        evidence._CARDS[_TMP] = evidence.core.AnCard(_TMP, an, full)
        evidence.execution_order_keys(_TMP)
        return len(evidence.occurrence_specs(_TMP))
    finally:
        for c in caches:
            for k in [k for k in c if k == _TMP or (isinstance(k, tuple) and k[0] == _TMP)]:
                c.pop(k, None)


def _check_one(kind, obj):
    """(hata, ozet, uyarilar)"""
    title, rows = TITLES[kind], obj.get(NEEDS[kind]) if isinstance(obj, dict) else None
    if not isinstance(rows, list) or not rows:
        other = 'testseq' if kind == 'schematic' else 'schematic'
        if isinstance(obj, dict) and isinstance(obj.get(NEEDS[other]), list):
            return ('İçeriği %s dosyasına ait. %s dosyasını seçin.' % (
                {'testseq': 'test akışı', 'schematic': 'şematik analiz'}[other], title), '', [])
        return ('İçeriği %s dosyasına benzemiyor: "%s" listesi yok veya boş.' % (
            {'schematic': 'şematik analiz', 'testseq': 'test akışı'}[kind], NEEDS[kind]), '', [])
    try:
        tests = _tests(obj, {}) if kind == 'schematic' else _tests({}, obj)
        if kind == 'testseq':
            if not tests:
                return 'Test akışında numaralı test yok.', '', []
            n = obj.get('step_count')
            warn = ['Test akışı eksik olabilir: dosyada %d adım yazıyor, %d adım var.' % (n, len(rows))
                    ] if isinstance(n, int) and n > len(rows) else []
            return '', '%d test, %d adım' % (tests, len(rows)), warn
        refs = sum(bool(c.get('refdes')) for c in rows)
        nets = {p.get('net') for c in rows for p in c.get('pins') or []} - {None, ''}
        meta = obj.get('meta') or {}
        warn = []
        if meta.get('complete') is False:
            warn.append('Şematik analiz tamamlanmamış görünüyor: %s / %s blok hazır.' % (
                meta.get('blocks_ok', '?'), meta.get('blocks_total', '?')))
    except READ_ERRORS as e:
        return '%s dosyasının yapısı okunamadı (%s: %s).' % (title, type(e).__name__, str(e)[:80]), '', []
    if not refs:
        return 'Malzemelerin referans adları (refdes) yok.', '', []
    if not nets:
        return 'Malzemelerin bacak bağlantıları (net) yok.', '', []
    return '', '%d malzeme, %d hat' % (refs, len(nets)), warn


def _norm(s):
    return re.sub(r'[\W_]+', '', str(s)).lower()


def _stem(path):
    return re.sub(r'\.\w{1,5}$', '', re.split(r'[\\/]', str(path or ''))[-1])


def _numbers(names):
    """En az 5 haneli sayilar; tarihe benzeyenler sona kalir."""
    found = list(dict.fromkeys(n for s in names for n in re.findall(r'\d{5,}', s)))
    return sorted(found, key=lambda n: bool(DATE.match(n)))


def _names(kind, obj):
    if kind == 'schematic':         # kart adini sematik analiz uygulamasi yazar
        meta = obj.get('meta') or {}
        out = [str(meta.get('board_name') or ''),
               re.sub(r'^netlist_', '', _stem(meta.get('netlist_file')), flags=re.I)]
    else:
        g = obj.get('file_globals')
        g = g if isinstance(g, dict) else {}
        out = [_stem(obj.get('source_file')), _stem(g.get('Seq')), _stem(g.get('ModelFile'))]
    return [s for s in out if s]


def card_number(files):
    """(kart no, iki dosyada da ayni mi, celisen numaralar)"""
    names = {k: _names(k, o) for k, o in files.items()}
    sch, seq = names.get('schematic', []), names.get('testseq', [])
    num_sch, num_seq = _numbers(sch), _numbers(seq)
    both = [n for n in num_sch if n in num_seq]
    if both:
        return both[0], True, []
    for name in sch:                # rakam disinda ayrac iceren kart adlari: 8001-1234
        if len(_norm(name)) >= 4 and any(_norm(name) in _norm(s) for s in seq):
            return _tidy(name), True, []
    if num_sch and num_seq:
        return num_sch[0], False, [num_sch[0], num_seq[0]]
    return (num_sch + num_seq + [_tidy(s) for s in sch] + [''])[0], False, []


def _tidy(name):
    return re.sub(r'[^\w.\-]+', '_', name).strip('._')[:100]


def _related(sch, seq):
    """Test akisinda bu sematigin hat veya malzeme adlarindan en az biri geciyor mu?"""
    words = set(re.findall(r'\w+', json.dumps(seq['steps'], ensure_ascii=False).upper()))
    own = {str(c.get('refdes') or '').upper() for c in sch['components']}
    own |= {str(p.get('net') or '').upper().strip('/') for c in sch['components'] for p in c.get('pins') or []}
    return any(len(w) > 1 and w in words for w in own - {'GND', 'GROUND', 'AGND', 'DGND', 'PWR_RTN'})


def check(files):
    """files: {'schematic': obj, 'testseq': obj} (biri eksik olabilir)."""
    out, good, warn = {}, {}, []
    for kind, obj in files.items():
        err, info, w = _check_one(kind, obj)
        out[kind] = {'error': err, 'info': info}
        warn += w
        if not err:
            good[kind] = obj
    card, same, conflict = card_number(good)
    if conflict:
        warn.append('İki dosyanın içindeki kart numaraları farklı: şematik analizde %s, test akışında %s.'
                    % tuple(conflict))
    elif len(good) == 2 and not same and not _related(good['schematic'], good['testseq']):
        warn.append('Test akışında bu şematikteki hiçbir hat veya malzeme adı geçmiyor. '
                    'Aynı karta ait olduklarını kontrol edin.')
    return {'files': out, 'card': card, 'same': same, 'warnings': warn}
