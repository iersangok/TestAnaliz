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
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'docs', 'analysis'))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import _analiz_core as core  # noqa: E402
import limits  # noqa: E402
from limits import fmt_num, limit_text, normalize_unit  # noqa: E402,F401

_CARDS = {}
_CARD_LOCK = threading.Lock()
# Baglam bilgileri ayri ayri kapatilabilir (DEVICE_STATE=0, NEIGHBOR_TESTS=0); etkileri olculebilsin
OPTIONS = {'device_state': True, 'neighbors': True, 'block_full_text': False, 'final_via_block': True}
DEFAULTS = dict(OPTIONS)


def set_options(cfg):
    for k in OPTIONS:
        OPTIONS[k] = bool((cfg or {}).get(k, DEFAULTS[k]))



def card_obj(card):
    # Yurutme sirasi ve durum listesi adim nesnelerine bagli: es zamanli ilk yuklemede tek nesne kalmali
    if card not in _CARDS:
        with _CARD_LOCK:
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


def _facts_from_olcumler(lim):
    """Multiple Numeric Limit Test 'olcumler' -> facts (authoritative)."""
    rows = []
    for o in (lim.get('olcumler') or []):
        if isinstance(o, dict):
            f = limits.from_fields(dict(o, birim=o.get('birim') or lim.get('birim')))
            if f:
                rows.append((o.get('ad') or 'Olcum %d' % (len(rows) + 1), f))
    if not rows:
        return None
    if len(rows) == 1:
        f = rows[0][1]
        f.update(expr=limit_text(f), source='olcumler')
        return f
    units = {f['unit'] for _n, f in rows}
    return {'mode': 'multi', 'lo': None, 'hi': None,
            'unit': units.pop() if len(units) == 1 else '',
            'unit_note': next((f['unit_note'] for _n, f in rows if f['unit_note']), ''),
            'expr': '; '.join('%s: %s' % (n, limit_text(f)) for n, f in rows),
            'source': 'olcumler', 'symbolic': False}


def _unit_from_call(step):
    seq = str(((step or {}).get('module') or {}).get('sekans') or '').lower()
    for key, unit in (('resistance', 'ohm'), ('voltage', 'V'), ('current', 'A'),
                      ('frequency', 'Hz')):
        if key in seq:
            return unit
    return ''


def parse_limit(step, numeric=None):
    """Oncelik: olcumler (Multiple) > numerik adim aciklamasi > limit alanlari."""
    num = numeric or step or {}
    lim = num.get('limit') or {}
    raw = {'lo': lim.get('alt_sinir'), 'hi': lim.get('ust_sinir'), 'unit': lim.get('birim')}
    facts = _facts_from_olcumler(lim)
    if facts:
        facts.update(limit_field=raw, conflict=False)
        return facts
    field = limits.from_fields(lim)
    facts = limits.parse_text(num.get('aciklama_metni'), field)
    conflict = False
    if facts and field:
        if facts.get('symbolic'):
            conflict = True
        else:
            if not facts.get('unit'):
                facts.update(unit=field['unit'], unit_note=field['unit_note'])
            fu = field['unit'] or facts['unit']
            conflict = facts['mode'] != field['mode'] or fu != facts['unit'] or any(
                facts[k] is not None and field[k] is not None and
                not limits.same_number(float(facts[k]), float(field[k]))
                for k in ('lo', 'hi'))
    elif field:
        facts = dict(field, expr='', source='limit')
    elif not facts:
        return {'mode': 'none', 'lo': None, 'hi': None, 'unit': '', 'expr': '',
                'unit_note': '', 'source': 'yok', 'conflict': False}
    if not facts.get('unit'):
        facts['unit'] = _unit_from_call(num)
    facts.update(limit_field=raw, conflict=conflict)
    return facts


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
        if s.get('step_id') and str(s['step_id']) != str(step.get('step_id')):
            continue        # baska bir testin limiti bu testin limiti olamaz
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
    verb = ack.replace(' ', '')     # 'Measure DC Voltage' ve 'MeasureDCVoltage' aynidir
    if 'MEASUREDCVOLTAGE' in verb or 'MEASUREACVOLTAGE' in verb:
        return 'voltage'
    if 'MEASURERESISTANCE' in verb:
        return 'unpowered_resistance'
    if 'MEASUREFREQUENCY' in verb:
        return 'freq'
    if any(k in d for k in ('ACIK DEVRE', 'KISA DEVRE', 'DIRENC')):
        return 'unpowered_resistance'
    if 'GERILIM' in d:
        return 'voltage'
    if 'VOLTAJ' in d and 'ADC' not in d:
        return 'voltage'
    # 'Read Output in PSx.seq' hem gerilim hem akim okumasi icin kullanilir;
    # aciklamasi gerilim/voltaj olanlar yukarida yakalandigi icin burada akim kalir.
    if 'READOUTPUT' in verb:
        return 'current'
    if any(k in d for k in ('RISE', 'FALL', 'PEAK', 'ADC')):
        return 'timing_adc'
    if 'SICAKLIK' in d or 'TMP' in d:
        return 'temp'
    # Ad ve cagri tur soylemiyorsa limit birimi soyler.
    info = limits.unit_info(((step or {}).get('limit') or {}).get('birim')) or {}
    return {'V': 'voltage', 'A': 'current', 'Hz': 'freq', 'C': 'temp'}.get(info.get('base'), 'other')


_NET_RE_CACHE = {}
_NET_ALIAS_CACHE = {}
_INFER_CACHE = {}


def _net_re(bare):
    r = _NET_RE_CACHE.get(bare)
    if r is None:
        # '-5V' metni '+5V' netine baglanmaz; 'VIN-GND' ayiricisi serbesttir
        r = re.compile(r'(?<![A-Z0-9_])(?<!(?<![A-Z0-9])-)' + re.escape(bare) + r'(?![A-Z0-9_])')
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
    if re.match(r'^\+?P?[0-9]', bare):
        cur += [p + c.lstrip('+') for c in list(cur) for p in ('PWR_', 'P')]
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
    for net in c.nets:
        bare = net.strip('/').upper()
        if not bare or net in nets:
            continue
        if any(_net_re(a).search(text) for a in _net_aliases(bare)):
            nets.append(net)
    out = nets[:6]
    _INFER_CACHE[ck] = list(out)
    return out


_TP_DESC_RE = re.compile(r'(?<![A-Za-z0-9_.])(TP?\d{1,5})(?![A-Za-z0-9])')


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
        'normal_gerilim': expected_rails(card, nets),
        'neighbor_refs': neighbors[:40],
        'test_point': _is_test_point(c, key),
        'populated': comp.get('pop'),
        'dnp_note': comp.get('dnp_note') or '',
        'mpn': comp.get('mpn') or '',
    }


_VOLT_RE = re.compile(r'(\d+)(?:[.,](\d+)V?|V(\d*))')
_RAIL_PREFIX = re.compile(r'^(?:PWR_|VCC_?|VDD_?|V_|P(?=\d))?\+?')


