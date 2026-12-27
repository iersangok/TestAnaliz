# -*- coding: utf-8 -*-
"""Deterministik kanit cikarici (akilsiz).

Bu modul yalniz veri okur ve yapisal kanit uretir; yorum yazmaz.
AI worker'lar bu kaniti kullanarak Q1-Q6 yazar.
"""
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'docs', 'analysis'))
import _analiz_core as core  # noqa: E402

_CARDS = {}
_UNIT_MAP = {
    'milliampere': 'mA', 'milliamp': 'mA', 'ma': 'mA',
    'ampere': 'A', 'amp': 'A', 'a': 'A',
    'volt': 'V', 'v': 'V', 'millivolt': 'mV', 'mv': 'mV', 'kilovolt': 'kV',
    'ohm': 'ohm', 'ohms': 'ohm', 'kohm': 'kohm', 'mohm': 'Mohm',
    'megohm': 'Mohm',
    'hz': 'Hz', 'khz': 'kHz', 'mhz': 'MHz', 'ghz': 'GHz',
    'second': 's', 'seconds': 's', 's': 's', 'ms': 'ms', 'us': 'us', 'ns': 'ns',
    'percent': '%', 'code': 'code', 'bit': 'bit', 'db': 'dB',
    'c': 'C', '°c': 'C', 'degc': 'C', 'celsius': 'C',
}


def card_obj(card):
    if card not in _CARDS:
        _CARDS[card] = core.AnCard(str(card))
    return _CARDS[card]


def full_steps(card):
    return (card_obj(card).full or {}).get('steps') or []


def _desc(s):
    return (s or {}).get('description') or ''


def _short(s, n):
    return re.sub(r'\s+', ' ', str(s or '')).strip()[:n]


def _ascii_up(s):
    t = (s or '').upper()
    for a, b in (('İ', 'I'), ('I', 'I'), ('Ç', 'C'), ('Ş', 'S'),
                 ('Ğ', 'G'), ('Ö', 'O'), ('Ü', 'U')):
        t = t.replace(a, b)
    return t


def _seq(s):
    return (s or {}).get('sekans_adi') or ''


def normalize_unit(tok):
    t = (tok or '').strip().lower().rstrip('.,;')
    return _UNIT_MAP.get(t, tok.strip() if tok else '')


def occurrences(card, test_id):
    return [s for s in full_steps(card) if str(s.get('step_id')) == str(test_id)]


def step_uid(step):
    s = step or {}
    return str(s.get('uid') or (s.get('ozellikler') or {}).get('Id') or '')


def _pair_sig(step):
    return (str((step or {}).get('step_id') or ''),
            str((step or {}).get('description') or ''))


_OCC_INDEX = {}


