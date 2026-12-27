# -*- coding: utf-8 -*-
"""Test aninda cihazlarin, rolelerin ve kartin son bilinen durumu.

Test akisi, ajanlar baslamadan bir kez yurutme sirasiyla yurunur; bir durum, degisene kadar gecerli
sayilir. Analiz sonucu kullanilmaz, bu yuzden testler birbirini beklemez. Durumu kurallar cikarir.
Kurallarin okuyamadigi adimlari on analizci kart basina bir kez yorumlar (agentic.interpret_states).
Okunamayan durum tahmin edilmez, "belirsiz" yazilir.

Modelsiz deneme:  python -X utf8 agent/device_state.py --card 90000001
"""
import argparse
import hashlib
import json
import os
import re
import sys
from collections import namedtuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import evidence  # noqa: E402

MAX_ALTS, MAX_VISITS = 3, 100000

SUPPLY, GEN, LOAD, RELAY, DIO, CODE = ('güç kaynağı', 'sinyal üreteci', 'elektronik yük', 'röle',
                                       'sayısal giriş/çıkış', 'yazılım')
LONG = {SUPPLY: r'\bg[uü][cç] kayna\w+|\bpower ?suppl\w+',
        GEN: r'\b(?:sinyal|i[sş]aret|fonksiyon|dalga|signal|function|waveform)(?: formu| [sş]ekli)?'
             r' (?:[uü]rete[cç]\w*|generator\w*)',
        LOAD: r'\belektronik y[uü]k\w*|\belectronic load\w*'}
SHORT = {SUPPLY: r'\b(psu|dcps|ps)[ -]?(\d{1,2})\b', GEN: r'\b(awg|fgen|funcgen|siggen|sg(?=\d))[ -]?(\d{0,2})\b',
         LOAD: r'\b(e-?load)[ -]?(\d{0,2})\b', DIO: r'\b(dio)[ -]?(\d{0,2})\b'}
UNIT = r'\s?(?:[kmu]?(?:v|a|hz|w|ohm)\b|%)'
RELAY_NO = r'\b(?:rly|rl|relay|r[oö]le)[ -]?(\d{1,3}(?:\s?[,/]\s?\d{1,3}\b(?!%s))*)\b' % UNIT
RELAY_WORD = r'\br[oö]le\w*|\brelays?\b|\brly\d*\b'
ALL = r'\bt[uü]m\b|\bb[uü]t[uü]n\b|\ball\b|\br[oö]leler|\bkaynaklar|\b[uü]rete[cç]ler|\brelays\b|\bsupplies\b'

READS = r'^(?:measure|read|get|fetch|query|check|verify|compare|wait|log|report|[oö]l[cç]|oku|bekle)'
# Rolede "kapat" kontagi kapatir (baglar), "ac" kontagi acar (keser). Diger cihazlarda "kapat" cikisi kapatir.
TR_OPEN = r'\ba[cç](?:ma|mak|ilir|ilmasi|in|iniz|ar|ilsin)?\b'
TR_CLOSE = r'\bkapat\w*'
ON = (TR_OPEN + r'|\benable\w*|\b(?:output|power|turn|switch|supply) on\b'
      r'|\bon$|\benerji\w* ver|\benerjilendir\w*|\bdevreye al\w*|\bstart\b|\bba[sş]lat\w*')
OFF = (TR_CLOSE + r'|\bdisable\w*|\boff\b|\benerji\w* kes\w*|\bdevreden [cç]ikar\w*|\bstop\b'
       r'|\bshut ?down\b|\bpower down\b|\bdurdur\w*')
JOIN = r'\bba[gğ]la(?!nt)\w*|\bconnect\w*|\bclose\w*'
CUT = r'\bayir\w*|\bdisconnect\w*|\bopen\w*|\bkes\w*'
# "RLY3 ile AWG1'i ac": acilan role mi cihaz mi belli degil
VIA_RELAY = r'\b(?:r[oö]le\w*|rly ?\d+|relay ?\d+|k\d{1,3}) (?:ile|[uü]zerinden)\b'
RESET = r'\breset\w*|\bsifirla\w*|\biniti\w*|\binit\b|\bilklendir\w*'
SET = r'\bset\w*|\bayarla\w*|\bconfigure\w*|\bkonfig\w*|\byapilandir\w*|\bprogramla\w*|\bapply\w*|\buygula\w*|\b[uü]ret\w*|\bgenerate\w*'
TESTS = r'\btest\w*|\bkontrol\w*|\b[oö]l[cç]\w*|\bdo[gğ]rula\w*|\bverify\w*|\bcheck\w*|\bmeasure\w*'
CHIP = (r'\b(fpga|cpld|mcu|cpu|dsp|soc|flash|eeprom|i[sş]lemci|mikroi[sş]lemci|mikrodenetleyici'
        r'|processor|microcontroller)(?:\w{0,3})\b')