def _volts(text):
    """Yazi yalniz bir gerilim adiysa (3V3, +3.3V, PWR_5V) '3.3' gibi degeri, degilse ''."""
    m = _VOLT_RE.fullmatch(_RAIL_PREFIX.sub('', str(text or '').strip('/').upper(), count=1))
    return ('%s.%s' % (m.group(1), m.group(2) or m.group(3) or '0')).rstrip('0').rstrip('.') if m else ''


def rails_by_voltage(card, text):
    """Metinde gecen gerilim adina uyan hatlar: '3V3 Güç Testi' -> /PWR_3V3."""
    named = {_volts(t) for t in re.findall(r'(?<![\w.,+\-])\+?\d+(?:[.,]\d+V|V\d*)(?!\w)', str(text or '').upper())} - {''}
    return [n for n in card_obj(card).nets if _volts(n) in named] if named else []


_SIGNAL_RE = re.compile(r'(?<![A-Z0-9_])[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![A-Z0-9_])')


def parts_by_role(card, text):
    """Test adindaki sinyal adi gorev aciklamasinda aynen gecen malzemeler: PWR_LED -> D3."""
    names = _SIGNAL_RE.findall(str(text or '').upper())
    return [r for r, comp in card_obj(card).comp.items()
            if any(_net_re(n).search(str(comp.get('role') or '').upper()) for n in names)]


def find_net(card, text, limit=25):
    """Analistin hat aramasi: hat adi, malzeme adi, degeri ve gorevi icinde arar, butun adaylari doner."""
    c, raw = card_obj(card), str(text or '').strip()
    words = [_ascii_up(t) for t in re.split(r'[^\w.+]+|_', raw) if len(t) >= 2]
    volts = set(rails_by_voltage(card, raw))

    def score(body):
        return sum(w in _ascii_up(body) for w in words)
    nets = sorted(((score(n) + 2 * (n in volts), n) for n in c.nets), key=lambda x: (-x[0], len(x[1]), x[1]))
    parts = sorted(((score('%s %s %s' % (r, p.get('role') or '', p.get('value') or '')), r) for r, p in c.comp.items()),
                   key=lambda x: (-x[0], x[1]))
    nets, parts = [n for s, n in nets if s], [r for s, r in parts if s]
    out = {'input': raw, 'hatlar': [{'net': n, 'uyeler': ['%s.%s' % tuple(m[:2]) for m in (c.nets[n] or [])[:6]],
                                     'uye_sayisi': len(c.nets[n] or [])} for n in nets[:limit]],
           'malzemeler': [{'ref': r, 'tip': c.comp[r].get('type'), 'gorev': (c.comp[r].get('role') or '')[:160],
                           'bacaklar': dict(list((c.comp[r].get('pins') or {}).items())[:12])} for r in parts[:limit]]}
    more = {k: len(v) - limit for k, v in (('hat', nets), ('malzeme', parts)) if len(v) > limit}
    if more:
        out['gosterilmeyen'] = more
    if not nets:
        out['butun_hatlar'] = sorted(c.nets)[:200]
    return out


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
    volts = _volts(bare)
    if volts:       # 5V, 3.3V: kisa ad da aranir, PWR_5V ile /5V ayni sayilir
        same = [n for n in c.nets if _volts(n) == volts]
        if len(same) == 1:
            return same[0], same
    toks = [t for t in re.split(r'[^A-Za-z0-9.]+', bare) if len(t) >= 3 or _VOLT_RE.fullmatch(t)]
    scored = []
    if toks:
        for n in c.nets:
            nb = n.strip('/').upper()
            score = sum(1 for t in toks if t in nb)
            if score:
                scored.append((score, n))
        scored.sort(key=lambda x: (-x[0], len(x[1])))
    out = [n for _s, n in scored[:10]]
    # esit uyan baska hat varsa secim yapilmaz, adaylar doner
    if scored and scored[0][0] >= max(1, len(toks)) and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1], out
    return None, out


def intent_of(step, facts, seq):
    """Testin olcum niyeti. Alt siniri 0'dan buyuk kisa devre testinde, ya da adi limitle celisen testte niyet
    addan ve sabit bir ohm sinirindan secilmez: 'read_limit' ajana limiti ve olculen iki ucu okutur (_ortak.md)."""
    d = _ascii_up(_desc(step))
    s = _ascii_up(seq or '')
    unit = facts.get('unit')
    ohm = not unit or (limits.unit_info(unit) or {}).get('base') == 'ohm'
    lo, hi = (limits.to_base(facts.get(k), unit) if ohm else None for k in ('lo', 'hi'))
    if 'ACIK DEVRE' in d:
        return 'read_limit' if hi is not None and not lo else 'verify_open'
    if 'SUREKLILIK' in d or 'SUREKLILIK' in s:
        return 'verify_continuity' if ohm else 'measure'
    if 'KISA DEVRE' in d or ('KISA DEVRE' in s and ('HAT' in d or ' -- ' in d)):
        if lo:
            return 'read_limit'
        if 'ROLE' in d or 'RELE' in d or 'RELAY' in d:
            return 'verify_short_path'
        return 'verify_continuity' if ohm else 'measure'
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


def neighbor_nets(card, step, nets):
    """Ayni sekanstaki diger testlerin adinda gecen aglar. Yalniz baglamdir: olculen ag, limit veya
    malzeme secimine girmez."""
    c = card_obj(card)
    extra = []
    texts = []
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


FED_MAX = 40
_REF_RE = re.compile(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])')


