# -*- coding: utf-8 -*-
"""Birim ve limit okuma (karttan bagimsiz, yalniz standart kutuphane).

Kurallar:
- SI oneki harf duyarlidir: mOhm = miliohm, MOhm = megaohm.
- Yazimi belirsiz birimler ('mohm', 'MOHM') SI'a gore okunur ve `note` ile bildirilir.
- Cozulemeyen ifade sayiya zorlanmaz; sembolik olarak korunur.
"""
import re

_PREFIX = {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, '': 1.0,
           'k': 1e3, 'M': 1e6, 'G': 1e9}
_PREFIX_WORDS = {'pico': 'p', 'piko': 'p', 'nano': 'n', 'micro': 'u', 'mikro': 'u',
                 'milli': 'm', 'mili': 'm', 'kilo': 'k', 'mega': 'M', 'meg': 'M',
                 'giga': 'G'}
_BASES = {
    'ohm': ('ohm', 'ohms', 'Ω'), 'V': ('v', 'volt', 'volts', 'vdc', 'vac'),
    'A': ('a', 'amp', 'amps', 'amper', 'ampere', 'amperes', 'adc'),
    'Hz': ('hz', 'hertz'), 's': ('s', 'sec', 'second', 'seconds', 'saniye'),
    'W': ('w', 'watt', 'watts'), 'F': ('f', 'farad'), 'H': ('h', 'henry'),
}
_BASE_OF = {alias: base for base, al in _BASES.items() for alias in al}
_FIXED = {'%': '%', 'percent': '%', 'yuzde': '%', 'code': 'code', 'bit': 'bit',
          'db': 'dB', 'dbm': 'dBm', 'c': 'C', '°c': 'C', 'degc': 'C', 'celsius': 'C'}


def unit_info(tok):
    """Birim metni -> {'unit','base','factor','note'}; taninmazsa None."""
    raw = str(tok or '').strip().rstrip('.;').strip()
    raw = raw.replace('\u2126', 'Ω').replace('\u03bc', 'u').replace('\u00b5', 'u')
    if not raw:
        return None
    low = raw.lower()
    if low in _FIXED:
        u = _FIXED[low]
        return {'unit': u, 'base': u, 'factor': 1.0, 'note': ''}
    def out(prefix, base, note=''):
        return {'unit': prefix + base, 'base': base, 'factor': _PREFIX[prefix],
                'note': note}
    # 'Ω'.lower() -> 'ω'
    def base_of(t):
        return 'ohm' if t == 'Ω' else _BASE_OF.get(t.lower())
    if base_of(raw):
        return out('', base_of(raw))
    for w in sorted(_PREFIX_WORDS, key=len, reverse=True):
        if low.startswith(w):
            rest = raw[len(w):].strip()
            b = base_of(rest) or ('ohm' if rest.lower() == 'hm' else None)
            if b:
                return out(_PREFIX_WORDS[w], b)
    if low == 'kilohm':
        return out('k', 'ohm')
    p, rest = raw[0], raw[1:].strip()
    b = base_of(rest)
    if not b:
        return None
    if p in 'kK':
        return out('k', b)
    if p in 'uU':
        return out('u', b)
    if p in 'nN':
        return out('n', b)
    if p in 'gG':
        return out('G', b)
    if p in 'pP':
        return out('p', b)
    if p in 'mM':
        if b == 'Hz':
            return out('M', b)
        if b != 'ohm':
            # 'MA', 'MV' tamami buyuk yazilmis mili birimdir
            return out('M' if (p == 'M' and raw != raw.upper()) else 'm', b)
        ambiguous = rest != 'Ω' and (raw == raw.lower() or raw == raw.upper())
        note = ''
        if ambiguous:
            note = ("birim '%s' yazilmis; miliohm/megaohm ayrimi yazimdan kesin degil, "
                    "SI kuralina gore %s okundu" % (raw, 'miliohm' if p == 'm' else 'megaohm'))
        return out(p, b, note)
    return None


def normalize_unit(tok):
    info = unit_info(tok)
    return info['unit'] if info else str(tok or '').strip()


def to_base(value, unit):
    """Degeri temel birime cevirir (1 kohm -> 1000). Bilinmeyen birimde degeri korur."""
    if value is None:
        return None
    info = unit_info(unit)
    return float(value) * (info['factor'] if info else 1.0)


# '-' yalniz rakam/harften sonra gelmiyorsa isarettir: '2.49-2.51' bir araliktir.
_SIGN = r'(?:(?<![0-9A-Za-z])[-+])?'
NUM = _SIGN + r'(?:0[xX][0-9A-Fa-f]+|(?:\d+(?:[.,]\d+)*|\.\d+)(?:[eE][-+]?\d+)?)'
_NUM_RE = re.compile(r'(?<![A-Za-z_0-9.])' + NUM)