CODE_WORD = r'\byazilim\w*|\bfirmware\b|\bsoftware\b|\bbitstream\b|\bkod(?:u|un|unu)?\b'
ERASE = r'\bsil(?:me\w*|in\w*|ir|er)?\b|\berase\w*'
WRITE = r'\by[uü]kle\w*|\bload\w*|\bdownload\w*|\bprogram(?:la\w*|ming)?\b|\bg[uü]ncelle\w*|\bupdate\w*'
SUSPECT = (r'\bg[uü][cç]\b|\benerji\w*|\bpower\b|\banahtar\w*|\bswitch\w*|\bjumper\w*|\b[sş]alter\w*|\bbuton\w*'
           r'|\bkonum\w*|\breset\w*|\bmod(?:u|una|e)?\b|\btak\w*|\bs[oö]k\w*|\bconfigure\w*|\bkonfig\w*')

QTY = re.compile(r'(?<![\w.,+-])([+-]?\d+(?:[.,]\d+)?)\s?([kKmMuµn]?)(Vpp|vpp|Vrms|V|A|Hz|HZ|hz|ohm|Ohm|Ω|W|%)(?![\w])')
QTY_NAME = {'v': 'gerilim', 'vrms': 'gerilim', 'vpp': 'genlik', 'a': 'akım', 'hz': 'frekans', 'ohm': 'direnç',
            'ω': 'direnç', 'w': 'güç', '%': 'doluluk'}
WAVES = ((r'\bsin[uü]s\w*|\bsine\b', 'sinüs'), (r'\bkare\b|\bsquare\b', 'kare dalga'),
         (r'\b[uü][cç]gen\b|\btriangle\b', 'üçgen dalga'), (r'\bramp\b|\btestere\b', 'rampa'),
         (r'\bpuls\w*|\bdarbe\b', 'darbe'))
PARAM_QTY = ((r'offset|ofset', 'ofset', 'V'), (r'ampl|genlik|vpp', 'genlik', 'V'), (r'volt|gerilim', 'gerilim', 'V'),
             (r'curr|akim|limit', 'akım', 'A'), (r'freq|frekans', 'frekans', 'Hz'), (r'duty|doluluk', 'doluluk', '%'),
             (r'wave|shape|dalga', 'dalga biçimi', ''))

Op = namedtuple('Op', 'kind name ch op settings links src ai all', defaults=((), (), '', False, False))
# by: kod yuklenirken acik olan kaynaklar; bunlardan biri kapanirsa kod kaybolmus olabilir
Alt = namedtuple('Alt', 'out out_src settings note ai by', defaults=(None, '', (), '', False, ()))
WARN = '!'


def low(s):
    """Turkce kucuk harf; i/ı tek harfe iner. 'AC' (alternatif) ile 'Aç' karismasin."""
    s = re.sub(r'\bAC\b', 'altakim', str(s or '')).replace('_', ' ')
    return re.sub(r'\s+', ' ', s.replace('İ', 'i').replace('I', 'i').lower().replace('ı', 'i')).strip()