def fed_parts(c, net):
    """Hattan beslenen malzemeler. Ferrit gibi bir elemanla bagli hattan beslenen, o hattin adiyla yazilir; hatti
    ureten malzeme listeye girmez."""
    out = []
    for n in [net] + sorted(c.kople.get(net, ())):
        makers = set(_REF_RE.findall(str((c.ptree.get(n) or {}).get('source') or '')))
        for ref, pins in sorted((c.railpins.get(n) or {}).items()):
            if (c.comp.get(ref) or {}).get('pop') and not c.is_tp(ref) and ref not in makers:
                out.append({'ref': ref, 'pinler': sorted(pins), 'hat': n})
    return out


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
        fed = fed_parts(c, net)
        out.append({
            'rail': net,
            'primary': net in nets,
            'power_tree': pt,
            'verified_rail': ({k: rail.get(k) for k in ('type', 'nominal_voltage', 'ic_count', 'warning')}
                              if rail else None),
            # beslenen yoksa kanit eskisiyle ayni kalir; o testlerin kayitli analizi bosuna yenilenmez
            **({'beslenenler': fed[:FED_MAX]} if fed else {'loads': []}),
            **({'beslenen_gosterilmeyen': len(fed) - FED_MAX} if len(fed) > FED_MAX else {}),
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


def ancestor_steps(card, step):
    """Adimin sekansini cagiran adimlar: dogrudan cagirandan en ust gruba."""
    callers = _exec_index(card)['caller']
    out, seq, seen = [], _seq(step), set()
    while seq in callers and seq not in seen:
        seen.add(seq)
        out.append(callers[seq])
        seq = _seq(callers[seq])
    return out


def top_group_of(card, step):
    """Cagri zincirindeki en ust numarali grup; numaralandirma bicimine bagli degildir."""
    for s in reversed(ancestor_steps(card, step)):
        if s.get('step_id'):
            return str(s['step_id'])
    m = re.match(r'^\[?(\d+)\]?[.\s]', _seq(step))
    return m.group(1) if m else str(step.get('step_id') or '')


def run_rank(card, step):
    return _exec_rank_map(card).get(id(step), 10 ** 9)


def _group_step(card, step):
    """Onkosulu tasiyan en yakin cagiran adim; yoksa en ust grup adimi."""
    anc = ancestor_steps(card, step)
    return next((s for s in anc if _precond_expr(s)), anc[-1] if anc else None)


def _precond_expr(step):
    return str((step.get('ozellikler') or {}).get('PreCond') or
               (step.get('ayarlar') or {}).get('on_kosul') or '')


_POWER_MODES = {'unpowered_resistance', 'current', 'voltage', 'monitor',
                'threshold_sweep', 'hv'}


def _resolve_precond(card, step):
    pc = _precond_expr(step)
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
        if s.get('step_id') and (is_container_step(card, s) or not ancestor_steps(card, s)):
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
        'top_groups': top[:60],
        'loops': loops,
    }


def _loops_around(rows, step):
    """Sekanstaki donguler; `contains_test` testin dongunun icinde olup olmadigini soyler."""
    if not any(s.get('tip') == 'NI_Flow_End' for s in rows):       # bitis adimi yoksa icerik bilinemez
        return [{'order': s.get('order'), 'expr': s.get('aciklama_metni') or _desc(s)}
                for s in rows if s.get('tip') in _FLOW_LOOPS]
    loops, stack = [], []
    for s in rows:
        if s is step:
            for loop in stack:
                if loop is not None:
                    loop['contains_test'] = True
        kind = str(s.get('tip') or '')
        if kind == 'NI_Flow_End':
            loop = stack.pop() if stack else None
            if loop is not None:
                loop.setdefault('contains_test', False)
        elif kind.startswith('NI_Flow_') and kind not in _FLOW_NO_END:
            is_loop = kind in _FLOW_LOOPS
            loop = {'order': s.get('order'), 'expr': s.get('aciklama_metni') or _desc(s)} if is_loop else None
            stack.append(loop)
            if is_loop:
                loops.append(loop)
    return loops


_FLOW_LOOPS = ('NI_Flow_For', 'NI_Flow_ForEach', 'NI_Flow_While', 'NI_Flow_DoWhile')
# Kendi bitis adimi olmayan akis adimlari
_FLOW_NO_END = ('NI_Flow_Else', 'NI_Flow_ElseIf', 'NI_Flow_Break', 'NI_Flow_Continue', 'NI_Flow_Goto')


def test_flow_context(card, step):
    steps = full_steps(card)
    seq = _seq(step)
    tg = top_group_of(card, step)
    same = sorted([s for s in steps if _seq(s) == seq], key=lambda s: s.get('order') or 0)
    cur = run_rank(card, step)
    before = [s for s in same if run_rank(card, s) < cur]
    after = [s for s in same if run_rank(card, s) > cur]
    top_step = _group_step(card, step)
    pre = _resolve_precond(card, top_step) if top_step else {'expr': '', 'refs': []}
    pre_seq = []
    for s in same:
        if _precond_expr(s):
            pre_seq.append({'order': s.get('order'), 'description': _desc(s),
                            'precond': _resolve_precond(card, s)})
    loops = _loops_around(same, step)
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
    ancestors = {id(x) for x in ancestor_steps(card, step)}
    for s in steps:
        sid = s.get('step_id')
        if not sid:
            continue
        if cur_uid and step_uid(s) == cur_uid:
            continue
        if not cur_uid and _seq(s) == seq and s.get('order') == step.get('order'):
            continue
        if run_rank(card, s) >= cur or id(s) in ancestors:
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
               'precondition': False, 'limit_text': _lt,
               '_rank': run_rank(card, s)}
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
    top_step = _group_step(card, step)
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
    tier1 = sorted(tiers[1], key=lambda x: -x['_rank'])
    rest = []
    for tier in (2, 3, 4):
        rest.extend(sorted(tiers[tier], key=lambda x: -x['_rank']))
    out = list(pre_rows) + tier1
    for row in rest:
        if limit and len(out) >= limit:
            break
        out.append(row)
    out = out if not limit else out[:max(int(limit), len(pre_rows) + len(tier1))]
    for row in out:
        row.pop('_rank', None)
    return out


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
    name = re.sub(r'\.\w+$', '', re.split(r'[\\/]', f)[-1]).strip()
    if '<' in name:
        name = ''
    key = name.lower()
    kinds = (('güç kaynağı', r'^ps\d*$|power.?supply|psu|guc.?kaynag'),
             ('sayısal multimetre', r'dmm|multimet'), ('osiloskop', r'osc|osil|scope'),
             ('elektronik yük', r'e?load|yuk'), ('sinyal üreteci', r'fgen|funcgen|awg'),
             ('sayısal giriş/çıkış', r'dio'))
    kind = next((k for k, rx in kinds if re.search(rx, key)), '')
    if not kind:
        kind = next((k for k, rx in (('sayısal multimetre', r'dmm|measure ?(dc|ac|res)'),
                                     ('osiloskop', r'osc|osil'), ('güç kaynağı', r'read output'))
                     if re.search(rx, text)), 'istasyon ölçüm zinciri')
    dev = '%s (%s)' % (kind, name) if name else kind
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
    if re.search(r'\b(ps\d*|rly\d*|röle|role|relay)\b', text):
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
    return _exec_index(card)['rank']


def execution_order_keys(card):
    """Numarali occurrence anahtarlari, gercek yurutme sirasiyla."""
    out = []
    for s in sorted(full_steps(card), key=lambda x: run_rank(card, x)):
        if s.get('is_numbered') and s.get('step_id'):
            k = occurrence_key(card, s)
            if k not in out:
                out.append(k)
    return out


def _exec_index(card):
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
    caller, callers = {}, {}        # callers: ayni sekansi cagiran, birbirinden farkli adli adimlar
    for s in steps:
        tgt = _step_call_target(s, seqset)
        if tgt and tgt != _seq(s):
            caller.setdefault(tgt, s)
            callers.setdefault(tgt, {}).setdefault(_norm_ws(_desc(s)), s)
    roots = [q for q in by_seq if q not in caller]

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
    _EXEC_RANK[card] = {'rank': ranks, 'caller': caller, 'callers': callers, 'by_seq': by_seq,
                        'run': sorted((s for s in steps if id(s) in ranks), key=lambda s: ranks[id(s)])}
    return _EXEC_RANK[card]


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
    # Teste en yakin ozel adimlar (yazilim/config/LED); 40'i asarsa cogu onceki adimlara ayrilir.
    if len(special) > 40:
        after = [r for r in special if r['relation'] == 'after'][:10]
        special = [r for r in special if r['relation'] == 'before'][-30:] + after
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