def _norm_ws(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _call_target_names(step):
    """Adimin cagirdigi alt-sekans adlari (module/calls_subsequence/subsequence)."""
    names = []
    m = (step or {}).get('module') or {}
    if isinstance(m.get('sekans'), str) and m['sekans'].strip():
        names.append(m['sekans'].strip())
    cs = (step or {}).get('calls_subsequence')
    if isinstance(cs, dict) and isinstance(cs.get('sekans'), str) and cs['sekans'].strip():
        names.append(cs['sekans'].strip())
    if isinstance((step or {}).get('subsequence'), str) and step['subsequence'].strip():
        names.append(step['subsequence'].strip())
    return names


def is_container_step(card, step):
    """Numarali grup/container/aggregate adimi mi? (is_group_header bayragina GUVENME)

    Kural: numarali adim, KENDI numarasi ya da KENDI adiyla ayni alt-sekansi
    cagiriyorsa (or. '10000. Acik Devre Testleri in <Current File>',
    '[0100000] ACIK DEVRE TESTLERI') container'dir. Enstruman yardimcisi
    ('Call MeasureResistance in DMM1.seq') veya farkli adli alt-sekans container degildir.
    Yeni export'larda is_group_header bayragi fazla genis olabildigi icin bu
    deterministik cagri-hedefi kurali esastir.
    """
    s = step or {}
    tid = str(s.get('step_id') or '')
    if not tid:
        return False
    desc = _norm_ws(s.get('description')).lower()
    for name in _call_target_names(s):
        nm = _norm_ws(name)
        m = re.match(r'^\[?(\d+)\]?[\.\s]+(.*)$', nm)
        if m:
            if m.group(1) == tid:
                return True
            if desc and _norm_ws(m.group(2)).lower() == desc:
                return True
        else:
            bare = re.sub(r'^\[?\d+\]?[\.\s]*', '', nm).strip().lower()
            if desc and bare == desc:
                return True
    ack = str(s.get('aciklama_metni') or '')
    if 'Current File' in ack:
        m = re.search(r'Call\s+\[?(\d+)\]?[\.\s]+(.*?)\s+in\s+', ack)
        if m:
            if m.group(1) == tid:
                return True
            if desc and _norm_ws(m.group(2)).lower() == desc:
                return True
    return False


def _occ_index(card):
    """Occurrence dizini: (step_id, description) cifti -> ic anahtar.

    Kural: ayni step_id + harfi harfine ayni description = TEK occurrence (ilk
    gecen kullanilir). Step_id veya description'dan en ufak fark = AYRI occurrence.
    Ic anahtar: o step_id'nin ilk cifti bare step_id, sonraki farkli ciftler
    step_id__<description-hash>. uid yalniz ic ayristirmada kullanilabilir; anahtar
    disa/ajana gosterilmez.
    """
    card = str(card)
    if card in _OCC_INDEX:
        return _OCC_INDEX[card]
    pair_to_key = {}
    key_to_step = {}
    sid_pairs = {}
    for s in full_steps(card):
        if not (s.get('is_numbered') and s.get('step_id')):
            continue
        sid = str(s.get('step_id'))
        desc = str(s.get('description') or '')
        pair = (sid, desc)
        if pair in pair_to_key:
            continue
        pairs = sid_pairs.setdefault(sid, [])
        if not pairs:
            key = sid
        else:
            h = hashlib.sha1(desc.encode('utf-8')).hexdigest()[:10]
            key = '%s__%s' % (sid, h)
            n = 2
            while key in key_to_step:
                key = '%s__%s%d' % (sid, h, n)
                n += 1
        pairs.append(pair)
        pair_to_key[pair] = key
        key_to_step[key] = s
    idx = {'pair_to_key': pair_to_key, 'key_to_step': key_to_step,
           'sid_pairs': sid_pairs}
    _OCC_INDEX[card] = idx
    return idx


def occurrence_key(card, step):
    """Ic occurrence anahtari; operatore/ajana gosterilmez."""
    idx = _occ_index(card)
    pair = _pair_sig(step)
    key = idx['pair_to_key'].get(pair)
    if key is not None:
        return key
    return pair[0] or ''


def occurrence_keys_by_step(card, step_id):
    idx = _occ_index(card)
    return [idx['pair_to_key'][p] for p in idx['sid_pairs'].get(str(step_id), [])]


def _first_pair_occ(card, step):
    key = occurrence_key(card, step)
    return _occ_index(card)['key_to_step'].get(key, step)


def occurrence_specs(card, include_headers=False, include_info=True):
    """Tum benzersiz numarali occurrence'lar (akis sirasi).

    Ayni (step_id, description) cifti ilk occurrence'da tekillestirilir; farkli
    description ayni step_id olsa bile ayri occurrence'tir. Container tespiti
    cagri hedefine bakar (is_container_step).
    """
    idx = _occ_index(card)
    out, seen = [], set()
    for s in full_steps(card):
        if not (s.get('is_numbered') and s.get('step_id')):
            continue
        cont = is_container_step(card, s)
        if not include_headers and cont:
            continue
        if not include_info and s.get('tip') in ('MessagePopup', 'CallExecutable'):
            continue
        key = occurrence_key(card, s)
        if key in seen:
            continue
        seen.add(key)
        first = idx['key_to_step'].get(key, s)
        out.append({
            'key': key, 'test': str(s.get('step_id')), 'uid': step_uid(first),
            'sequence': _seq(first), 'order': first.get('order'),
            'description': _desc(first), 'is_container': bool(cont),
        })
    return out


def find_occurrence(card, key):
    idx = _occ_index(card)
    k = str(key or '')
    if k in idx['key_to_step']:
        return idx['key_to_step'][k]
    return None


def pick_occurrence(card, test_id, occurrence=None):
    occ = occurrences(card, test_id)
    if not occ:
        return None, []
    idx = _occ_index(card)
    if occurrence is None:
        keys = occurrence_keys_by_step(card, test_id)
        if keys and keys[0] in idx['key_to_step']:
            return idx['key_to_step'][keys[0]], occ
        return occ[0], occ
    if isinstance(occurrence, int):
        return (occ[occurrence] if occurrence < len(occ) else occ[0]), occ
    o = str(occurrence)
    if o in idx['key_to_step']:
        st = idx['key_to_step'][o]
        if str(st.get('step_id')) == str(test_id):
            return st, occ
    for s in occ:
        if o == step_uid(s):
            return _first_pair_occ(card, s), occ
    ol = o.lower()
    for s in occ:
        if ol in (_seq(s) + ' ' + _desc(s)).lower():
            return _first_pair_occ(card, s), occ
    if o.isdigit():
        i = int(o)
        if i < len(occ):
            return _first_pair_occ(card, occ[i]), occ
    return _first_pair_occ(card, occ[0]), occ


def _num(s):
    try:
        return float(str(s).replace(',', '.'))
    except Exception:
        return None


def _parse_aciklama(text):
    """'Numeric Limit Test, 4.500 <= x <= 4.785, volt, Call ...' -> facts.

    Sembolik limitler (or. PS_Ref[0]*0.98, Locals.*, Parameters.*) sayisal degil;
    expr olarak korunur, uydurma sayi turetilmez.
    """
    if not text or 'Numeric Limit Test' not in text:
        return None
    body = text.split('Numeric Limit Test', 1)[1]
    parts = [p.strip() for p in body.split(',')]
    expr = parts[1] if len(parts) > 1 else ''
    unit_word = ''
    for p in parts[1:]:
        cand = p.strip().lower()
        if cand in _UNIT_MAP:
            unit_word = p.strip()
            break
    symbolic = bool(
        re.search(r'\b(?:Locals|Parameters|StationGlobals)\s*[\.\[]', expr) or
        re.search(r'\b[A-Za-z_]\w*\s*\[', expr))
    nums = [float(x) for x in re.findall(r'-?\d+(?:\.\d+)?', expr)]
    if symbolic:
        unit = normalize_unit(unit_word)
        return {'mode': 'band', 'lo': None, 'hi': None, 'unit': unit,
                'expr': expr, 'source': 'aciklama_metni', 'symbolic': True}
    if not nums:
        return None
    mode = 'band' if len(nums) >= 2 else (
        'max' if '<=' in expr else ('min' if '>=' in expr else 'eq'))
    return {
        'mode': mode,
        'lo': nums[0] if len(nums) >= 2 else (nums[0] if mode in ('min', 'eq') else None),
        'hi': nums[1] if len(nums) >= 2 else (nums[0] if mode in ('max', 'eq') else None),
        'unit': normalize_unit(unit_word),
        'expr': expr,
        'source': 'aciklama_metni',
        'symbolic': False,
    }


def _facts_from_olcumler(lim):
    """Multiple Numeric Limit Test 'olcumler' -> facts (authoritative)."""
    olc = [o for o in (lim.get('olcumler') or []) if isinstance(o, dict)]
    if not olc:
        return None
    if len(olc) == 1:
        o = olc[0]
        lo, hi = o.get('alt_sinir'), o.get('ust_sinir')
        comp = (o.get('karsilastirma') or 'EQ').upper()
        kos = o.get('kosullar') or []
        unit = normalize_unit(o.get('birim') or lim.get('birim') or '')
        if comp == 'EQ' or any(k.get('operator') == '==' for k in kos):
            v = lo if lo is not None else (kos[0].get('value') if kos else None)
            return {'mode': 'eq', 'lo': v, 'hi': v, 'unit': unit,
                    'expr': '== %s' % v, 'source': 'olcumler', 'symbolic': False}
        if lo is not None and hi is not None:
            return {'mode': 'band', 'lo': lo, 'hi': hi, 'unit': unit,
                    'expr': '%s <= x <= %s' % (lo, hi), 'source': 'olcumler', 'symbolic': False}
        if hi is not None:
            return {'mode': 'max', 'lo': None, 'hi': hi, 'unit': unit,
                    'expr': '<= %s' % hi, 'source': 'olcumler', 'symbolic': False}
        if lo is not None:
            return {'mode': 'min', 'lo': lo, 'hi': None, 'unit': unit,
                    'expr': '>= %s' % lo, 'source': 'olcumler', 'symbolic': False}
        return None
    parts = []
    for o in olc:
        comp = (o.get('karsilastirma') or 'EQ').upper()
        lo = o.get('alt_sinir')
        kos = o.get('kosullar') or []
        v = lo if lo is not None else (kos[0].get('value') if kos else None)
        parts.append('%s %s %s' % (o.get('ad') or 'M', '==' if comp == 'EQ' else comp, v))
    unit = normalize_unit(lim.get('birim') or '')
    return {'mode': 'multi', 'lo': None, 'hi': None, 'unit': unit,
            'expr': '; '.join(parts), 'source': 'olcumler', 'symbolic': False}


def parse_limit(step, numeric=None):
    """Oncelik: olcumler (Multiple) > numerik adim aciklamasi > limit alanlari."""
    num = numeric or step or {}
    lim = num.get('limit') or {}
    olcf = _facts_from_olcumler(lim)
    if olcf:
        olcf['limit_field'] = {'lo': lim.get('alt_sinir'), 'hi': lim.get('ust_sinir'),
                               'unit': lim.get('birim')}
        olcf['conflict'] = False
        return olcf
    facts = _parse_aciklama(num.get('aciklama_metni'))
    lim_lo, lim_hi = lim.get('alt_sinir'), lim.get('ust_sinir')
    conflict = False
    if facts:
        if facts.get('symbolic'):
            if lim_lo is not None or lim_hi is not None:
                conflict = True
            facts['limit_field'] = {'lo': lim_lo, 'hi': lim_hi, 'unit': lim.get('birim')}
            facts['conflict'] = conflict
            return facts
        if lim_lo is not None and facts.get('lo') is not None and abs(float(lim_lo) - facts['lo']) > 1e-9:
            conflict = True
        if lim_hi is not None and facts.get('hi') is not None and abs(float(lim_hi) - facts['hi']) > 1e-9:
            conflict = True
        facts['limit_field'] = {'lo': lim_lo, 'hi': lim_hi, 'unit': lim.get('birim')}
        facts['conflict'] = conflict
        if not facts.get('unit'):
            seqs = ((num.get('module') or {}).get('sekans') or '').lower()
            if 'resistance' in seqs:
                facts['unit'] = 'ohm'
            elif 'voltage' in seqs:
                facts['unit'] = 'V'
            elif 'current' in seqs:
                facts['unit'] = 'A'
            elif 'frequency' in seqs:
                facts['unit'] = 'Hz'
        return facts
    if lim_lo is None and lim_hi is None:
        return {'mode': 'none', 'lo': None, 'hi': None, 'unit': '', 'expr': '',
                'source': 'yok', 'conflict': False}
    mode = 'band' if (lim_lo is not None and lim_hi is not None) else (
        'min' if lim_lo is not None else 'max')
    unit = lim.get('birim') or ''
    if not unit:
        seq = ((num.get('module') or {}).get('sekans') or '').lower()
        if 'voltage' in seq:
            unit = 'V'
        elif 'resistance' in seq:
            unit = 'ohm'
        elif 'current' in seq:
            unit = 'A'
    return {'mode': mode, 'lo': lim_lo, 'hi': lim_hi, 'unit': unit,
            'expr': '', 'source': 'limit', 'conflict': False}


def fmt_num(v):
    if v is None:
        return ''
    try:
        f = float(v)
        if s_is_int := (abs(f - round(f)) < 1e-9):
            return str(int(round(f)))
        return ('%.6f' % f).rstrip('0').rstrip('.')
    except Exception:
        return str(v)


def limit_text(facts):
    mode, lo, hi, u = facts.get('mode'), facts.get('lo'), facts.get('hi'), facts.get('unit') or ''
    if facts.get('symbolic') and facts.get('expr'):
        return '%s %s' % (facts.get('expr'), u)
    if mode == 'multi':
        return facts.get('expr') or ''
    if mode == 'band':
        return '%s - %s %s' % (fmt_num(lo), fmt_num(hi), u)
    if mode == 'max':
        return '<= %s %s' % (fmt_num(hi), u)
    if mode == 'min':
        return '>= %s %s' % (fmt_num(lo), u)
    if mode == 'eq':
        return '= %s %s' % (fmt_num(lo), u)
    return ''


def numeric_sibling(card, step):
    """PassFail sarmalayici ise ayni sekansdaki numerik olcum adimini bul."""
    if step is None:
        return None
    lim = step.get('limit') or {}
    if lim.get('alt_sinir') is not None or lim.get('ust_sinir') is not None:
        return step
    seq = _seq(step)
    same = [s for s in full_steps(card) if _seq(s) == seq]
    base = re.sub(r'\s+', ' ', _desc(step)).strip().lower()
    candidates = []
    for s in same:
        if s.get('tip') != 'NumericLimitTest':
            continue
        if (s.get('order') or 0) > (step.get('order') or 0):
            continue
        sd = re.sub(r'\s+', ' ', _desc(s)).strip().lower()
        score = 0
        if sd == base:
            score += 10
        elif base and (base in sd or sd in base):
            score += 6
        score += max(0, 5 - abs((step.get('order') or 0) - (s.get('order') or 0)))
        candidates.append((score, s))
    if candidates:
        candidates.sort(key=lambda x: (-x[0], -(x[1].get('order') or 0)))
        if candidates[0][0] >= 6:
            return candidates[0][1]
    return step


def mode_of(test, step, seq):
    d = _ascii_up(_desc(step))
    s = _ascii_up(seq)
    ack = _ascii_up((step.get('aciklama_metni') or '') if step else '')
    if 'LED' in d:
        return 'led'
    if re.search(r'(?:^|[_\s])HV(?:[_\s]|$)', d + ' ' + s) or 'YUKSEK GERILIM' in d:
        return 'hv'
    if 'PWR_MON' in d:
        return 'monitor'
    if 'VOLTAJ' in d and 'MONITOR' in d:
        return 'monitor'
    if 'AKIM' in d:
        return 'current'
    if 'ACILMA' in d:
        return 'threshold_sweep'
    if 'GURULTU' in d:
        return 'noise'
    if 'FREKANS' in d:
        return 'freq'
    # Olcum tipi (enstruman fiili) baskin: 'Kisa Devre Testi' DC gerilim olcebilir.
    if 'MEASURE DC VOLTAGE' in ack or 'MEASURE AC VOLTAGE' in ack:
        return 'voltage'
    if 'MEASURE RESISTANCE' in ack:
        return 'unpowered_resistance'
    if 'MEASURE FREQUENCY' in ack:
        return 'freq'
    if any(k in d for k in ('ACIK DEVRE', 'KISA DEVRE', 'DIRENC')):
        return 'unpowered_resistance'
    if 'GERILIM' in d:
        return 'voltage'
    if 'VOLTAJ' in d and 'ADC' not in d:
        return 'voltage'
    # 'Read Output in PSx.seq' hem gerilim hem akim okumasi icin kullanilir;
    # aciklamasi gerilim/voltaj olanlar yukarida yakalandigi icin burada akim kalir.
    if 'READ OUTPUT' in ack:
        return 'current'
    if any(k in d for k in ('RISE', 'FALL', 'PEAK', 'ADC')):
        return 'timing_adc'
    if 'SICAKLIK' in d or 'TMP' in d:
        return 'temp'
    return 'other'


# Test adindaki sinyal adini sema net adina baglayan genel ipuclari.
_NET_HINTS = [
    ('PWR_3V3', '/3V3'), ('PWR_5V', '/5V'), ('PWR_12V', '/12V'),
    ('PWR_MON', '/PWR_MON'), ('VREF_IN', '/VREF_IN'),
    ('VREF_2V5', '/VREF_2V5'), ('PWR_GOOD', '/PWR_GOOD'),
]


_NET_RE_CACHE = {}
_NET_ALIAS_CACHE = {}
_INFER_CACHE = {}


def _net_re(bare):
    r = _NET_RE_CACHE.get(bare)
    if r is None:
        r = re.compile(r'(?<![A-Z0-9_])' + re.escape(bare) + r'(?![A-Z0-9_])')
        _NET_RE_CACHE[bare] = r
    return r


def _net_aliases(bare):
    # Ray adi esdegerleri: +12V <-> 12V, P12V <-> 12V, 3V3 <-> 3.3V
    a = _NET_ALIAS_CACHE.get(bare)
    if a is not None:
        return a
    out = [bare]
    cur = [bare]
    if bare.startswith('+'):
        cur.append(bare[1:])
    if re.match(r'^P[0-9]', bare):
        cur.append(bare[1:])
    for c in list(cur):
        m = re.fullmatch(r'([0-9]+)V([0-9]+)', c)
        if m:
            cur.append('%s.%sV' % (m.group(1), m.group(2)))
        m = re.fullmatch(r'([0-9]+)[.]([0-9]+)V', c)
        if m:
            cur.append('%sV%s' % (m.group(1), m.group(2)))
    for c in cur:
        if c and c not in out:
            out.append(c)
    _NET_ALIAS_CACHE[bare] = out
    return out


def infer_nets(card, step, seq):
    ck = (str(card), step_uid(step) or '%s|%s|%s' % (_seq(step), step.get('order'), _desc(step)))
    if ck in _INFER_CACHE:
        return list(_INFER_CACHE[ck])
    c = card_obj(card)
    text = ('%s %s' % (_desc(step), seq)).upper()
    nets = []
    for key, net in _NET_HINTS:
        if key in text and net in c.nets and net not in nets:
            nets.append(net)
    for net in c.nets:
        bare = net.strip('/').upper()
        if not bare or net in nets:
            continue
        if any(_net_re(a).search(text) for a in _net_aliases(bare)):
            nets.append(net)
    out = nets[:6]
    _INFER_CACHE[ck] = list(out)
    return out


_TP_DESC_RE = re.compile(r'(?<![A-Za-z0-9_.])(T\d{2,5})(?![A-Za-z0-9])')


def _is_test_point(c, ref):
    """Tek pinli ve rol/tip olarak test noktası olan ref'i doğrula.

    Tip etiketi tek başına yetmez: eski analyzedschems'te test noktaları yanlışlıkla
    'Transformer' olarak etiketlenmişti; pin sayısı + rol metni esas alınır.
    """
    comp = c.comp.get(ref) or {}
    pins = [n for n in (comp.get('pins') or {}).values() if n]
    if len(pins) != 1:
        return False
    t = (comp.get('type') or '').lower().replace(' ', '')
    role = (comp.get('role') or '').lower()
    if 'testpoint' in t or 'test point' in t:
        return True
    if 'test' in role and ('nokta' in role or 'probe' in role):
        return True
    if 'ölçüm' in role or 'olcum' in role or 'measurement' in role:
        return True
    return False


def _is_ground_net(net):
    bare = str(net or '').strip('/').upper()
    return bare in ('GND', 'GROUND', 'AGND', 'SGND', 'PGND', 'DGND', 'PWR_RTN')


def _producer_refs(c, net, max_hops=3, limit=40):
    """TP düğümünden seri/pull-up dirençler üzerinden üst-kaynak aktif elemanlara yürü."""
    refs, visited = set(), {net}
    frontier = [net]
    for _ in range(max_hops):
        nxt = []
        for n in frontier:
            members = c.nets.get(n) or []
            if len(members) > 60:
                continue
            for ref, pin in members:
                comp = c.comp.get(ref) or {}
                pins = [x for x in (comp.get('pins') or {}).values() if x]
                typ = (comp.get('type') or '').lower()
                role = (comp.get('role') or '').lower()
                val = str(comp.get('value') or '').strip().lower()
                passive = (len(pins) == 2 and (
                    'resistor' in typ or 'ferrite' in typ or 'inductor' in typ or
                    'jumper' in typ or 'fuse' in typ or val in ('0', '0r', '0.0')))
                if passive:
                    other = pins[0] if pins[1] == n else pins[1]
                    refs.add(str(ref))
                    if (other and other not in visited and not _is_ground_net(other)
                            and other not in (c.rails or {})):
                        visited.add(other)
                        nxt.append(other)
                    continue
                active = any(k in typ for k in (
                    'comparator', 'regulator', 'transistor', 'fet', 'logic', 'ic',
                    'driver', 'monitor', 'analog', 'microcontroller')) or any(
                    k in role for k in ('comparator', 'regulator', 'monitor',
                                        'sürücü', 'surucu', 'anahtar', 'switch'))
                if active:
                    refs.add(str(ref))
                if len(refs) >= limit:
                    return sorted(refs)
        frontier = nxt
        if not frontier:
            break
    return sorted(refs)


def test_point_context(card, step):
    """Açıklamadaki T#### ref'lerini test noktası pin netine ve besleyen elemana çöz."""
    c = card_obj(card)
    out, seen = [], set()
    for ref in _TP_DESC_RE.findall(_desc(step)):
        if ref in seen:
            continue
        if not _is_test_point(c, ref):
            continue
        comp = c.comp.get(ref) or {}
        nets = [n for n in (comp.get('pins') or {}).values() if n]
        if len(nets) != 1:
            continue
        net = nets[0]
        series = []
        for r2, pin2 in (c.nets.get(net) or []):
            if str(r2) == ref:
                continue
            c2 = c.comp.get(r2) or {}
            pnets = [n for n in (c2.get('pins') or {}).values() if n]
            other = ''
            if len(pnets) == 2:
                other = pnets[0] if pnets[1] == net else pnets[1]
            series.append({
                'ref': str(r2), 'pin': str(pin2),
                'type': c2.get('type') or '', 'value': c2.get('value') or '',
                'other_net': other,
                'role': (c2.get('role') or '')[:180],
            })
        out.append({'ref': ref, 'net': net, 'series': series,
                    'producer_refs': _producer_refs(c, net)})
        seen.add(ref)
    return out


_ALIASES = None


def _aliases():
    global _ALIASES
    if _ALIASES is None:
        try:
            p = os.path.join(ROOT, 'agent', 'net_aliases.json')
            with open(p, encoding='utf-8') as f:
                _ALIASES = json.load(f) or {}
        except Exception:
            _ALIASES = {}
    return _ALIASES


def component_context(card, ref):
    """Ref -> tip/deger/rol/blok/pin-net/komsular (ajan araci get_component)."""
    c = card_obj(card)
    key = str(ref or '').strip()
    if key not in c.comp:
        up = key.upper()
        cands = [r for r in (c.comp or {}) if str(r).upper() == up]
        if len(cands) == 1:
            key = cands[0]
        else:
            return {'error': 'malzeme bulunamadi', 'ref': ref,
                    'candidates': sorted(cands)[:10]}
    comp = c.comp.get(key) or {}
    pins = dict(comp.get('pins') or {})
    nets = sorted({n for n in pins.values() if n})
    block_id = comp.get('block') or ''
    block = (c.blocks or {}).get(block_id) or {}
    neighbors = []
    for n in nets:
        for r2, _p2 in (c.nets.get(n) or []):
            r2 = str(r2)
            if r2 != key and r2 not in neighbors:
                neighbors.append(r2)
    return {
        'ref': key,
        'type': comp.get('type') or '',
        'value': comp.get('value') or '',
        'role': (comp.get('role') or '')[:600],
        'block_id': block_id,
        'block_name': block.get('name') or '',
        'block_function': (block.get('function') or '')[:900],
        'block_component_count': len(block.get('components') or []),
        'block_components': (block.get('components') or [])[:40],
        'pins': pins,
        'nets': nets,
        'neighbor_refs': neighbors[:40],
        'test_point': _is_test_point(c, key),
        'populated': comp.get('pop'),
        'dnp_note': comp.get('dnp_note') or '',
        'mpn': comp.get('mpn') or '',
    }


def resolve_net_name(card, label):
    """Etiket -> gercek net adi (tam/bassiz/harf-duyarsiz + kart alias)."""
    c = card_obj(card)
    raw = str(label or '').strip()
    if not raw:
        return None, []
    if raw in c.nets:
        return raw, [raw]
    cands = []
    for x in (('/' + raw.lstrip('/')), raw.lstrip('/')):
        if x in c.nets and x not in cands:
            cands.append(x)
    if cands:
        return cands[0], cands
    bare = raw.strip('/').upper()
    exact = [n for n in c.nets if n.strip('/').upper() == bare]
    if len(exact) == 1:
        return exact[0], exact
    amap = (_aliases().get(str(card)) or {})
    target = amap.get(raw.upper()) or amap.get(bare)
    if target and target in c.nets:
        return target, [target]
    toks = [t for t in re.split(r'[^A-Za-z0-9]+', bare) if len(t) >= 3]
    scored = []
    if toks:
        for n in c.nets:
            nb = n.strip('/').upper()
            score = sum(1 for t in toks if t in nb)
            if score:
                scored.append((score, n))
        scored.sort(key=lambda x: (-x[0], len(x[1])))
    out = [n for _s, n in scored[:10]]
    if scored and scored[0][0] >= max(1, len(toks)):
        return scored[0][1], out
    return None, out


def intent_of(step, facts, seq):
    """Testin olcum niyeti: tanimli kisa devre mi, kisa devre yok mu, acik devre mi."""
    d = _ascii_up(_desc(step))
    s = _ascii_up(seq or '')
    if 'ACIK DEVRE' in d:
        return 'verify_open'
    if 'SUREKLILIK' in d or 'SUREKLILIK' in s:
        return 'verify_continuity'
    if 'KISA DEVRE' in d or ('KISA DEVRE' in s and ('HAT' in d or ' -- ' in d)):
        unit = _ascii_up(facts.get('unit') or '').lower()
        lo = facts.get('lo')
        if unit in ('ohm', 'kohm', 'mohm') and lo is not None and lo >= 100:
            return 'verify_no_short'
        if 'ROLE' in d or 'RELE' in d or 'RELAY' in d:
            return 'verify_short_path'
        return 'verify_continuity'
    return 'measure'


def _comp_row(c, ref, pin=None):
    comp = c.comp.get(ref) or {}
    return {
        'ref': ref, 'pin': pin, 'type': comp.get('type') or '',
        'value': comp.get('value') or '', 'block': comp.get('block') or '',
        'pop': comp.get('pop', True),
        'role': (comp.get('role') or '')[:220],
        'dnp': comp.get('dnp_note') or '',
    }


def _priority(row):
    t = (row.get('type') or '').lower()
    r = (row.get('role') or '').lower()
    if 'connector' in t:
        return 0
    if any(k in t for k in ('regulator', 'transistor', 'fet', 'diode', 'inductor', 'ferrite')):
        return 1
    if any(k in r for k in ('regülatör', 'regulator', 'anahtar', 'switch', 'pwrgd', 'enable', 'gate')):
        return 1
    if 'resistor' in t:
        return 2
    if 'capacitor' in t:
        return 4
    return 3


def net_context(card, net, limit=90):
    c = card_obj(card)
    members = c.nets.get(net) or []
    rows = []
    seen = set()
    for ref, pin in members:
        if (ref, pin) in seen:
            continue
        seen.add((ref, pin))
        rows.append(_comp_row(c, ref, pin))
    caps = [r for r in rows if 'capacitor' in (r.get('type') or '').lower()]
    rows.sort(key=_priority)
    rows = rows[:limit]
    return {
        'net': net,
        'count': len(members),
        'caps': len(caps),
        'members': rows,
        'cap_refs': [r['ref'] for r in caps[:24]],
    }


def related_context(card, net, limit=40):
    c = card_obj(card)
    out = []
    seen = set()

    def _pri(rp):
        comp = c.comp.get(rp[0]) or {}
        t = (comp.get('type') or '').lower()
        role = (comp.get('role') or '').lower()
        if any(k in t for k in ('regulator', 'transistor', 'fet', 'connector')):
            return 0
        if any(k in role for k in ('regülatör', 'anahtar', 'switch', 'pwrgd',
                                    'monitor', 'supervisor', 'comparator')):
            return 0
        if any(k in t for k in ('resistor', 'inductor', 'ferrite', 'resistorarray')):
            return 1
        if 'capacitor' in t:
            return 3
        return 2

    members = sorted(list(c.nets.get(net) or []), key=_pri)
    for ref, pin in members:
        comp = c.comp.get(ref) or {}
        t = (comp.get('type') or '').lower()
        role = (comp.get('role') or '').lower()
        pins = comp.get('pins') or {}
        monitor = any(k in role for k in ('monitor', 'supervisor', 'comparator',
                                           'pwr_mon', 'pwrgd', 'voltage supervisor',
                                           'izleyici', 'denetleyici'))
        if any(k in t for k in ('regulator', 'transistor', 'fet')) or monitor or any(
                k in role for k in ('regülatör', 'anahtar', 'switch', 'pwrgd', 'gate')):
            for p, n in pins.items():
                if n and n != net and (ref, p, n) not in seen:
                    seen.add((ref, p, n))
                    out.append({'ref': ref, 'pin': p, 'net': n,
                                'type': comp.get('type') or '',
                                'role': (comp.get('role') or '')[:180]})
        if any(k in t for k in ('resistor', 'inductor', 'ferrite', 'resistorarray')):
            nets = [n for n in pins.values() if n]
            if len(nets) == 2 and net in nets:
                other = nets[0] if nets[1] == net else nets[1]
                for r2, p2 in (c.nets.get(other) or [])[:10]:
                    comp2 = c.comp.get(r2) or {}
                    t2 = (comp2.get('type') or '').lower()
                    role2 = (comp2.get('role') or '').lower()
                    active2 = any(k in t2 for k in ('regulator', 'transistor', 'fet')) or any(
                        k in role2 for k in ('regülatör', 'anahtar', 'switch', 'pwrgd',
                                             'monitor', 'supervisor', 'comparator'))
                    if active2:
                        for p3, n3 in (comp2.get('pins') or {}).items():
                            if n3 and n3 != other and (r2, p3, n3) not in seen:
                                seen.add((r2, p3, n3))
                                out.append({'ref': r2, 'pin': p3, 'net': n3,
                                            'type': comp2.get('type') or '',
                                            'role': (comp2.get('role') or '')[:180]})
                    elif (r2, p2, other) not in seen:
                        seen.add((r2, p2, other))
                        out.append({'ref': r2, 'pin': p2, 'net': other,
                                    'type': comp2.get('type') or '',
                                    'role': (comp2.get('role') or '')[:160]})
        if len(out) >= limit:
            break
    return out[:limit]


def related_nets(card, nets):
    c = card_obj(card)
    rel = set()
    for net in nets:
        for r in related_context(card, net, limit=60):
            n = r.get('net')
            if n and n != 'GROUND' and n != net and (n in c.rails or n in c.ptree):
                rel.add(n)
    return rel


_GENERIC_TOKENS = {'VCC', 'VEE', 'GND', 'GROUND', 'PWR', 'CONN', 'ADJ', 'BIAS', 'IN', 'OUT'}


def rail_namesake_refs(card, nets):
    """Rayin adini tasiyan aktif entegreler (or. /VREF_2V5 -> VREF_2V5U1)."""
    c = card_obj(card)
    out = set()
    for net in nets or []:
        bare = (net or '').strip('/')
        toks = [t for t in re.split(r'[^A-Za-z0-9]+', bare) if len(t) >= 4]
        for tok in toks:
            up = tok.upper()
            if up in _GENERIC_TOKENS:
                continue
            for ref, comp in (c.comp or {}).items():
                if up in str(ref).upper() and (comp.get('category') == 'ic'):
                    out.add(str(ref))
    return out


def measurement_nets(card, step, seq, nets):
    """threshold_sweep icin komsu/kardes testlerin isaret ettigi olcum netlerini ekle."""
    c = card_obj(card)
    extra = []
    texts = [seq or '']
    try:
        flow = test_flow_context(card, step)
        for key in ('numbered_before', 'numbered_after'):
            for row in flow.get(key) or []:
                texts.append(row.get('description') or '')
    except Exception:
        pass
    blob = ' '.join(texts).upper()
    for net in c.nets:
        if net in nets or net == 'GROUND':
            continue
        bare = net.strip('/').upper()
        if not bare or bare in _GENERIC_TOKENS:
            continue
        if re.search(r'(?<![A-Z0-9_])' + re.escape(bare) + r'(?![A-Z0-9_])', blob):
            extra.append(net)
    return extra



def power_context(card, nets):
    c = card_obj(card)
    out = []
    targets = list(nets)
    for rn in sorted(related_nets(card, nets)):
        if rn not in targets:
            targets.append(rn)
    for net in targets:
        pt = c.ptree.get(net)
        rail = c.rails.get(net)
        loads = []
        try:
            loads = c.rail_loads(net)[:20]
        except Exception:
            loads = []
        out.append({
            'rail': net,
            'primary': net in nets,
            'power_tree': pt,
            'verified_rail': ({k: rail.get(k) for k in ('type', 'nominal_voltage', 'ic_count', 'warning')}
                              if rail else None),
            'loads': loads,
            'related': related_context(card, net),
            'context': net_context(card, net, limit=(70 if net in nets else 40)),
        })
    return out


def _uid_map(card):
    m = {}
    for s in full_steps(card):
        o = s.get('ozellikler') or {}
        for k in (o.get('Id'), s.get('uid')):
            if k:
                m[k] = s
    return m


_TOP_ORDER = ['1000', '2000', '3000', '4000', '5000', '6000', '7000', '8000',
              '9000', '10000', '110000', '120000', '130000']


def top_group_of(card, step):
    seq = _seq(step)
    m = re.match(r'^(\d+)\.', seq)
    if m:
        n = m.group(1)
        if n in ('1100', '1200'):
            return '1000'
        if n in ('4100', '4200', '4300', '4400', '4500', '4600', '4700', '4800'):
            return '4000'
        return n
    for s in full_steps(card):
        cs = s.get('calls_subsequence') or {}
        if cs.get('sekans') == seq and s.get('step_id'):
            return str(s.get('step_id'))
    return ''


def run_rank(card, step):
    tg = top_group_of(card, step)
    try:
        base = int(tg)
    except Exception:
        base = 999999
    return (base, step.get('order') or 0)


_POWER_MODES = {'unpowered_resistance', 'current', 'voltage', 'monitor',
                'threshold_sweep', 'hv'}


def _resolve_precond(card, step):
    pc = ((step.get('ozellikler') or {}).get('PreCond') or '')
    uids = re.findall(r'ID#:[A-Za-z0-9+/=]+', pc)
    m = _uid_map(card)
    refs = []
    for u in uids:
        s = m.get(u)
        if s:
            refs.append({'uid': u, 'order': s.get('order'), 'test': s.get('step_id'),
                         'description': _desc(s), 'sequence': _seq(s)})
        else:
            refs.append({'uid': u, 'order': None, 'test': None,
                         'description': '??', 'sequence': ''})
    return {'expr': pc, 'refs': refs}


def flow_summary(card):
    steps = full_steps(card)
    seqs = {}
    for s in steps:
        seqs.setdefault(_seq(s), []).append(s)
    top = []
    for s in steps:
        if s.get('step_id') in ('1000', '1100', '1200', '2000', '3000', '4000',
                                '5000', '6000', '10000', '20000', '30000', '40000',
                                '50000', '70000', '80000', '90000', '100000',
                                '110000', '120000', '130000'):
            pc = _resolve_precond(card, s)
            top.append({'order': s.get('order'), 'test': s.get('step_id'),
                        'description': _desc(s), 'sequence': _seq(s),
                        'group': s.get('grup'), 'precond': pc})
    loops = []
    for s in steps:
        if s.get('tip') == 'NI_Flow_For':
            loops.append({'order': s.get('order'), 'sequence': _seq(s),
                          'expr': s.get('aciklama_metni') or _desc(s)})
    return {
        'sequences': [{'name': k, 'count': len(v),
                       'numbered': sorted([x.get('step_id') for x in v if x.get('step_id')],
                                          key=lambda z: str(z))}
                      for k, v in sorted(seqs.items(), key=lambda kv: min(
                          (x.get('order') or 0) for x in kv[1]))],
        'top_groups': top,
        'loops': loops,
    }


def test_flow_context(card, step):
    steps = full_steps(card)
    seq = _seq(step)
    tg = top_group_of(card, step)
    same = sorted([s for s in steps if _seq(s) == seq], key=lambda s: s.get('order') or 0)
    cur = run_rank(card, step)
    before = [s for s in same if run_rank(card, s) < cur]
    after = [s for s in same if run_rank(card, s) > cur]
    top_step = None
    for s in steps:
        if str(s.get('step_id')) == str(tg):
            if top_step is None or 'A-)' in _seq(s):
                top_step = s
    pre = _resolve_precond(card, top_step) if top_step else {'expr': '', 'refs': []}
    pre_seq = []
    for s in same:
        if (s.get('ozellikler') or {}).get('PreCond'):
            pre_seq.append({'order': s.get('order'), 'description': _desc(s),
                            'precond': _resolve_precond(card, s)})
    loops = [{'order': s.get('order'), 'expr': s.get('aciklama_metni') or _desc(s)}
             for s in same if s.get('tip') == 'NI_Flow_For']
    return {
        'sequence': seq,
        'top_group': tg,
        'numbered_before': [{'order': s.get('order'), 'test': s.get('step_id'),
                             'description': _desc(s), 'mode': mode_of(s.get('step_id'), s, seq)}
                            for s in before if s.get('step_id')],
        'numbered_after': [{'order': s.get('order'), 'test': s.get('step_id'),
                            'description': _desc(s), 'mode': mode_of(s.get('step_id'), s, seq)}
                           for s in after if s.get('step_id')],
        'preconditions': pre,
        'sequence_preconditions': pre_seq,
        'loops': loops,
    }


def prior_tests(card, test, step, nets, mode, limit=40):
    """Onceki testler; same_net (guclu) her zaman korunur, same_top (zayif) en sonda.

    Katmanli oncelik: precondition > same_net > same_related > same_seq > same_top.
    Occurrence'lar uid/(sequence,order) ile ayrilir; ayni step_id'nin farkli
    occurrence'lari tekilleştirilmez. Q6/Q5 kaniti ayni netteki onceki testleri
    budamamali.
    """
    steps = full_steps(card)
    seen = set()
    seq = _seq(step)
    cur = run_rank(card, step)
    tg = top_group_of(card, step)
    rel = related_nets(card, nets)
    cur_uid = step_uid(step)
    tiers = {1: [], 2: [], 3: [], 4: []}
    for s in steps:
        sid = s.get('step_id')
        if not sid:
            continue
        if cur_uid and step_uid(s) == cur_uid:
            continue
        if not cur_uid and _seq(s) == seq and s.get('order') == step.get('order'):
            continue
        if run_rank(card, s) >= cur:
            continue
        n2 = infer_nets(card, s, _seq(s))
        m2 = mode_of(sid, s, _seq(s))
        same_net = bool(set(nets) & set(n2))
        same_seq = _seq(s) == seq
        same_top = top_group_of(card, s) == tg
        same_related = bool(set(n2) & rel)
        if not (same_net or same_seq or same_top or same_related):
            continue
        key = (str(sid), _desc(s))
        if key in seen:
            continue
        seen.add(key)
        try:
            _lt = limit_text(parse_limit(s))
        except Exception:
            _lt = ''
        row = {'test': sid, 'order': s.get('order'), 'sequence': _seq(s),
               'top_group': top_group_of(card, s), 'description': _desc(s),
               'action': _short(str(s.get('aciklama_metni') or ''), 160),
               'is_container': bool(is_container_step(card, s)),
               'mode': m2, 'nets': n2, 'same_net': same_net,
               'same_sequence': same_seq, 'related_net': same_related,
               'precondition': False, 'limit_text': _lt}
        if same_net:
            tiers[1].append(row)
        elif same_related:
            tiers[2].append(row)
        elif same_seq:
            tiers[3].append(row)
        else:
            tiers[4].append(row)
    # ust grup onkosullari her zaman en basta
    pre_rows = []
    top_step = None
    for s in steps:
        if str(s.get('step_id')) == str(tg):
            if top_step is None or 'A-)' in _seq(s):
                top_step = s
    if top_step:
        pre = _resolve_precond(card, top_step)
        for ref in pre.get('refs') or []:
            tid = ref.get('test')
            if tid:
                pref = {'test': tid, 'order': ref.get('order'),
                        'sequence': ref.get('sequence'),
                        'top_group': str(tid), 'description': ref.get('description'),
                        'mode': 'group', 'nets': [], 'same_net': False,
                        'same_sequence': False, 'related_net': False,
                        'precondition': True}
                pkey = pref['sequence'] + '|' + str(pref['order']) + '|' + str(tid)
                if pkey not in seen:
                    seen.add(pkey)
                    pre_rows.append(pref)
    tier1 = sorted(tiers[1], key=lambda x: (-(x.get('order') or 0), str(x.get('test'))))
    rest = []
    for tier in (2, 3, 4):
        rest.extend(sorted(tiers[tier], key=lambda x: (
            -(x.get('order') or 0), str(x.get('test')))))
    out = list(pre_rows) + tier1
    for row in rest:
        if limit and len(out) >= limit:
            break
        out.append(row)
    return out if not limit else out[:max(int(limit), len(pre_rows) + len(tier1))]


def instrument_of(card, step, numeric):
    num = numeric or step or {}
    mod = num.get('module') or {}
    seq = mod.get('sekans') or ''
    f = mod.get('dosya_yolu') or ''
    ch = None
    for p in (mod.get('parametreler') or []):
        if p.get('ad') in ('channel', 'channelNumber', 'channelName'):
            ch = p.get('deger')
    text = ('%s %s %s' % (seq, f, _desc(step))).lower()
    if 'ps2' in text or 'read output' in text:
        dev = 'PS2 güç kaynağı'
    elif 'osc' in text or 'osil' in text:
        dev = 'osiloskop'
    elif 'dmm' in text or 'measure' in text or 'ölç' in text:
        dev = 'sayısal multimetre (DMM_MUX)'
    elif 'dio' in text:
        dev = 'DIO'
    else:
        dev = 'istasyon ölçüm zinciri'
    return {'device': dev, 'sequence': seq, 'file': f, 'channel': ch}


def setup_cleanup(card, step):
    seq = _seq(step)
    group = step.get('grup') or ''
    rows = []
    for s in full_steps(card):
        if _seq(s) != seq:
            continue
        if s.get('grup') in ('Setup', 'Cleanup') or (s.get('grup') or '') != group:
            if _desc(s):
                rows.append({'order': s.get('order'), 'group': s.get('grup'),
                             'description': _desc(s),
                             'action': _short(s.get('aciklama_metni'), 140)})
    return rows[:40]


def sequence_prior(card, step, limit=80):
    """Ayni sekansin tum onceki numarali adimlari (step_id tekillestirilmeden)."""
    seq = _seq(step)
    cur_order = step.get('order') or 0
    out = []
    for s in full_steps(card):
        if _seq(s) != seq or not s.get('step_id'):
            continue
        if (s.get('order') or 0) >= cur_order:
            continue
        try:
            _lt = limit_text(parse_limit(s))
        except Exception:
            _lt = ''
        out.append({
            'order': s.get('order'), 'test': str(s.get('step_id')),
            'description': _desc(s),
            'mode': mode_of(s.get('step_id'), s, seq),
            'limit_text': _lt,
            'action': _short(s.get('aciklama_metni'), 120),
            'same_step_id_repeat': str(s.get('step_id')) == str(step.get('step_id')),
        })
    return out[-max(1, int(limit)):]


def _state_action_kind(step):
    text = (_desc(step) + ' ' + str(step.get('aciklama_metni') or '')).lower()
    if re.search(r'(fpga|yazılım|yazilim|program|firmware|software).*'
                 r'(yükle|yukle|sil|configure|config|güncelle|guncelle)', text) or \
       re.search(r'(yazılım|yazilim)\s+(yükleme|silme|güncelleme|guncelleme)', text) or \
       ('yazılım' in text and ('yüklen' in text or 'silin' in text)):
        return 'firmware_load_delete'
    if 'configure' in text or 'konfigüre' in text or 'yapılandır' in text:
        return 'configure'
    if 'led' in text and any(k in text for k in ('kontrol', 'söndür', 'sondur', 'yak', 'yan')):
        return 'led_control'
    if re.search(r'\b(ps2|rly|röle|role)\b', text):
        return 'power_relay'
    return ''


_EXEC_RANK = {}


def _step_call_target(step, seqset):
    for name in _call_target_names(step):
        if name in seqset:
            return name
    ack = str((step or {}).get('aciklama_metni') or '')
    m = re.search(r'\bCall\s+(.+?)\s+in\b', ack)
    if m:
        t = m.group(1).strip()
        if t in seqset:
            return t
    return None


def _exec_rank_map(card):
    """Ic-ice sekans cagri grafigine gore ilk-yurutme sirasi (step id -> rank)."""
    card = str(card)
    if card in _EXEC_RANK:
        return _EXEC_RANK[card]
    steps = full_steps(card)
    by_seq, seqset = {}, set()
    for s in steps:
        sq = _seq(s)
        if sq:
            seqset.add(sq)
            by_seq.setdefault(sq, []).append(s)
    called = set()
    for s in steps:
        tgt = _step_call_target(s, seqset)
        if tgt:
            called.add(tgt)
    roots = [q for q in by_seq if q not in called]

    def _minorder(q):
        return min([(x.get('order') or 0) for x in by_seq.get(q, [])] or [0])

    roots.sort(key=lambda q: (0 if q == 'MainSequence' else 1, _minorder(q)))
    ranks, seen_seq = {}, set()
    counter = [0]

    def visit(q):
        if q in seen_seq:
            return
        seen_seq.add(q)
        for s in sorted(by_seq.get(q, []), key=lambda x: x.get('order') or 0):
            if id(s) not in ranks:
                ranks[id(s)] = counter[0]
                counter[0] += 1
            tgt = _step_call_target(s, seqset)
            if tgt and tgt != q:
                visit(tgt)

    for r in roots:
        visit(r)
    for q in by_seq:
        visit(q)
    _EXEC_RANK[card] = ranks
    return ranks


def is_state_sensitive(step, mode=None):
    """LED/yazilim/configure gibi durum degistiren baglama duyarli test mi?"""
    s = step or {}
    desc = _ascii_up(_desc(s))
    m = mode or mode_of(s.get('step_id'), s, _seq(s))
    if m == 'led':
        return True
    if re.search(r'LED|YAZILIM|YUKLE|YÜKLE|SIL|SİL|CONFIGURE|KONFIG|PROGRAM|'
                 r'FIRMWARE|SOFTWARE|GUNCELLE|GÜNCELLE', desc):
        return True
    return _state_action_kind(s) in ('firmware_load_delete', 'led_control', 'configure')


def state_actions(card, step, limit=60):
    """Durum degistiren adimlar (yazilim yukleme/silme, configure, LED, guc/role).

    Gercek ic-ice sekans yurutme sirasina gore `relation`: before/after. Boylece
    LED testi gibi baglama duyarli testler, yazilim yukleme/silme gibi ust seviye
    durumu (onceki ERASE ve sonraki LOAD dahil) gorur.
    """
    ranks = _exec_rank_map(card)
    cur_rank = ranks.get(id(step))
    if cur_rank is None:
        return []
    rows = []
    for s in full_steps(card):
        if id(s) == id(step):
            continue
        kind = _state_action_kind(s)
        if not kind:
            continue
        r = ranks.get(id(s))
        if r is None or r == cur_rank:
            continue
        rows.append({'step_id': s.get('step_id'), 'order': s.get('order'),
                     'sequence': _seq(s), 'description': _desc(s),
                     'kind': kind, 'action': _short(s.get('aciklama_metni'), 160),
                     'relation': 'before' if r < cur_rank else 'after',
                     '_rank': r})

    def _dedup(seq_rows):
        seen, out = set(), []
        for x in seq_rows:
            k = (x.get('order'), x.get('description'), x.get('kind'), x.get('relation'))
            if k in seen:
                continue
            seen.add(k)
            out.append(x)
        return out

    special = _dedup([r for r in rows if r.get('kind') != 'power_relay'])
    # Ilk 40 ozel (yazilim/config/LED) + son/ilk guc-role satirlari; kronolojik sirala.
    special = special[-max(40, 1):]
    p_before = _dedup([r for r in rows if r.get('kind') == 'power_relay'
                       and r.get('relation') == 'before'])[-10:]
    p_after = _dedup([r for r in rows if r.get('kind') == 'power_relay'
                      and r.get('relation') == 'after'])[:5]
    merged = {id(x): x for x in special + p_before + p_after}
    out = sorted(merged.values(), key=lambda x: x.get('_rank', 0))
    for x in out:
        x.pop('_rank', None)
    return out[:max(1, int(limit))]


_NEG_MARKERS = ('yapilmaz', 'yapılmaz', 'olculmez', 'ölçülmez', 'degildir',
                'değildir', 'degil', 'değil', 'aranmaz', 'kontrol edilmez',
                'degerlendirilmez', 'değerlendirilmez', 'beklenmez',
                'soz konusu degil', 'söz konusu değil', 'dahil degil',
                'dahil değil', 'kapsamaz', 'gerekmez', 'yer almaz',
                'bulunmaz', 'yapilmamalidir', 'yapılmamalıdır', 'yoktur',
                'yok', 'degildir.',
                'gecme', 'geçme', 'gecmeyin', 'geçmeyin', 'gecilmez', 'geçilmez',
                'onermeyin', 'önermeyin', 'onerilmez', 'önerilmez',
                'yapmayin', 'yapmayın', 'kacin', 'kaçın', 'kacinilir', 'kaçınılır',
                'dokunma', 'dokunmayin', 'dokunmayın', 'kullanma', 'kullanmayin',
                'kullanmayın', 'sakinca', 'sakınca', 'olmamali', 'olmamalı',
                'kapsami disinda', 'kapsamı dışında', 'kapsam disi', 'kapsam dışı',
                'kapsami disi', 'kapsamı dışı', 'disindadir', 'dışındadır')

# Emir kipindeki olumsuzluklar ("enerjili olcum yapma") kelime siniriyla aranir;
# aksi halde 'yapma' -> 'yapmak' gibi olumlu kelimeleri de yanlislikla eler.
_IMPERATIVE_NEG_RE = re.compile(
    r'(?<![a-z0-9])(?:yapma|olcme|onerme|kullanma|dokunma|bakma|kurma|ayarlama'
    r'|kontrol etme)(?![a-z0-9])')


def forbidden_hits(text, terms):
    """Bir yasak terimin yalnizca OLUMLU baglamda gecmesini ihlal sayar.

    Negasyon iceren cumlede gecen terim (or. 'ripple ... yapilmaz') ihlal degildir.
    Cumle siniri '.' icin ondalik noktasi ('6.5') sinir sayilmaz.
    """
    def _fold(s):
        t = (s or '').lower()
        t = t.replace('\u2013', '-').replace('\u2014', '-')
        t = t.replace('\u0131', 'i')
        for a, b in (('\u015f', 's'), ('\u011f', 'g'), ('\u00fc', 'u'),
                     ('\u00f6', 'o'), ('\u00e7', 'c')):
            t = t.replace(a, b)
        return re.sub(r'\s+', ' ', t)

    bound = re.compile(r'[;\n:]|\.(?!\d)')
    t = _fold(text)
    hits = []
    for term in (terms or []):
        tn = _fold(term)
        if not tn:
            continue
        found_positive = False
        for m in re.finditer(re.escape(tn), t):
            start = 0
            for bm in bound.finditer(t, 0, m.start()):
                start = bm.end()
            mb = bound.search(t, m.end())
            end = mb.start() if mb else len(t)
            sentence = t[start:end]
            if any(neg in sentence for neg in _NEG_MARKERS) or \
                    _IMPERATIVE_NEG_RE.search(sentence):
                continue
            found_positive = True
            break
        if found_positive:
            hits.append(term)
    return hits


def forbidden_for(mode):
    m = mode or ''
    base = ['uydurma malzeme', 'testle alakasız öneri', 'ezber cümle']
    if m == 'unpowered_resistance':
        return base + ['ripple', 'dalgalanma', 'enable/PWRGD ölçümü', 'enerjili ölçüm']
    if m == 'monitor':
        return base + ['ripple', 'regülatör enable zinciri', 'güç rayı dalgalanması']
    if m == 'threshold_sweep':
        return base + ['kısa devre taraması', 'açık devre taraması', 'ripple']
    if m == 'current':
        return base + ['overvoltage kontrolü', 'ripple']
    if m == 'led':
        return base + ['ripple', 'regülatör enable']
    return base


def condition_card(card, test, occurrence=None):
    step, occ = pick_occurrence(card, test, occurrence)
    if step is None:
        return {'error': 'test bulunamadi', 'test': str(test)}
    numeric = numeric_sibling(card, step)
    facts = parse_limit(step, numeric)
    seq = _seq(step)
    mode = mode_of(test, step, seq)
    ds = str(((step.get('ayarlar') or {}).get('veri_kaynagi')) or '').upper()
    led_off = ('BUTTONSTATUS == 2' in ds) and ('LED' in _desc(step).upper())
    nets = infer_nets(card, step, seq)
    if not nets:
        # Ayni kartta ayni aciklamali kardes test varsa onun netlerini devral
        # (or. 'PS1 Gerilim Testi': 00300100 -> /PWR_IN,/PWR_RTN; 00830100 bos kalmasin).
        d0 = _ascii_up(_desc(step)).strip()
        if d0:
            for s2 in full_steps(card):
                if not (s2.get('is_numbered') and s2.get('step_id')):
                    continue
                if str(s2.get('step_id')) == str(test) and s2 is step:
                    continue
                if _ascii_up(_desc(s2)).strip() != d0:
                    continue
                n2 = infer_nets(card, s2, _seq(s2))
                if n2:
                    nets = list(n2)
                    break
    measured_extra = []
    tps = test_point_context(card, step)
    for t in tps:
        n = t.get('net')
        if n and n not in nets:
            nets.insert(0, n)
        if n and n not in measured_extra:
            measured_extra.append(n)
    if mode in ('threshold_sweep', 'monitor'):
        for n in measurement_nets(card, step, seq, nets):
            if n not in nets:
                nets.append(n)
                measured_extra.append(n)
    card_data = card_obj(card)
    key_refs = []
    probe = []
    # ray adini tasiyan aktif entegreler
    namesake = sorted(rail_namesake_refs(card, nets))
    for ref in namesake:
        if ref not in key_refs:
            key_refs.append(ref)
    # test adinda gecen ref'ler (or. 'U1 VREF_2V5 Cikis Testi') + bir hop komsulari
    desc_refs = [r for r in re.findall(
        r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])', _desc(step))
        if r in card_data.comp]
    for ref in desc_refs:
        if ref not in key_refs:
            key_refs.append(ref)
        try:
            for net, members in (card_data.nets or {}).items():
                if any(str(m[0]) == ref for m in members):
                    for m in members:
                        mr = str(m[0])
                        if mr not in key_refs:
                            key_refs.append(mr)
        except Exception:
            pass
    for net in nets:
        ctx = net_context(card, net, limit=60)
        for r in ctx['members']:
            if r['ref'] not in key_refs:
                key_refs.append(r['ref'])
            t = (r.get('type') or '').lower()
            role = (r.get('role') or '').lower()
            if 'connector' in t:
                probe.append('%s.%s' % (r['ref'], r['pin']))
            elif 'resistor' in t and any(k in role for k in ('tp', 'ölç', 'olc', 'seri', 'ölçüm')):
                probe.append('%s.%s' % (r['ref'], r['pin']))
        try:
            for tp in (card_data.tps(net) or []):
                ref = tp.get('refdes')
                if ref:
                    probe.append(str(ref))
                    if ref not in key_refs:
                        key_refs.append(str(ref))
        except Exception:
            pass
    # regulator/switch source pins
    for net in nets:
        for r in related_context(card, net, limit=20):
            if r['ref'] not in key_refs:
                key_refs.append(r['ref'])
            if any(k in (r.get('type') or '').lower() for k in ('regulator', 'transistor', 'fet')):
                probe.append('%s.%s' % (r['ref'], r['pin']))
    for t in tps:
        ref = t.get('ref')
        if ref and ref not in key_refs:
            key_refs.append(ref)
        if ref:
            probe.append('%s (%s)' % (ref, t.get('net')))
        for s in t.get('series') or []:
            r2 = s.get('ref')
            if r2 and r2 not in key_refs:
                key_refs.append(r2)
            if r2:
                probe.append('%s.%s' % (r2, s.get('pin')))
        for r2 in t.get('producer_refs') or []:
            if r2 and r2 not in key_refs:
                key_refs.append(r2)
    probe = list(dict.fromkeys(probe))[:14]
    power = power_context(card, nets)
    for p in power:
        src = (p.get('power_tree') or {}).get('source') or ''
        for ref in re.findall(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])', src):
            if ref in card_data.comp and ref not in key_refs:
                key_refs.append(ref)
    named = []
    for ref in re.findall(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])', _desc(step)):
        if ref not in card_data.comp or _is_test_point(card_data, ref):
            continue
        if any(x.get('ref') == ref for x in named):
            continue
        nc = component_context(card, ref)
        if not nc.get('error'):
            pins = nc.get('pins') or {}
            if len(pins) > 80:
                nc['pins'] = dict(list(pins.items())[:80])
                nc['pins_truncated'] = True
            named.append(nc)
    named = named[:6]
    cur_key = occurrence_key(card, step)
    occ_block = {
        'sequence': seq, 'order': step.get('order'), 'description': _desc(step),
        'aciklama': step.get('aciklama_metni'),
        'is_container': bool(is_container_step(card, step)),
        'distinct_occurrences': len(occurrence_keys_by_step(card, test)),
        'all': [{'sequence': _seq(s), 'order': s.get('order'), 'description': _desc(s),
                 'is_container': bool(is_container_step(card, s)),
                 'same_current': occurrence_key(card, s) == cur_key} for s in occ],
    }
    flow = test_flow_context(card, step)
    prior = prior_tests(card, test, step, nets, mode)
    state_acts = state_actions(card, step)
    setup = setup_cleanup(card, step)
    seq_prior = sequence_prior(card, step)
    context_pack = {
        'occurrence': {k: occ_block[k] for k in
                       ('sequence', 'order', 'description', 'is_container')},
        'sequence_prior': seq_prior,
        'preconditions': flow.get('preconditions'),
        'sequence_preconditions': flow.get('sequence_preconditions'),
        'setup_cleanup': setup,
        'state_actions': state_acts,
        'prior_tests': prior,
        'rules': [
            'step adi kimlik degildir; ayni step_id farkli sekans/ad ile ayri occurrence olabilir',
            'onceki testlerde gercekten ne yapildigi prior_tests/flow/state_actions alanlarindan okunur',
            'durum degistiren adimlar (yazilim yukleme/silme, configure, LED, guc/role) relation=before/after ile verilir',
            'uid ve ic occurrence anahtari yorum metnine yazilmaz',
        ],
    }
    return {
        'card': str(card),
        'test': str(test),
        'occurrence': occ_block,
        'mode': mode,
        'state_sensitive': is_state_sensitive(step, mode),
        'led_expected_off': led_off,
        'test_note': ('LED KONTROLÜ popup: Locals.buttonStatus == 2 ("YANMIYOR") secilir; '
                      'bu testte LED yanmiyorsa test GECER, yaniyorsa KALIR.'
                      if led_off else ''),
        'facts': {
            'limit_text': limit_text(facts),
            'unit': facts.get('unit'),
            'mode': facts.get('mode'),
            'lo': facts.get('lo'),
            'hi': facts.get('hi'),
            'source': facts.get('source'),
            'conflict': facts.get('conflict'),
            'limit_field': facts.get('limit_field'),
            'expr': facts.get('expr'),
            'symbolic': facts.get('symbolic'),
        },
        'execution_step': {'order': step.get('order'), 'tip': step.get('tip'),
                           'description': _desc(step), 'aciklama': step.get('aciklama_metni')},
        'numeric_step': ({'order': numeric.get('order'), 'tip': numeric.get('tip'),
                          'description': _desc(numeric), 'aciklama': numeric.get('aciklama_metni'),
                          'limit': numeric.get('limit')} if numeric else None),
        'instrument': instrument_of(card, step, numeric),
        'nets': nets,
        'measured_nets': measured_extra,
        'measured_node': (tps[0].get('net') if tps else None),
        'test_points': tps,
        'named_components': named,
        'intent': intent_of(step, facts, seq),
        'namesake_refs': namesake,
        'power': power,
        'flow': flow,
        'prior_tests': prior,
        'state_actions': state_acts,
        'setup_cleanup': setup,
        'context_pack': context_pack,
        'forbidden': forbidden_for(mode),
        'facts_key_refs': list(dict.fromkeys(key_refs))[:40],
        'facts_probe_points': probe,
        'card_known_refs': sorted((card_data.comp or {}).keys()),
        'card_blocks': [{'block_id': b.get('block_id'), 'name': b.get('name'),
                         'kind': b.get('kind'),
                         'function': (b.get('function') or '')[:400]}
                        for b in (card_data.blocks or {}).values()],
    }