def _words(call):
    return low(re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', str(call or '')))


def _has(rx, text):
    return bool(re.search(rx, text))


def info(step):
    """Adimin kurallarca okunan alanlari."""
    mod = step.get('module') or {}
    call, file = mod.get('sekans') or mod.get('fonksiyon') or '', mod.get('dosya_yolu') or ''
    action = str(step.get('aciklama_metni') or '')
    if not call:
        m = re.search(r'\bCall\s+(.+?)\s+in\s+(\S.*?)\s*$', action)
        call, file = (m.group(1), m.group(2)) if m else ('', file)
    file = re.sub(r'\.\w+$', '', re.split(r'[\\/]', file)[-1])
    params = [(str(p.get('ad') or ''), p.get('deger')) for p in mod.get('parametreler') or []
              if isinstance(p, dict) and p.get('deger') not in (None, '')]
    return {'desc': str(step.get('description') or ''), 'call': str(call), 'file': file,
            'params': params, 'action': action}


def _literal(v):
    """(deger, sabit mi): 'Locals.X' gibi ifadelerin degeri akistan okunamaz."""
    s = str(v).strip()
    if len(s) > 1 and s[0] == s[-1] and s[0] in '"\'':
        return s[1:-1], True
    return s, not re.search(r'[A-Za-z_]\w*\.[A-Za-z_]|[()\[\]]', s)


def source(step):
    d = re.sub(r'\s+', ' ', str(step.get('description') or step.get('aciklama_metni') or '')).strip()[:70]
    if step.get('step_id'):
        return "%s '%s'" % (step['step_id'], d)
    return "'%s' (%s)" % (d, step.get('sekans_adi') or 'numarasız adım')


def signature(step):
    i = info(step)
    raw = json.dumps([i['desc'], i['action'], i['call'], i['file'], i['params'], _message(step)],
                     ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]


def _message(step):
    """Operatore cikan iletinin metni (varsa)."""
    rows = [str(v) for k, v in (step.get('ozellikler') or {}).items()
            if re.search(r'message|prompt|title|button', str(k), re.I) and isinstance(v, str) and v.strip()]
    return ' | '.join(rows)[:600]


def step_text(step):
    """On analizciye giden ve alintisi denetlenen metin."""
    i = info(step)
    parts = [('ad', i['desc']), ('islem', i['action']), ('ileti', _message(step)),
             ('ifade', (step.get('ayarlar') or {}).get('ifade')),
             ('parametre', ', '.join('%s=%s' % p for p in i['params']))]
    if i['call'] and i['call'] not in i['action']:
        parts.append(('cagri', '%s / %s' % (i['call'], i['file'])))
    return {k: re.sub(r'\s+', ' ', str(v)).strip()[:600] for k, v in parts if v}


class Reader:
    """Adimlari durum degisikligine cevirir. Cihaz adlari akistan ogrenilir, koda yazilmaz."""

    def __init__(self, steps, notes=None):
        self.notes = notes or {}
        self.known = {}                 # tur -> {numara: ad}
        for s in steps:
            i = info(s)
            for text in (low(i['desc']), low(i['file'])):
                for kind, rx in SHORT.items():
                    for m in re.finditer(rx, text):
                        name = (m.group(1) + m.group(2)).upper()
                        self.known.setdefault(kind, {}).setdefault(name, m.group(2))
        self.chips = {m.group(1).upper() for s in steps
                      for m in re.finditer(CHIP, low(s.get('description')))}
        self.cache = {}

    def _name(self, kind, num, short=''):
        """Uzun adi ('Güç Kaynağı 1') akistaki kisa ada (PS1) baglar; tek aday yoksa oldugu gibi."""
        known = self.known.get(kind) or {}
        if short and kind != SUPPLY:
            return short
        same = [n for n, d in known.items() if not num or d == num]
        if (short and same) or len(same) == 1:
            return same[0]
        return short or (kind[0].upper() + kind[1:] + (' ' + num if num else ''))

    def devices(self, text):
        """[(tur, ad, baslangic)]"""
        out = []
        for kind, rx in SHORT.items():
            out += [(kind, self._name(kind, m.group(2), (m.group(1) + m.group(2)).upper()), m.start())
                    for m in re.finditer(rx, text)]
        for kind, rx in LONG.items():
            for m in re.finditer(rx, text):
                n = re.match(r'[ -]?(\d{1,2})\b(?!%s)' % UNIT, text[m.end():])
                out.append((kind, self._name(kind, n.group(1) if n else ''), m.start()))
        seen, rows = set(), []
        for r in sorted(out, key=lambda x: x[2]):
            if r[:2] not in seen:
                seen.add(r[:2])
                rows.append(r)
        return rows

    def read(self, step):
        """(degisiklikler, olcum mu, okunamadi mi)"""
        k = id(step)
        if k not in self.cache:
            ops, measured, open_ = self._read(step)
            note = self.notes.get(signature(step)) if open_ else None
            if note is not None:
                ops, open_ = [self._noted(c, step) for c in note.get('changes') or []], bool(note.get('unclear'))
            self.cache[k] = (ops, measured, open_)
        return self.cache[k]

    def _noted(self, c, step):
        """On analizcinin yorumladigi degisiklik."""
        t = low(c['target'])
        dev = self.devices(t)
        num = re.search(RELAY_NO, t)
        kind, name = c.get('kind') or 'diğer', c['target']
        if num:
            kind, name = RELAY, 'RLY' + num.group(1)
        elif dev and not _has(RELAY_WORD, t):
            kind, name = dev[0][:2]
        elif _has(RELAY_WORD, low(kind)):
            kind = RELAY
        elif _has(r'g[uü][cç]|besleme|supply', low(kind)):
            kind = SUPPLY
        op = c['op']
        if kind == RELAY and op in ('on', 'off'):
            op = '?'                    # rolede acik/kapali ters anlasilabilir; tahmin edilmez
        elif kind in (SUPPLY, GEN, LOAD, DIO):
            op = {'connect': 'on', 'cut': 'off'}.get(op, op)
        return Op(kind, name, '', op, tuple(sorted((c.get('settings') or {}).items())),
                  tuple(c.get('links') or ()), source(step), True)

    def _read(self, step):
        i, tip = info(step), str(step.get('tip') or '')
        desc, call, src = low(i['desc']), _words(i['call']), source(step)
        if _has(READS, call) or tip.startswith('NI_'):
            return [], _has(READS, call) and 'wait' not in call, False
        setter = _has('|'.join((SET, ON, OFF, JOIN, CUT, RESET, WRITE, ERASE)), call)
        if tip == 'NumericLimitTest' and not setter:
            return [], True, False
        text = desc + ' ' + call
        found, in_file = self.devices(desc), self.devices(low(i['file']))
        if not found and not in_file and (_has(CHIP, text) or _has(CODE_WORD, text)):
            r = self._code(i, desc, call, src)
            if r is not None:
                return r
        relay = _has(RELAY_WORD, desc) or _has(RELAY_WORD, low(i['file'])) or _has(RELAY_WORD, call)
        op = self._op(i, desc, call, relay)
        # adinda yalniz test/kontrol gecen adim durum degistirmis sayilmaz
        if not setter and not self._param_op(i, relay) and _has(TESTS, desc):
            return [], False, bool(op and (relay or found or in_file))
        if _has(ALL, desc) or re.search(r'\ball\b', call):
            kinds = [RELAY] if relay else [k for k in LONG if _has(LONG[k], desc)] or \
                [d[0] for d in in_file] or ([SUPPLY, GEN, LOAD] if _has(r'cihazlar', desc)
                                            and not _has(r'[oö]l[cç][uü]m cihaz', desc) else [])
            if kinds and op:
                return [Op(k, '*', '', op, src=src, all=True) for k in dict.fromkeys(kinds)], False, False
        if relay:
            return self._relay(i, desc, op, found, src)
        targets = [d for d in in_file if re.search(r'\d$', d[1])] or found or in_file
        if not targets and op and op != '!' and re.fullmatch(r'[A-Za-z]{1,12}\d{1,2}', i['file']):
            targets = [('cihaz', i['file'], 0)]      # turu taninmayan ama ne yaptigi acik cihaz
        if not targets:
            external = bool(i['call'] or tip in ('MessagePopup', 'CallExecutable'))
            return [], False, external or (tip != 'Statement' and _has(SUSPECT, text)) or \
                (tip == 'Statement' and bool(op) and _has(SUSPECT, text))
        ch = self._channel(i, desc)
        out, unread = [], False
        for n, (kind, name, pos) in enumerate(targets):
            part = i['desc']
            if targets is found and len(found) > 1:     # "PS1 5V, PS2 12V": deger, ardindan geldigi cihazin
                part = low(i['desc'])[pos:found[n + 1][2] if n + 1 < len(found) else None]
                part = re.sub(r'(\d\s?[km]?)(v|a)\b', lambda m: m.group(1) + m.group(2).upper(), part)
            sets = self._settings(i, part, op, setter)
            o = op
            if not o:
                if not _has(SET, text):
                    o, unread = '?', True
                else:
                    o = 'set'
                    sets = sets or (('ayar', 'değeri adımda yazmıyor'),)
            out.append(Op(kind, name, ch, o, sets, src=src))
        return out, False, unread

    def _code(self, i, desc, call, src):
        votes = {'erase' if _has(ERASE, t) else 'load' if _has(WRITE, t) else '' for t in (desc, call)} - {''}
        if not votes:
            return None
        if _has(r'\bkontrol\w*|\bdo[gğ]rula\w*|\bverify\w*|\bcheck\w*|\bs[uü]r[uü]m\w*|\bversion\b', desc):
            return [], False, True
        m = re.search(CHIP, desc) or re.search(CHIP, call)
        name = m.group(1).upper() if m else next(iter(self.chips)) if len(self.chips) == 1 else 'Kart yazılımı'
        op = votes.pop() if len(votes) == 1 else '!'
        file = next((_literal(v)[0] for n, v in i['params'] if _has(r'file|dosya|path|image|bitstream|firmware', _words(n))), '')
        return [Op(CODE, name, '', op, (('dosya', file),) if file and op == 'load' else (), src=src)], False, False

    def _relay(self, i, desc, op, found, src):
        links = tuple(d[1] for d in found) or tuple(
            d[1] for _n, v in i['params'] for d in self.devices(low(v)))
        names, unknown = [], False
        # RLY1.seq cogu zaman surucunun adidir: role parametrede yaziyorsa dosya adina bakilmaz
        for t in [desc] + [low(v) for _n, v in i['params']] + ([] if i['params'] else [low(i['file'])]):
            for m in re.finditer(RELAY_NO, t):
                names += ['RLY' + n.lstrip('0') for n in re.findall(r'\d+', m.group(1))]
            names += [m.upper() for m in re.findall(r'\bk\d{1,3}\b', t)]
            if names:
                break
        if not names:
            for n, v in i['params']:
                if _has(r'relay|rly|r[oö]le|switch|channel|kanal|\bno\b|num|index|\bid\b', _words(n)):
                    val, fixed = _literal(v)
                    if fixed and re.fullmatch(r'\d{1,3}', val):
                        names.append('RLY' + val)
                    unknown = unknown or not fixed
        if not names:
            before = []
            for w in i['desc'].split():
                if _has(RELAY_WORD, low(w)):
                    break
                if not _has('|'.join((ON, OFF, JOIN, CUT, SET)), low(w)) and low(w) not in ('ile', 've', 'the'):
                    before = (before + [w])[-3:]
            else:
                before = []
            if links:
                names = ['%s rölesi' % ' ve '.join(links)]
            elif before:
                names = ['%s rölesi' % ' '.join(before)]
        if not names:
            return [Op(RELAY, '', '', '?', src=src)], False, True
        return [Op(RELAY, n, '', op or '?', links=links, src=src) for n in dict.fromkeys(names)], False, not op

    def _param_op(self, i, relay):
        votes = set()
        for n, v in i['params']:
            name, (val, _f) = _words(n), _literal(v)
            if relay and val.lower() in ('open', 'close', 'closed'):
                votes.add('cut' if val.lower() == 'open' else 'connect')
                continue
            on = {'true': 1, '1': 1, 'on': 1, 'high': 1, 'false': 0, '0': 0, 'off': 0, 'low': 0}.get(val.lower())
            if on is None:
                continue
            if relay and _has(r'\bopen', name):
                on = 1 - on
            elif not _has(r'output|\binput\b|enable|state|\bon\b|\bclose|connect|durum|[cç]iki[sş]', name) and \
                    not (_has(SHORT[DIO], low(i['file'])) and _has(r'value|level|de[gğ]er|seviye', name)):
                continue
            votes.add(('connect' if on else 'cut') if relay else ('on' if on else 'off'))
        return votes.pop() if len(votes) == 1 else '!' if votes else ''

    def _op(self, i, desc, call, relay):
        p = self._param_op(i, relay)
        if p:
            said = self._relay_votes(desc) if relay else set()
            return '!' if said and said != {p} else p
        votes = set()
        for t in (desc, call):
            v = self._relay_votes(t) if relay else \
                ({'on'} if _has(ON, t) else set()) | ({'off'} if _has(OFF, t) else set())
            if not v and _has(RESET, t):
                v = {'reset'}
            votes |= v
        votes = votes - {'reset'} or votes
        return votes.pop() if len(votes) == 1 else '!' if votes else ''

    @staticmethod
    def _relay_votes(t):
        opens, closes = _has(TR_OPEN, t), _has(TR_CLOSE, t)
        if _has(VIA_RELAY, t):
            opens = closes = False
        rest = re.sub('%s|%s' % (TR_OPEN, TR_CLOSE), ' ', t)
        cut = opens or _has(CUT, rest) or _has(OFF, rest)
        join = closes or _has(ON, rest) or (_has(JOIN, rest) and not _has(r'\bayir|\bkes', rest))  # "bağlantısını kes"
        return ({'cut'} if cut else set()) | ({'connect'} if join else set())

    @staticmethod
    def _channel(i, desc):
        for n, v in i['params']:
            if _has(r'\bchannel|\bkanal|\bline\b|\bhat\b', _words(n)):
                return _literal(v)[0]
        m = re.search(r'\b(?:kanali?|channel|ch|hat|line)[ -]?(\d{1,2}|[a-d])\b', desc) or \
            re.search(r'\b(\d{1,2})\. ?kanal', desc)
        return m.group(1).upper() if m else ''

    @staticmethod
    def _settings(i, part, op, setter):
        out = {}
        for num, pre, unit in QTY.findall(part):
            out.setdefault(QTY_NAME[unit.lower()], '%s %s%s' % (num.replace(',', '.'), pre, unit))
        for rx, name in WAVES:
            if _has(rx, low(part)):
                out['dalga biçimi'] = name
        for n, v in i['params']:
            for rx, name, unit in PARAM_QTY:
                if _has(rx, _words(n)):
                    val, fixed = _literal(v)
                    if not fixed:
                        # adimin adinda yazan deger, okunamayan parametreden daha bilgilidir
                        out.setdefault(name, 'akıştan okunamıyor (%s)' % val)
                    elif re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?', val):
                        given = ('%s %s' % (val, unit)).strip()
                        if name in out and not _same_value(out[name], given):
                            given = 'belirsiz (adında %s, çağrısında %s)' % (out[name], val)
                        out[name] = given if name not in out or given.startswith('belirsiz') else out[name]
                    elif not unit:
                        out[name] = next((w for rx2, w in WAVES if _has(rx2, low(val))), val)
                    break
        return tuple(sorted(out.items()))


def _same_value(a, b):
    """'1 kHz' ile '1000 Hz' ayni degerdir."""
    def num(x):
        m = re.match(r'([+-]?[\d.,]+(?:[eE][+-]?\d+)?) ?([kKmMuµn]?)', x)
        try:
            return float(m.group(1).replace(',', '.')) * {
                'k': 1e3, 'K': 1e3, 'M': 1e6, 'm': 1e-3, 'u': 1e-6, 'µ': 1e-6, 'n': 1e-9}.get(m.group(2), 1)
        except (AttributeError, ValueError):
            return None
    x, y = num(a), num(b)
    return x is not None and y is not None and abs(x - y) <= 1e-6 * max(abs(x), abs(y))


FLOW_OPEN = {'NI_Flow_If': 'if', 'NI_Flow_Select': 'select', 'NI_Flow_Case': 'case', 'NI_Flow_For': 'loop',
             'NI_Flow_ForEach': 'loop', 'NI_Flow_While': 'loop', 'NI_Flow_DoWhile': 'loop'}


def _tree(steps):
    """Kosul ve donguleri ic ice bloklara cevirir: adim | ('if', dallar, else var mi) | ('loop', govde)"""
    ends = sum(s.get('tip') == 'NI_Flow_End' for s in steps)
    opens = [s for s in steps if s.get('tip') in FLOW_OPEN]
    case_ends = ends >= len(opens)          # her Case'in kendi End'i var mi
    root, stack = [], []

    def body():
        return stack[-1]['branches'][-1] if stack else root

    def close():
        b = stack.pop()
        if b['t'] == 'loop':
            body().append(('loop', b['branches'][0]))
        elif b['t'] == 'case':
            stack[-1]['branches'].append(b['branches'][0]) if stack else root.extend(b['branches'][0])
        else:
            body().append(('if', b['branches'], b['other']))
    grp = None
    for s in steps:
        if s.get('grup') != grp:
            while stack:
                close()
            grp = s.get('grup')
        tip = s.get('tip')
        if tip in FLOW_OPEN:
            t = FLOW_OPEN[tip]
            if t == 'case' and stack and stack[-1]['t'] == 'case' and not case_ends:
                close()
            stack.append({'t': t, 'branches': [[]], 'other': False})
        elif tip in ('NI_Flow_ElseIf', 'NI_Flow_Else') and stack:
            stack[-1]['branches'].append([])
            stack[-1]['other'] |= tip == 'NI_Flow_Else'
        elif tip == 'NI_Flow_End':
            if stack and stack[-1]['t'] == 'case' and not case_ends:
                close()
            if stack:
                close()
        else:
            body().append(s)
    while stack:
        close()
    return root


def _dedupe(alts):
    seen = {}
    for a in alts:
        seen[(a.out, tuple((n, v) for n, v, _s in a.settings), bool(a.note))] = a
    rows = list(seen.values())
    return tuple(rows) if len(rows) <= MAX_ALTS else (Alt('?', 'birden çok adım'),)


def merge(a, b):
    """Iki olasi durum: ayni olan kesin kalir, farkli olan iki secenekli olur."""
    out = {}
    for k in list(a) + [k for k in b if k not in a]:
        if k == WARN:
            out[k] = tuple(dict.fromkeys(a.get(k, ()) + b.get(k, ())))
        else:
            out[k] = a[k] if a.get(k) == b.get(k) else _dedupe(a.get(k, (Alt(),)) + b.get(k, (Alt(),)))
    return out


def _only_pass(expr):
    """Onkosul yalniz 'onceki adim gecti' mi? Liste zaten testlerin gectigi akisi anlatir."""
    e = low(expr)
    return ('id#' in e or 'status' in e) and not re.search(r'fail|error|!|<>|\bnot\b|\|\||\bor\b', e)


class Timeline:
    def __init__(self, card, notes=None):
        self.steps = evidence.full_steps(card)
        self.card, self.reader = card, Reader(self.steps, notes)
        self.by_seq, self.trees, self.snap, self.inside, self.links = {}, {}, {}, {}, {}
        for s in self.steps:
            self.by_seq.setdefault(evidence._seq(s), []).append(s)
        for q, rows in self.by_seq.items():
            self.trees[q] = _tree(sorted(rows, key=lambda x: x.get('order') or 0))
        for s in self.steps:
            for op in self.reader.read(s)[0]:
                if op.kind == RELAY and op.links:
                    self.links.setdefault(op.name, set()).update(op.links)
        self.visits, self.logs, self.active = 0, [], []
        self.any = any(self.reader.read(s)[0] or self._suspect(s) for s in self.steps)
        if self.any:
            self._run()

    def _run(self):
        called = evidence._exec_index(self.card)['caller']
        roots = sorted((q for q in self.by_seq if q not in called),
                       key=lambda q: (q != 'MainSequence', min(x.get('order') or 0 for x in self.by_seq[q])))
        state = {}
        for n, q in enumerate(roots):
            if n and roots[0] == 'MainSequence':
                state = {WARN: ('%s sekansını çağıran adım bulunamadı; önceki durum bilinmiyor.' % q,)}
            state = self._seq(q, state)

    def _suspect(self, s):
        """Okunamayan ve durumu degistirmis olabilecek adim."""
        ops, _m, unread = self.reader.read(s)
        if not unread:
            return False
        if self.reader.notes.get(signature(s)) is not None:
            return True
        t = low(' '.join(step_text(s).values()))
        return bool(ops) or _has(SUSPECT, t) or _has(RELAY_WORD, t) or bool(self.reader.devices(t))

    def _seq(self, q, state):
        if q in self.active:
            return state
        self.active.append(q)
        state = self._body(self.trees.get(q) or [], state)
        self.active.pop()
        return state

    def _body(self, nodes, state):
        for n in nodes:
            if isinstance(n, dict):
                state = self._step(n, state)
            elif n[0] == 'loop':        # ilk turdan sonraki turlar, govdenin son durumuyla baslar
                state = self._body(n[1], state)
                if self.visits < MAX_VISITS:
                    state = self._body(n[1], state)
            else:
                ends = [self._body(b, state) for b in n[1]]
                out = ends[0]
                for e in ends[1:] + ([] if n[2] else [state]):
                    out = merge(out, e)
                state = out
        return state

    def _step(self, s, state):
        self.visits += 1
        k = id(s)
        if s.get('step_id') or s.get('tip') == 'NumericLimitTest':
            self.snap[k] = merge(self.snap[k], state) if k in self.snap else state
        if re.sub(r'\s', '', str((s.get('ozellikler') or {}).get('Mode') or '')) in ('Skip', 'ForcePass', 'ForceFail'):
            return state
        before, (ops, measured, _u) = state, self.reader.read(s)
        for log in self.logs:
            if measured:
                log.append('ölçüm: %s' % re.sub(r'\s+', ' ', str(s.get('description') or ''))[:60])
        target = evidence._step_call_target(s, self.by_seq)
        changed = False
        if target and target != evidence._seq(s):
            numbered = s.get('step_id') and not evidence.is_container_step(self.card, s)
            self.logs.append([])
            state = self._seq(target, state)
            log = self.logs.pop()
            changed = any(not x.startswith('ölçüm') for x in log)
            if numbered and changed:
                self.inside[k] = log
        if not changed and not (s.get('step_id') and evidence.is_container_step(self.card, s)):
            if self._suspect(s) and not any(op.name for op in ops):
                w = '%s adımının durumu nasıl değiştirdiği okunamadı.' % source(s)
                state = dict(state)
                state[WARN] = tuple(x for x in state.get(WARN, ()) if x != w) + (w,)
            for op in ops:
                state = self._apply(op, state)
                for log in self.logs:
                    log.append('%s: %s' % (self._title(op.kind, op.name, op.ch), _alt_text(op.kind, _do(op, Alt()))))
        expr = evidence._precond_expr(s)
        if expr and state is not before and not _only_pass(expr):
            state = merge(before, state)
        return state

    @staticmethod
    def _title(kind, name, ch):
        if name == '*':
            return 'Tüm %s' % {RELAY: 'röleler', SUPPLY: 'güç kaynakları', GEN: 'sinyal üreteçleri',
                               LOAD: 'elektronik yükler'}.get(kind, kind)
        return '%s%s' % (name, ' kanal %s' % ch if ch else '')

    def _apply(self, op, state):
        state = dict(state)
        if not op.name:
            return state
        key = (op.kind, op.name, op.ch)
        if op.all:
            keys = [k for k in state if k != WARN and k[0] == op.kind] + [key]
        elif not op.ch and op.op in ('on', 'off', 'reset'):
            keys = [k for k in state if k != WARN and k[:2] == key[:2]] or [key]
        else:
            keys = [key]
        for k in dict.fromkeys(keys):
            old = state.get(k) or state.get((op.kind, op.name, '')) or state.get((op.kind, '*', '')) or (Alt(),)
            state[k] = _dedupe(_do(op, a) for a in old)
        if op.kind == CODE and op.op == 'load':
            on = tuple(k for k, v in state.items() if k != WARN and k[0] == SUPPLY and any(a.out == 'on' for a in v))
            state[key] = tuple(a._replace(by=on) for a in state[key])
        if op.kind == SUPPLY and op.op == 'off':
            for k in [k for k in state if k != WARN and k[0] == CODE]:
                state[k] = tuple(a._replace(note=op.src) if a.out == 'load' and (not a.by or set(a.by) & set(keys))
                                 else a for a in state[k])
        return state

    # --- testin gorecegi liste

    def of(self, step):
        state = self.snap.get(id(step))
        if state is None or not self.any:
            return None
        rows = []
        for k, alts in state.items():
            if k == WARN:
                continue
            kind, name, ch = k
            row = {'cihaz': self._title(kind, name, ch), 'tur': kind,
                   'durum': _alt_text(kind, alts[0]) if len(alts) == 1 else
                   'belirsiz; koşula veya tekrara göre değişir: ' + ' YA DA '.join(_alt_text(kind, a) for a in alts),
                   'kaynak': list(dict.fromkeys(
                       x for a in alts for x in [a.out_src] + [src for _n, _v, src in a.settings] if x))[:3]}
            if kind == RELAY and self.links.get(name):
                row['bagladigi'] = sorted(self.links[name])
            if any(a.ai for a in alts):
                row['yorumlayan'] = 'yapay zeka (ön analizci)'
            rows.append(row)
        warn = list(state.get(WARN, ()))
        if len(warn) > 3:
            warn = ['Daha önce %d adım daha okunamadı.' % (len(warn) - 3)] + warn[-3:]
        out = {'cihazlar': rows, 'sonuc': self._reach(state), 'test_icinde': self.inside.get(id(step), [])[:15],
               'uyari': warn}
        return {k: v for k, v in out.items() if v} or None

    def _reach(self, state):
        """Role ile bagladigi cihaz birlikte: cikis karta ulasiyor mu?"""
        by_dev = {}
        for k, alts in state.items():
            if k != WARN and k[0] == RELAY:
                for d in self.links.get(k[1], ()):
                    by_dev.setdefault(d, []).append((k[1], alts[0].out if len(alts) == 1 else '?'))
        out = []
        for dev, relays in sorted(by_dev.items()):
            alts = [a for k, v in state.items() if k != WARN and k[1] == dev for a in v]
            outs = {a.out for a in alts}
            names, st = ', '.join(r for r, _o in relays), {o for _r, o in relays}
            if outs == {'off'}:
                out.append('%s çıkışı kapalı; rölesinin (%s) durumu bu yüzden karta sinyal vermez.' % (dev, names))
            elif st == {'cut'}:
                out.append('%s%s, ama rölesinin bağlantısı kesik (%s): bu yoldan karta ulaşmıyor.' % (
                    dev, ' çıkışı açık' if outs == {'on'} else ' ayarlı' if alts else '', names))
            elif st == {'connect'} and outs == {'on'}:
                out.append('%s çıkışı açık ve %s üzerinden bağlı.' % (dev, names))
            elif alts or '?' in st:
                out.append('%s karta ulaşıyor mu belirsiz (röle: %s).' % (dev, names))
        return out


def _do(op, a):
    """Degisikligi tek bir olasi duruma uygular."""
    sets = {n: (v, s) for n, v, s in a.settings}
    if op.op in ('reset', 'load', 'erase'):
        sets = {}
    if set(dict(op.settings)) - {'ayar'}:
        sets.pop('ayar', None)
    sets.update({n: (v, op.src) for n, v in op.settings})
    rows = tuple(sorted((n, v, s) for n, (v, s) in sets.items()))
    if op.op == 'set':
        return a._replace(settings=rows, ai=a.ai or op.ai)
    return Alt(op.op, op.src, rows, '', op.ai)


OUT_TEXT = {'on': 'çıkış açık', 'off': 'çıkış kapalı', 'connect': 'bağlı', 'cut': 'bağlantı kesik',
            'load': 'kod yüklü', 'erase': 'kod silinmiş', '?': 'belirsiz (adımın ne yaptığı okunamadı)',
            '!': 'belirsiz (adımın adı ile yaptığı çağrı çelişiyor)',
            'reset': 'sıfırlandı, sonraki hâli yazmıyor'}


def _alt_text(kind, a):
    if a.out is None and not a.settings:
        return 'akışta henüz ayarlanmamış'
    parts = [('%s %s' % (n, v)) if n != 'durum' else v for n, v, _s in a.settings]
    if a.out:
        t = OUT_TEXT[a.out]
        if kind == DIO and a.out in ('on', 'off'):
            parts.append({'on': 'yüksek (HIGH)', 'off': 'düşük (LOW)'}[a.out])
        else:
            parts.append(t if kind in (SUPPLY, GEN, LOAD) or a.out not in ('on', 'off') else
                         {'on': 'açık', 'off': 'kapalı'}[a.out])
    elif kind in (SUPPLY, GEN, LOAD):
        parts.append('çıkışının açık olup olmadığı yazmıyor')
    if a.note:
        parts.append('sonra güç kesildi (%s); kodun kalıcı olup olmadığı belirsiz' % a.note)
    return ', '.join(parts)


# --- disariya acik

notes_loader = None      # agentic baglar: kart -> {imza: on analizci yorumu}
_TIMELINES = {}


def timeline(card):
    obj, card = evidence.card_obj(card), str(card)
    hit = _TIMELINES.get(card)
    if hit is None or hit[0] is not obj:
        notes = notes_loader(card) if notes_loader else None
        hit = _TIMELINES[card] = (obj, Timeline(card, notes))
    return hit[1]


def forget(card):
    _TIMELINES.pop(str(card), None)


def for_test(card, step, numeric=None):
    """Testin olcumu baslamadan hemen onceki durum; akista durum degistiren adim yoksa None."""
    # olcum ayri bir numarasiz adimdaysa role arada geri alinmis olabilir: olcum anina bakilir
    at = numeric if numeric is not None and not numeric.get('step_id') else step
    out = timeline(card).of(at) or (timeline(card).of(step) if at is not step else None)
    inside = timeline(card).inside.get(id(step))
    if inside and at is not step:
        out = dict(out or {}, test_icinde=inside[:15])
    return out


def unread_steps(card):
    """Kurallarin okuyamadigi adimlar, tekrarsiz: [(imza, adim)]."""
    reader, rows = Reader(evidence.full_steps(card)), {}
    local = {evidence._seq(s) for s in evidence.full_steps(card)}
    for s in sorted(evidence.full_steps(card), key=lambda x: evidence.run_rank(card, x)):
        if reader.read(s)[2] and not evidence._step_call_target(s, local):
            rows.setdefault(signature(s), s)
    return list(rows.items())


def device_names(card):
    """Kurallarin akista gordugu adlar; on analizci ayni cihaza ayni adi versin diye."""
    tl = timeline(card)
    return sorted({op.name for s in tl.steps for op in tl.reader.read(s)[0] if op.name not in ('', '*')})


def common(rows):
    """Blok parcasinda ortak liste: butun testlerde ayni olan satirlar bir kez yazilir."""
    have = [r for r in rows if r]
    if len(rows) < 2 or len(have) < len(rows):
        return [], rows
    same = [d for d in rows[0].get('cihazlar') or [] if all(d in (r.get('cihazlar') or []) for r in rows)]
    return same, [{k: v for k, v in dict(r, cihazlar=[d for d in r.get('cihazlar') or []
                                                      if d not in same]).items() if v} for r in rows]


def main():
    ap = argparse.ArgumentParser(description='Her testte cihazlarin son bilinen durumu (model kullanmaz)')
    ap.add_argument('--card', required=True)
    ap.add_argument('--test', default=None, help='yalniz bu test numarasi')
    args = ap.parse_args()
    import agentic  # noqa: F401  (kayitli on analizci yorumlarini baglar)
    for sp in evidence.occurrence_specs(args.card):
        if args.test and sp['test'] != args.test:
            continue
        step = evidence.find_occurrence(args.card, sp['key'])
        st = for_test(args.card, step, evidence.numeric_sibling(args.card, step))
        print('\n%s %s' % (sp['test'], sp['description']))
        for d in (st or {}).get('cihazlar') or []:
            print('   %s: %s   <- %s%s' % (d['cihaz'], d['durum'], '; '.join(d['kaynak']),
                                           '   [yapay zeka yorumu]' if d.get('yorumlayan') else ''))
        for k in ('sonuc', 'test_icinde', 'uyari'):
            for x in (st or {}).get(k) or []:
                print('   %s: %s' % (k, x))
        if not st:
            print('   durum değiştiren adım yok')
    rows = unread_steps(args.card)
    print('\nKuralların okuyamadığı %d farklı adım (ön analizci yorumlar):' % len(rows))
    for _sig, s in rows:
        print('   %s' % source(s))
    return 0


if __name__ == '__main__':
    sys.exit(main())