def expected_dc(card, net):
    """Rayin sematik analizdeki normal gerilimi ('3.3 V ±3%'); test limiti degildir."""
    c = card_obj(card)
    tree, rail = c.ptree.get(net) or {}, c.rails.get(net) or {}
    volts = tree.get('expected_voltage')
    volts = rail.get('nominal_voltage') if volts is None else volts
    if volts is None or _is_ground_net(net):
        return ''
    text = str(volts) if re.search(r'[A-Za-z]', str(volts)) else '%s V' % volts
    return ' '.join(x for x in (text, str(tree.get('tolerance') or '')) if x)


def expected_rails(card, nets):
    rows = {n: expected_dc(card, n) for n in nets or []}
    return {n: v for n, v in rows.items() if v}


_DC_SHORT = re.compile(r'fuse|sigorta|inductor|bobin|ferrit|jumper', re.I)
_PROGRAMMABLE = re.compile(r'fpga|cpld|\bsoc\b|\bmcu\b|\bdsp\b|microcontroller|microprocessor'
                           r'|processor|mikrodenetleyici|mikroi[sş]lemci|i[sş]lemci', re.I)


def _series(comp, net):
    """Iki uclu seri eleman -> (obur ag, tur). Topraga giden veya seri olmayan elemanda None."""
    nets = [n for n in (comp.get('pins') or {}).values() if n]
    if len(nets) != 2 or nets[0] == nets[1] or comp.get('pop') is False:
        return None
    other = nets[0] if nets[1] == net else nets[1]
    typ = str(comp.get('type') or '')
    if _is_ground_net(other):
        return None
    if _DC_SHORT.search(typ):
        return other, 'dc_kisa'
    if 'resistor' in typ.lower():
        zero = re.match(r'0*[.,]?0*\s*(r|ohm|Ω)?$|0?[.,]\d+\s*(r|ohm|Ω)?$|0?r0*\d+$|\d+\s*m(r|ohm|Ω)$',
                        str(comp.get('value') or '-').strip(), re.I)
        return other, 'dc_kisa' if zero else 'direnc'
    if 'diode' in typ.lower():
        return other, 'diyot'
    return None


def short_nodes(card, nets, limit=40):
    """Kisa devre aranan her ag icin: tek dugumdeki malzemeler ve aga seri bagli elemanlar."""
    c, out = card_obj(card), []
    for net in nets or []:
        members = c.nets.get(net) or []
        if _is_ground_net(net) or len(members) < 2:
            continue
        series = []
        for ref in dict.fromkeys(str(r) for r, _p in members):
            hop = _series(c.comp.get(ref) or {}, net)
            if hop:
                series.append({'ref': ref, 'karsi_ag': hop[0], 'tur': hop[1]})
        out.append({'ag': net, 'tek_dugum': ['%s.%s' % (r, p) for r, p in members][:limit],
                    'seri': series[:limit]})
    return out


def load_path(card, nets, limit=40):
    """Olculen akimin gectigi seri elemanlar, besledigi raylar ve raylardaki aktif yukler."""
    c = card_obj(card)
    start = [n for n in nets or [] if not _is_ground_net(n)]
    sources = {rail: set(re.findall(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])',
                                    str((tree or {}).get('source') or '')))
               for rail, tree in (c.ptree or {}).items()}
    # rayi ureten taraf yuk degildir; oraya geri yurunmez
    done = set().union(*(sources.get(n, set()) for n in start)) if start else set()
    reached, series, supplies = list(start), [], []
    for net in reached:
        for ref in dict.fromkeys(str(r) for r, _p in c.nets.get(net) or []):
            comp = c.comp.get(ref) or {}
            hop = _series(comp, net)
            if ref in done or not hop or hop[1] == 'direnc':
                continue
            done.add(ref)
            if hop[0] not in reached:
                reached.append(hop[0])
                series.append({'ref': ref, 'giris': net, 'cikis': hop[0]})
        for rail, refs in sources.items():
            feeders = [r for r in sorted(refs) if (c.comp.get(r) or {}).get('category') == 'ic'
                       and net in ((c.comp.get(r) or {}).get('pins') or {}).values()]
            if rail not in reached and feeders:
                reached.append(rail)
                done |= refs
                supplies.append({'ref': feeders[0], 'giris': net, 'cikis': rail})
    loads = {}
    for net in reached:
        if net not in c.rails and net not in c.ptree and net not in start:
            continue
        for ref, _pin in c.nets.get(net) or []:
            comp = c.comp.get(str(ref)) or {}
            if (comp.get('category') == 'ic' and comp.get('pop') is not False
                    and str(ref) not in sources.get(net, ())):
                loads.setdefault(str(ref), []).append(net)
    rows = [{'ref': r, 'raylar': sorted(set(n)), 'rol': (c.comp[r].get('role') or '')[:120],
             **({'yazilimla_calisir': True} if _PROGRAMMABLE.search(
                 '%s %s' % (c.comp[r].get('type'), c.comp[r].get('role'))) else {})}
            for r, n in loads.items()]
    rows.sort(key=lambda x: not x.get('yazilimla_calisir'))
    chain = []
    if supplies:         # olcum noktasindan ilk regulatore kadar
        chain, net = [supplies[0]['ref']], supplies[0]['giris']
        for row in reversed(series):
            if row['cikis'] == net:
                chain, net = [row['ref']] + chain, row['giris']
    return {'zincir': chain, 'seri': series[:limit], 'ureten': supplies[:limit], 'yukler': rows[:limit]}


def schematic_hints(card, nets, limit=6):
    """Sematik analizin bu netler icin yazdigi beklenen deger ve ariza ipuclari."""
    c = card_obj(card)
    blocks = {(c.comp.get(r) or {}).get('block') for n in nets if not _is_ground_net(n)
              for r, _p in (c.nets.get(n) or [])}
    names = [n for n in nets if not _is_ground_net(n)]
    hints = [h for h in c.hints if any(n in json.dumps(h, ensure_ascii=False) for n in names)]
    hints += [h for h in c.hints if h not in hints and h.get('block_id') in blocks]
    return {
        'expected_measurements': [e for n in names for e in c.em_by_net.get(n, [])][:limit],
        'dc_operating_points': [
            {k: d.get(k) for k in ('net', 'voltage', 'conditions', 'confidence')}
            for n in names for d in c.dcop_by_net.get(n, [])][:limit],
        'fault_hints': [{k: h.get(k) for k in ('symptom', 'possible_causes', 'check_order')}
                        for h in hints[:3]],
        'note': 'sematik analizden cikarimdir; test limitinin yerine gecmez',
    }


def input_fingerprint(cc):
    """Analizi etkileyen girdilerin ozeti; degisirse kayitli analiz gecersizdir."""
    body = {k: v for k, v in (cc or {}).items()
            if k != 'card_known_refs' and not (k == 'device_state' and not v)}
    import card_info         # evidence'i kullanir; dongusel import olmasin
    if (cc or {}).get('card'):
        key = card_info.key_of(cc)
        for name, info in (('card_info', card_info.signature(cc['card'])),
                           ('test_info', card_info.signature(cc['card'], key) if key else '')):
            if info:
                body[name] = info
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                     default=str).encode('utf-8')).hexdigest()[:16]