def to_number(text, drop_commas=False):
    t = str(text or '').strip()
    if re.match(r'^[-+]?0[xX]', t):
        return float(int(t, 16))
    if drop_commas or t.count(',') > 1 or (',' in t and '.' in t):
        t = t.replace(',', '')
    else:
        t = t.replace(',', '.')
    try:
        return float(t)
    except ValueError:
        return None


def numbers(text):
    """Metindeki sayilar; ustel yazim, ondalik virgul ve '2.49–2.51' araligi desteklenir."""
    t = str(text or '')
    for ch in '\u2013\u2014\u2212':
        t = t.replace(ch, '-')
    out = []
    for m in _NUM_RE.finditer(t):
        v = to_number(m.group(0))
        if v is not None:
            out.append(v)
    return out


def same_number(a, b):
    return abs(a - b) <= max(1e-15, 1e-6 * max(abs(a), abs(b)))


def _facts(mode, lo=None, hi=None, lo_inc=True, hi_inc=True):
    return {'mode': mode, 'lo': lo, 'hi': hi, 'lo_inc': lo_inc, 'hi_inc': hi_inc}


_OP = r'(<=|>=|==|!=|<>|<|>|=)'
_BAND_RE = re.compile(r'(' + NUM + r')\s*(<=|<|>=|>)\s*x\s*(<=|<|>=|>)\s*(' + NUM + r')', re.I)
_OUT_RE = re.compile(r'x\s*(<=|<|>=|>)\s*(' + NUM + r')\s*(?:or|veya|\|\|)\s*x\s*(<=|<|>=|>)\s*('
                     + NUM + r')', re.I)
_ONE_RE = re.compile(r'(?<![A-Za-z0-9_.])x\s*' + _OP + r'\s*(' + NUM + r')', re.I)
_ONE_REV_RE = re.compile(r'(' + NUM + r')\s*' + _OP + r'\s*x(?![A-Za-z0-9_.])', re.I)
_FLIP = {'<': '>', '<=': '>=', '>': '<', '>=': '<='}


def _single(op, v):
    if op in ('<', '<='):
        return _facts('max', hi=v, hi_inc=op == '<=')
    if op in ('>', '>='):
        return _facts('min', lo=v, lo_inc=op == '>=')
    if op in ('!=', '<>'):
        return _facts('ne', v, v)
    return _facts('eq', v, v)


def _parse_expr(text, drop_commas):
    n = lambda s: to_number(s, drop_commas)  # noqa: E731
    m = _OUT_RE.search(text)
    if m:
        a, b = (m.group(1), n(m.group(2))), (m.group(3), n(m.group(4)))
        if a[0][0] == '>':
            a, b = b, a
        return _facts('outside', a[1], b[1], '=' in a[0], '=' in b[0]), m
    m = _BAND_RE.search(text)
    if m:
        lo, hi = n(m.group(1)), n(m.group(4))
        li, hi_i = '=' in m.group(2), '=' in m.group(3)
        if m.group(2)[0] == '>':
            lo, hi, li, hi_i = hi, lo, hi_i, li
        return _facts('band', lo, hi, li, hi_i), m
    m = _ONE_RE.search(text)
    if m:
        return _single(m.group(1), n(m.group(2))), m
    m = _ONE_REV_RE.search(text)
    if m:
        return _single(_FLIP.get(m.group(2), m.group(2)), n(m.group(1))), m
    return None, None


def _matches(f, g):
    for k in ('lo', 'hi'):
        if f.get(k) is not None and g.get(k) is not None and not same_number(f[k], g[k]):
            return False
    return True