def card_summary(card):
    c = card_obj(card)
    blocks = []
    for b in (c.blocks or {}).values():
        blocks.append({'block_id': b.get('block_id'), 'name': b.get('name'),
                       'kind': b.get('kind'),
                       'function': (b.get('function') or '')[:500],
                       'summary': (b.get('summary') or '')[:500]})
    pt = []
    for rail, e in (c.ptree or {}).items():
        pt.append({'rail': rail, 'source': e.get('source'),
                   'expected_voltage': e.get('expected_voltage'),
                   'tolerance': e.get('tolerance'),
                   'feeds_blocks': e.get('feeds_blocks')})
    key = []
    for ref, comp in (c.comp or {}).items():
        t = (comp.get('type') or '').lower()
        role = (comp.get('role') or '').lower()
        if any(k in t for k in ('regulator', 'transistor', 'fet')) or any(
                k in role for k in ('regülatör', 'anahtar', 'switch', 'pwrgd', 'gate')):
            key.append({'ref': ref, 'type': comp.get('type'),
                        'role': (comp.get('role') or '')[:260],
                        'block': comp.get('block'),
                        'pins': comp.get('pins')})
    return {
        'card': str(card),
        'blocks': blocks,
        'power_tree': pt,
        'key_power_components': key[:40],
        'flow': flow_summary(card),
        'rail_count': len(c.rails or {}),
        'component_count': len(c.comp or {}),
        'net_count': len(c.nets or {}),
    }