def measured_nets(card, step, seq, tps, measures):
    """Olculen hatlar ve, hat addan bulunamadiysa, aramanin sonucu: (nets, search).

    search.durum: 'kullanici' ve 'benzer_ad' bulunan hattin kaynagidir; 'malzeme' hat yerine malzemesi bilinen
    testtir (LED); 'bulunamadi' hatti analistin arayacagini soyler. Kopyalanan veya kesinlesmeyen hat nets'e girmez,
    aday olarak yazilir. Hat addan bulunduysa search bostur ve kanit degismez."""
    import card_info         # evidence'i kullanir; dongusel import olmasin
    nets, text = infer_nets(card, step, seq), '%s %s' % (_desc(step), seq)
    own = [n for n in nets if not _is_ground_net(n)]
    told, sure = card_info.told_nets(card, occurrence_key(card, step))
    if told and (sure or not own and len(told) == 1):
        return told + [n for n in nets if _is_ground_net(n)], {'durum': 'kullanici'}
    if own or not measures:
        return nets, {}
    rows = [{'net': n, 'kaynak': 'kullanicinin yazdigi bilgide geciyor'} for n in told]
    volts = rails_by_voltage(card, text)
    if len(volts) == 1 and not told:
        return volts + nets, {'durum': 'benzer_ad', 'not': 'Test adindaki gerilime uyan tek hat %s; ad birebir ayni degil, '
                              'varsayimi analizde yaz.' % volts[0]}
    rows += [{'net': n, 'kaynak': 'test adindaki gerilime uyuyor'} for n in volts if n not in told]
    if any(t.get('net') for t in tps):
        return nets, {}
    refs = [r for r in _REF_RE.findall(_desc(step)) if r in card_obj(card).comp]
    parts = [] if refs else parts_by_role(card, _desc(step))
    if (refs or parts) and not rows:
        return nets, {'durum': 'malzeme', 'malzemeler': refs or parts}
    parts, above = refs or parts, {}
    for h in header_rows(card, step):       # en yakin baslik once
        where = '%s ust basliginda geciyor%s' % (h.get('test') or '"%s"' % h['baslik'], ', baslik kesin degil' if h.get('uyari') else '')
        rows += [{'net': n, 'kaynak': where} for n in h.get('hatlar') or [] if not any(x['net'] == n for x in rows)]
        if h.get('malzemeler') and not parts and not above:
            above = {'malzemeler': h['malzemeler'], 'malzeme_kaynagi': where}
    rows += same_name_nets(card, step)
    return nets, {'durum': 'bulunamadi', **({'adaylar': rows} if rows else {}), **({'malzemeler': parts} if parts else above)}


# Malzeme numarasi olabilecek harfler; kartin kendi harfleri de eklenir. DIN1, RS422, CH1 gibi adlar girmez.
_PART_LETTERS = frozenset('U IC Q T TR D DS LED R RN RV C L FB F J P CN CON K X Y SW S TP JP'.split())


def headers(card, step):
    """Testin ust basliklari, en yakindan en uste: [(adim, kesin mi)].

    Ust baslik ya testin sekansini cagiran adimdir ya da ayni sekansta ondan once gelen, numarasinin sondaki
    sifirlari atilinca testin numarasini baslatan basliktir (202100 icin 202000 ve 200000). Kendi olcumu olan test baslik
    sayilmaz. Sekans birden cok yerden cagriliyorsa hepsi kesin degil diye doner ve arama orada durur."""
    out, seen, cur, index = [], set(), step, _exec_index(card)
    while cur is not None and _seq(cur) not in seen:
        seen.add(_seq(cur))
        num, flat = str(cur.get('step_id') or ''), []
        for s in index['by_seq'].get(_seq(cur), []) if num else []:
            sid = str(s.get('step_id') or '')
            root = sid.rstrip('0')
            if (s.get('order') or 0) < (cur.get('order') or 0) and sid != num and \
                    len(sid) == len(num) and root and root != sid and num.startswith(root) and \
                    s.get('tip') != 'MessagePopup' and not limit_text(parse_limit(s)):
                flat.append((len(root), s.get('order') or 0, s))
        best = {}
        for size, order, s in sorted(flat, key=lambda x: x[:2]):     # ayni duzeyde en yakin olan gecerlidir
            best[size] = s
        out += [(best[k], True) for k in sorted(best, reverse=True)]
        up = list((index['callers'].get(_seq(cur)) or {}).values())
        out += [(s, len(up) == 1) for s in up]
        cur = up[0] if len(up) == 1 else None
    done, rows = set(), []
    for s, sure in out:
        if _desc(s) and s is not step and id(s) not in done:
            done.add(id(s))
            rows.append((s, sure))
    return rows[:8]


def header_rows(card, step, every=False):
    """Kanita giren ust basliklar; basliktaki hat ve malzemeler ayrica yazilir. Test adindan veya en yakin basliktan
    hat ya da malzeme cikiyorsa daha ustteki basliklar verilmez; analist isterse flow_around ile alir (every)."""
    comps, rows = card_obj(card).comp, []
    for s, sure in headers(card, step):
        nets = [n for n in infer_nets(card, s, '') if not _is_ground_net(n)]
        nets += [n for n in rails_by_voltage(card, _desc(s)) if n not in nets]
        refs = [r for r in dict.fromkeys(_REF_RE.findall(_desc(s))) if r in comps] or parts_by_role(card, _desc(s))
        gone = unknown_parts(card, s).get('bulunmayan')
        rows.append({'test': s.get('step_id'), 'baslik': _desc(s), **({'hatlar': nets} if nets else {}),
                     **({'malzemeler': refs} if refs else {}), **({'semada_olmayan': gone} if gone else {}),
                     **({} if sure else {'uyari': 'bu sekans birden cok baslik altindan cagriliyor; hangisi oldugu kesin degil'})})
    near = [r for r in rows if r.get('uyari')] if rows and rows[0].get('uyari') else rows[:1]
    text = '%s %s' % (_desc(step), _seq(step))
    own = [n for n in infer_nets(card, step, _seq(step)) if not _is_ground_net(n)] or len(rails_by_voltage(card, text)) == 1 or \
        any(r in comps for r in _REF_RE.findall(_desc(step))) or parts_by_role(card, _desc(step)) or \
        any(t.get('net') for t in test_point_context(card, step))
    return near if not every and (own or any(r.get('hatlar') or r.get('malzemeler') for r in near)) else rows


def shown_headers(step, rows):
    """Adi zaten sekans adinda yazan ve hat veya malzeme gecmeyen baslik tekrarlanmaz; kanit bosuna degismez."""
    seq = _norm_ws(_seq(step)).lower()
    return [r for r in rows if len(r) > 2 or _norm_ws(r['baslik']).lower() not in seq]


def _flow_step(s):
    return not _desc(s) or str(s.get('tip') or '').startswith('NI_Flow')