def parse_text(text, field=None):
    """'Numeric Limit Test, 4.5 <= x <= 4.785, volt, Call ...' -> facts veya None."""
    if not text or 'Numeric Limit Test' not in text:
        return None
    body = text.split('Numeric Limit Test', 1)[1].lstrip(' ,')
    head = re.split(r',?\s*\bCall\b', body, maxsplit=1)[0]
    facts, m = _parse_expr(head, False)
    if facts and field and ',' in m.group(0) and not _matches(facts, field):
        alt, _m = _parse_expr(head, True)   # '1,000' binlik ayirici olabilir
        if alt and _matches(alt, field):
            facts = alt
    if facts:
        rest, expr = head[m.end():], m.group(0).strip()
        # '30*0.98' gibi hesapli limit sayi sayilmaz
        if re.match(r'\s*[*/+\[(-]', rest) or re.search(r'[*/\])]\s*$', head[:m.start()]):
            facts = None
    if not facts:
        expr = head.split(',')[0].strip()
        rest = head[len(expr):]
        if not re.search(r'[<>=]', expr) or not re.search(r'[A-Za-z_]\w*[.\[(]|[*/]|[A-Za-z_]\w{2,}', expr):
            return None
        facts = _facts('band' if re.search(r'x\s*[<>]', expr) and
                       re.search(r'[<>]=?\s*x', expr) else 'symbolic')
        facts['symbolic'] = True
    parts = [p.strip() for p in rest.split(',') if p.strip()]
    unit = next((p for p in parts if unit_info(p)), '')
    if not unit and parts and re.match(r'^[^\s]{1,10}$', parts[0]):
        unit = parts[0]
    info = unit_info(unit) or {}
    facts.setdefault('symbolic', False)
    facts.update(unit=normalize_unit(unit), unit_note=info.get('note', ''),
                 expr=expr, source='aciklama_metni')
    return facts


_CODES = {'GELE': ('band', True, True), 'GELT': ('band', True, False),
          'GTLE': ('band', False, True), 'GTLT': ('band', False, False),
          'LEGE': ('outside', True, True), 'LEGT': ('outside', True, False),
          'LTGE': ('outside', False, True), 'LTGT': ('outside', False, False)}
_ONE_CODES = {'EQ': '==', 'NE': '!=', 'GE': '>=', 'GT': '>', 'LE': '<=', 'LT': '<'}


def from_fields(rec):
    """Yapisal limit alanlari -> facts. TestStand tek yonlu limiti alt alanda tutar."""
    rec = rec or {}
    lo, hi = rec.get('alt_sinir'), rec.get('ust_sinir')
    code = str(rec.get('karsilastirma') or '').strip().upper()
    kos = [k for k in (rec.get('kosullar') or [])
           if isinstance(k, dict) and k.get('value') is not None]
    f = None
    if code in _CODES and lo is not None and hi is not None:
        mode, li, hi_i = _CODES[code]
        f = _facts(mode, lo, hi, li, hi_i)
    elif code in _ONE_CODES and (kos or lo is not None or hi is not None):
        v = kos[0]['value'] if len(kos) == 1 else (lo if lo is not None else hi)
        if v is None:
            v = kos[0]['value']
        f = _single(_ONE_CODES[code], v)
    elif len(kos) == 1:
        f = _single(str(kos[0].get('operator') or '=='), kos[0]['value'])
    elif len(kos) == 2:
        a = {str(k.get('operator') or '')[:1]: k for k in kos}
        if '<' in a and '>' in a:
            f = _facts('band', a['>']['value'], a['<']['value'],
                       '=' in a['>']['operator'], '=' in a['<']['operator'])
    if f is None:
        if lo is not None and hi is not None:
            f = _facts('band', lo, hi)
        elif lo is not None:
            f = _single('>=', lo)
        elif hi is not None:
            f = _single('<=', hi)
        else:
            return None
    info = unit_info(rec.get('birim')) or {}
    f.update(unit=normalize_unit(rec.get('birim')), unit_note=info.get('note', ''),
             symbolic=False)
    return f


def fmt_num(v):
    if v is None:
        return ''
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(f - round(f)) < 1e-12 and abs(f) < 1e15:
        return str(int(round(f)))
    if 1e-6 <= abs(f) < 1e15:
        return ('%.12f' % f).rstrip('0').rstrip('.')
    return '%.12g' % f


def limit_text(f):
    mode, u = f.get('mode'), f.get('unit') or ''
    lo, hi = fmt_num(f.get('lo')), fmt_num(f.get('hi'))
    li = '<=' if f.get('lo_inc', True) else '<'
    hi_i = '<=' if f.get('hi_inc', True) else '<'
    if f.get('symbolic') and f.get('expr'):
        t = '%s %s' % (f['expr'], u)
    elif mode == 'multi':
        t = f.get('expr') or ''
    elif mode == 'band' and li == hi_i == '<=':
        t = '%s - %s %s' % (lo, hi, u)
    elif mode == 'band':
        t = '%s %s x %s %s %s' % (lo, li, hi_i, hi, u)
    elif mode == 'outside':
        t = 'x %s %s veya x %s %s %s' % (li, lo, hi_i.replace('<', '>'), hi, u)
    elif mode == 'max':
        t = '%s %s %s' % (hi_i, hi, u)
    elif mode == 'min':
        t = '%s %s %s' % (li.replace('<', '>'), lo, u)
    elif mode == 'eq':
        t = '= %s %s' % (lo, u)
    elif mode == 'ne':
        t = '!= %s %s' % (lo, u)
    else:
        t = ''
    return t.strip()