def steps_before(card, step):
    """Testten once kosan numarasiz adimlar, en yakindan geriye; onceki numarali testte durur. Baska numarali testin
    cagirdigi alt sekansin adimlari o testindir, girmez."""
    if _exec_rank_map(card).get(id(step)) is None:
        return
    ups, run = {id(s) for s in ancestor_steps(card, step)}, _exec_index(card)['run']
    for s in reversed(run[:next(i for i, x in enumerate(run) if x is step)]):
        if id(s) in ups or any(a.get('step_id') and id(a) not in ups for a in ancestor_steps(card, s)):
            continue
        if s.get('step_id'):
            return
        yield s


def setup_before(card, step, search, shown, limit=6):
    """Testten hemen once gelen, rapora basilmayan numarasiz adimlar. Hatti belli testte yalniz hat veya malzeme adi
    gecenler verilir. Durum adimi olarak zaten verilenler tekrarlanmaz."""
    comps, out = card_obj(card).comp, []
    given = {(x.get('order'), x.get('description')) for x in shown}
    for s in steps_before(card, step):
        if len(out) >= limit:
            break
        if _flow_step(s) or (s.get('order'), _desc(s)) in given:
            continue
        nets = [n for n in infer_nets(card, s, '') if not _is_ground_net(n)]
        refs = [r for r in dict.fromkeys(_REF_RE.findall(_desc(s))) if r in comps]
        gone = unknown_parts(card, s).get('bulunmayan')
        if search or nets or refs or gone:
            out.append({'sira': s.get('order'), 'adim': _desc(s), 'aciklama': _short(s.get('aciklama_metni'), 300),
                        **({'hatlar': nets} if nets else {}), **({'malzemeler': refs} if refs else {}),
                        **({'semada_olmayan': gone} if gone else {})})
    return out[::-1]


def unknown_parts(card, step):
    """Test adinda gecen ama sematik analizde olmayan malzemeler: {'bulunmayan': [...], 'adaylar': [...]}.

    Sessizce atlanmaz; analist gorevden, hattan ve komsu testlerden ne oldugunu cikarir. Hat adi ve duzenek cihazi
    malzeme sayilmaz. Aday, yalniz numarasi ayni olan (U12 - IC12) veya aciklamasinda bu ad gecen malzemedir."""
    c, text = card_obj(card), _desc(step)
    refs = list(dict.fromkeys(m.group(1) for m in _REF_RE.finditer(text)
                              if not re.match(r'_', text[m.end():]) and m.group(1) not in c.comp))
    if not refs:
        return {}
    split = re.compile(r'([A-Z]+)(\d+)').fullmatch
    letters = _PART_LETTERS | {m.group(1) for m in map(split, c.comp) if m}
    words = {w for n in c.nets for w in re.split(r'[^A-Z0-9]+', str(n).upper())}
    rig = {w for s in full_steps(card) for w in re.split(r'[^A-Z0-9]+', _rig_text(s))}
    refs = [r for r in refs if split(r).group(1) in letters and r not in words | rig]
    rows = []
    for ref in refs:
        for r, p in c.comp.items():
            why = 'numarasi ayni' if split(r) and split(r).group(2) == split(ref).group(2) and split(
                ref).group(1) in ('U', 'IC') and split(r).group(1) in ('U', 'IC') else (
                'aciklamasinda %s geciyor' % ref if _net_re(ref).search(str(p.get('role') or '').upper()) else '')
            if why:
                rows.append({'aranan': ref, 'ref': r, 'tip': p.get('type'), 'gorev': _short(p.get('role'), 160), 'neden': why})
    return {'bulunmayan': refs, **({'adaylar': rows[:10]} if rows else {})} if refs else {}


def _rig_text(step):
    """Adimin duzenek tarafi: cagirdigi dosya ve parametreler (DMM1.seq, Relay=K1)."""
    m = (step or {}).get('module') or {}
    return ' '.join([str(m.get('dosya_yolu') or '')] + [str(p.get('deger') or '') for p in m.get('parametreler') or []
                                                       if isinstance(p, dict)]).upper()


# ---- limiti baska adimda duran testler ----

_MEASURES = ('voltage', 'current', 'unpowered_resistance', 'monitor', 'threshold_sweep', 'hv', 'temp', 'freq', 'noise', 'timing_adc')


def step_row(card, s):
    """TestStand adiminin ajana verilen hali: ne cagiriyor, limiti ne, hangi ifadeyle karar veriyor?"""
    settings, m = s.get('ayarlar') or {}, s.get('module') or {}
    row = {'sira': s.get('order'), 'sekans': _seq(s), 'test': s.get('step_id'), 'adim': _desc(s), 'tip': s.get('tip'),
           'aciklama': _short(s.get('aciklama_metni'), 400), 'cagirdigi': _call_target_names(s),
           'parametreler': {str(p.get('ad')): p.get('deger') for p in m.get('parametreler') or [] if isinstance(p, dict)},
           'limit': limit_text(parse_limit(s)),
           'ham_limit': {k: v for k, v in (s.get('limit') or {}).items() if v not in (None, '', [], {})},
           'ifadeler': {k: _short(v, 400) for k, v in settings.items() if isinstance(v, str) and v.strip()}}
    return {k: v for k, v in row.items() if v not in (None, '', [], {})}


def own_steps(card, step, depth=4, after=True):
    """Testin kendi olcum adimlari: cagirdigi alt sekanslar ve (after) kendinden sonraki numarasiz adimlar. Baska
    numarali testlerin adimlari girmez."""
    steps, out, seen = full_steps(card), [], set()

    def called(s, left):
        for name in _call_target_names(s) if left else []:
            if name in seen or name == _seq(step):
                continue
            seen.add(name)
            for x in steps:
                if _seq(x) == name and not x.get('step_id'):
                    out.append(x)
                    called(x, left - 1)
    called(step, depth)
    if not after:
        return out
    same = sorted((s for s in steps if _seq(s) == _seq(step) and s.get('grup') == step.get('grup')),
                  key=lambda s: s.get('order') or 0)
    for s in same[next((i for i, x in enumerate(same) if x is step), len(same)) + 1:]:
        if s.get('step_id'):
            break
        out.append(s)
        called(s, depth - 1)
    return out


_VAR_RE = re.compile(r'(?:Locals|FileGlobals|StationGlobals|Parameters)\.[A-Za-z_]\w+')
_RULE_RE = re.compile(r'[<>]|==|limit', re.I)
_COMMON = frozenset('TEST TESTI TESTLERI KONTROL KONTROLU KONTROLLERI OLC OLCUM OLCUMU GERILIM GERILIMI AKIM AKIMI DIRENC DIRENCI '
                    'KISA ACIK DEVRE GIRIS CIKIS GUC HAT HATTI NUMERIC NUMERIK LIMIT PASS FAIL SONUC SONUCU DEGER DEGERI ICIN VE ILE'.split())


def _text_of(s):
    return json.dumps([s.get(k) for k in ('aciklama_metni', 'ayarlar', 'module', 'limit')] + [_precond_expr(s)], ensure_ascii=False, default=str)


def _marks(card, s):
    """Bir adimin baska adimla ayni olcume ait oldugunu gosterebilecek izleri."""
    text = _text_of(s)
    # Locals ve Parameters her sekansta ayridir
    names = {v if 'Globals.' in v else '%s|%s' % (_seq(s), v) for v in _VAR_RE.findall(text)}
    ch = instrument_of(card, s, None)
    words = {w for w in re.findall(r'[A-Z0-9_]{2,}', _ascii_up(_desc(s)).translate(str.maketrans('ÇĞİÖŞÜ', 'CGIOSU'))) if w not in _COMMON}
    return {'degisken': names, 'hat': {n for n in infer_nets(card, s, '') if not _is_ground_net(n)},
            'malzeme': set(_REF_RE.findall(_desc(s))) & set(card_obj(card).comp),
            'kanal': {'%s kanal %s' % (ch['file'], ch['channel'])} if ch['channel'] not in (None, '') else set(), 'ad': words}


def links(card, a, b):
    """b adiminin a testiyle ayni olcume ait oldugunun dayanaklari; yoksa bos."""
    x, y = _marks(card, a), _marks(card, b)
    out = ['ortak %s: %s' % (k, ', '.join(sorted(v.split('|')[-1] for v in x[k] & y[k])[:4])) for k in ('degisken', 'hat', 'malzeme', 'kanal') if x[k] & y[k]]
    small = min(x['ad'], y['ad'], key=len)
    if small and small <= x['ad'] & y['ad'] and not (x['hat'] and y['hat'] and not x['hat'] & y['hat']):
        out.append('ortak ad: %s' % ', '.join(sorted(small)[:4]))
    return out + (['test bu adima kimligiyle bakiyor'] if step_uid(b) and step_uid(b) in _text_of(a) else [])


def _next_tests(card, step, limit=2):
    """Testten sonra kosan ilk numarali testler ve aralarindaki kosul adimlari: [(test, [kosul])]."""
    out, conds, started = [], [], False
    for s in _exec_index(card)['run']:
        if s is step:
            started = True
        elif started and s.get('step_id') and not is_container_step(card, s):
            out.append((s, list(conds)))
            if len(out) >= limit:
                break
        elif started and s.get('tip') in ('NI_Flow_If', 'NI_Flow_ElseIf'):
            conds.append(s)
        elif started and s.get('tip') == 'NI_Flow_End':
            conds = conds[:-1]
    return out


def limits_before(card, step, limit=6):
    """Hemen onceki numarasiz adimlardan limiti veya karar ifadesi olanlar; `destek` bu teste ait oldugunun dayanagidir."""
    out = []
    for s in [s for s in steps_before(card, step) if not _flow_step(s)][:limit]:
        row = step_row(card, s)
        if row.get('limit') or row.get('ham_limit') or any(_RULE_RE.search(v) for v in row.get('ifadeler', {}).values()):
            out.append(dict(row, destek=links(card, step, s)))
    return out[::-1]


def limit_after_fail(card, step):
    """Test kalinca ayrica kosulan numarali numerik limit testi: yalniz ipucudur."""
    out, uid, mode = [], step_uid(step), mode_of(step.get('step_id'), step, _seq(step))
    for s, conds in _next_tests(card, step):
        text = limit_text(parse_limit(s))
        tied = links(card, step, s)
        gate = bool(uid and any(uid in _precond_expr(x) for x in [s, *conds])) or bool(conds and any(
            links(card, step, x) or re.search(r'fail|pass', _text_of(x), re.I) for x in conds))
        if text and (gate or tied and mode == mode_of(s.get('step_id'), s, _seq(s))):
            out.append({'test': s.get('step_id'), 'adim': _desc(s), 'limit': text, 'destek': (['bu testin sonucuna bagli kosuluyor'] if gate else []) + tied})
    return out


def limit_search(card, step, facts, mode):
    """Limiti kendi adiminda olmayan olcum testi icin analiste adaylar. Limiti bulunan testte ve limiti olmamasi
    normal olan gecti/kaldi testinde (LED, onay penceresi) bostur, kanit degismez."""
    if limit_text(facts) or is_container_step(card, step) or mode == 'led' or step.get('tip') == 'MessagePopup':
        return {}
    own, called, after = own_steps(card, step), {id(s) for s in own_steps(card, step, after=False)}, _next_tests(card, step, 1)
    # testten sonraki numarasiz adim bir sonraki testin olcumu olabilir
    rows = [step_row(card, s) for s in own if limit_text(parse_limit(s)) and (
        id(s) in called or links(card, step, s) or not (after and links(card, after[0][0], s)))]
    rule = {k: v for k, v in step_row(card, step).get('ifadeler', {}).items() if _RULE_RE.search(v)}
    before = limits_before(card, step)
    if not rows and not rule and not any(r['destek'] for r in before) and mode not in _MEASURES and step.get('tip') != 'NumericLimitTest':
        return {}
    later = limit_after_fail(card, step)
    return {'durum': 'testin kendi adiminda limit yok', **({'adaylar': rows[:12]} if rows else {}),
            **({'onceki_adimlar': before} if before else {}), **({'kalinca_kosulan_test': later} if later else {}),
            **({'ifadeler': rule} if rule else {}), 'sekanslar': list(dict.fromkeys(_call_target_names(step) + [_seq(s) for s in own] + [_seq(step)]))[:12]}


def flow_around(card, test, occurrence=None, limit=10):
    """Testin butun ust basliklari, hemen onceki ve sonraki numarasiz adimlari: analist belirsizlikte kendisi ister."""
    step, _ = pick_occurrence(card, test, occurrence)
    if step is None:
        return {'error': 'test bulunamadi', 'test': str(test)}
    before = [s for s in steps_before(card, step) if _desc(s)][:limit][::-1]
    return {'test': str(test), 'adim': _desc(step), 'ust_basliklar': header_rows(card, step, every=True),
            'onceki_numarasiz_adimlar': [dict(step_row(card, s), destek=links(card, step, s)) for s in before],
            'testin_adimlari': [step_row(card, s) for s in own_steps(card, step)[:limit]],
            'sonraki_testler': [{k: v for k, v in step_row(card, s).items() if k in ('test', 'adim', 'limit')} for s, _c in _next_tests(card, step)]}


def cited_steps(card, texts, near=None, limit=6):
    """Analistin dayanak olarak adini yazdigi TestStand adimlari; verifier bunlari arac sonucu kisalsa da gorur.
    near: testin `occurrence` kaydi; ayni adli adimlarin teste en yakini once gelir."""
    at = near or {}
    text, rows = _norm_ws(' '.join(str(t or '') for t in texts)).lower(), []
    for s in full_steps(card) if text else []:
        name = _norm_ws(_desc(s)).lower()
        if len(name) >= 6 and re.search(r'(?<!\w)%s(?!\w)' % re.escape(name), text):
            rows.append(s)
    rows.sort(key=lambda s: (-len(_desc(s)), _seq(s) != at.get('sequence'), abs((s.get('order') or 0) - (at.get('order') or 0))))
    return [step_row(card, s) for s in rows[:limit]]


def find_steps(card, text, limit=30):
    """Test programinda arama: sekans adi, adim adi, aciklama, ifade ve parametrelerde gecen adimlar."""
    words = [_ascii_up(w) for w in re.split(r'[^\w.]+', str(text or '')) if len(w) >= 2]
    whole, rows = _ascii_up(str(text or '').strip()), []
    for s in full_steps(card):
        body = _ascii_up(json.dumps(step_row(card, s), ensure_ascii=False, default=str))
        n = sum(w in body for w in words) + (len(words) + 1 if whole and whole == _ascii_up(_seq(s)) else 0)
        if n:
            rows.append((n, s))
    rows.sort(key=lambda x: (-x[0], x[1].get('order') or 0))
    top = [s for n, s in rows if n == rows[0][0] or n >= len(words)]
    return {'input': text, 'adimlar': [dict(step_row(card, s), **({'ust_basliklar': [_desc(h) for h, _ in headers(card, s)]}
                                       if s.get('step_id') else {})) for s in top[:limit]],
            **({'gosterilmeyen': len(top) - limit} if len(top) > limit else {}),
            **({} if rows else {'sekanslar': list(dict.fromkeys(_seq(s) for s in full_steps(card)))[:120]})}


def same_name_nets(card, step):
    """Ayni adli testlerin hatlari, yalniz aday olarak: kanal ve limit farki da yazilir."""
    name, out, chan = _ascii_up(_desc(step)).strip(), [], _seq(step)
    limit = limit_text(parse_limit(step, numeric_sibling(card, step)))
    for s in full_steps(card) if name else []:
        if s is step or not (s.get('is_numbered') and s.get('step_id')) or _ascii_up(_desc(s)).strip() != name:
            continue
        lim = limit_text(parse_limit(s, numeric_sibling(card, s)))
        for n in infer_nets(card, s, _seq(s)):
            if _is_ground_net(n) or any(x['net'] == n for x in out):
                continue
            diff = [w for w, a, b in (('sekansi', chan, _seq(s)), ('limiti', limit, lim)) if a != b]
            out.append({'net': n, 'kaynak': 'ayni adli %s numarali testten alindi, dogrulanmadi%s' % (
                s.get('step_id'), '; o testin %s farkli' % ' ve '.join(diff) if diff else '')})
    return out[:6]


def adopt_net(cc, net):
    """Kural kontrolleri ve verifier icin: analistin buldugu hat olculen hat sayilir. Kayittaki kanit degismez."""
    card, out = cc['card'], dict(cc)
    nets = [net] + [n for n in cc.get('nets') or [] if n != net]
    out.update(nets=nets, namesake_refs=sorted(rail_namesake_refs(card, nets)), power=power_context(card, nets),
               schematic_hints=schematic_hints(card, nets))
    out['facts_key_refs'] = list(dict.fromkeys((cc.get('facts_key_refs') or []) + [
        r['ref'] for r in net_context(card, net, limit=60)['members']]))[:60]
    if cc.get('mode') == 'unpowered_resistance':
        out['short_nodes'] = short_nodes(card, nets)
    if cc.get('mode') == 'current':
        out['load_path'] = load_path(card, nets)
    return out


def condition_card(card, test, occurrence=None):
    import device_state      # evidence'i kullanir; dongusel import olmasin
    step, occ = pick_occurrence(card, test, occurrence)
    if step is None:
        return {'error': 'test bulunamadi', 'test': str(test)}
    numeric = numeric_sibling(card, step)
    facts = parse_limit(step, numeric)
    seq = _seq(step)
    mode = mode_of(test, step, seq)
    ds = str(((step.get('ayarlar') or {}).get('veri_kaynagi')) or '').upper()
    led_off = ('BUTTONSTATUS == 2' in ds) and ('LED' in _desc(step).upper())
    tps = test_point_context(card, step)
    container = bool(is_container_step(card, step))
    nets, search = measured_nets(card, step, seq, tps, not container and (mode != 'other' or bool(limit_text(facts))))
    measured_extra = []
    parts = {} if container else unknown_parts(card, step)
    no_limit = limit_search(card, step, facts, mode)
    for t in tps:
        n = t.get('net')
        if n and n not in nets:
            nets.insert(0, n)
        if n and n not in measured_extra:
            measured_extra.append(n)
    context_nets = []
    if mode in ('threshold_sweep', 'monitor'):
        context_nets = neighbor_nets(card, step, nets) if OPTIONS['neighbors'] else []
    card_data = card_obj(card)
    key_refs = []
    probe = []
    # ray adini tasiyan aktif entegreler
    namesake = sorted(rail_namesake_refs(card, nets))
    for ref in namesake:
        if ref not in key_refs:
            key_refs.append(ref)
    for ref in search.get('malzemeler') or []:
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
        'is_container': container,
        'distinct_occurrences': len(occurrence_keys_by_step(card, test)),
        'all': [{'sequence': _seq(s), 'order': s.get('order'), 'description': _desc(s),
                 'is_container': bool(is_container_step(card, s)),
                 'same_current': occurrence_key(card, s) == cur_key} for s in occ],
    }
    flow = test_flow_context(card, step)
    prior = prior_tests(card, test, step, nets, mode)
    state_acts = state_actions(card, step)
    above = [] if container else shown_headers(step, header_rows(card, step))
    before = [] if container else setup_before(card, step, search or parts, state_acts)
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
            # sinirin turu (band, min, ...); testin modu ust duzeydeki `mode` alanidir
            'limit_kind': facts.get('mode'),
            'lo': facts.get('lo'),
            'hi': facts.get('hi'),
            'source': facts.get('source'),
            'conflict': facts.get('conflict'),
            'limit_field': facts.get('limit_field'),
            'expr': facts.get('expr'),
            'symbolic': facts.get('symbolic'),
            'unit_note': facts.get('unit_note') or '',
        },
        'execution_step': {'order': step.get('order'), 'tip': step.get('tip'),
                           'description': _desc(step), 'aciklama': step.get('aciklama_metni')},
        'numeric_step': ({'order': numeric.get('order'), 'tip': numeric.get('tip'),
                          'description': _desc(numeric), 'aciklama': numeric.get('aciklama_metni'),
                          'limit': numeric.get('limit')} if numeric else None),
        'instrument': instrument_of(card, step, numeric),
        'nets': nets,
        **({'net_search': search} if search else {}),
        **({'part_search': parts} if parts else {}),
        **({'ust_basliklar': above} if above else {}),
        **({'onceki_ayar_adimlari': before} if before else {}),
        **({'limit_search': no_limit} if no_limit else {}),
        'measured_nets': measured_extra,
        'measured_node': (tps[0].get('net') if tps else None),
        'test_points': tps,
        'named_components': named,
        'intent': intent_of(step, facts, seq),
        'namesake_refs': namesake,
        'power': power,
        **({'short_nodes': short_nodes(card, nets)} if mode == 'unpowered_resistance' else {}),
        **({'load_path': load_path(card, nets)} if mode == 'current' else {}),
        'flow': flow,
        'prior_tests': prior,
        **({'context_nets': context_nets} if context_nets else {}),
        'device_state': (device_state.for_test(card, step, numeric)
                         if OPTIONS['device_state'] else None),
        'state_actions': state_acts,
        'setup_cleanup': setup,
        'context_pack': context_pack,
        'schematic_hints': schematic_hints(card, nets),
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
