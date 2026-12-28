# -*- coding: utf-8 -*-
"""Kart semasi + test akisi yukleyici (evidence.py tarafindan kullanilir).

Yalnizca ``data/analyzedschems/<kart>_analyzedschems.json`` ve
``data/testseqs/<kart>_full.json`` dosyalarini okur ve ``AnCard`` nesnesine
donusturur. Bu dosya sentetik DEMO-01 karti icin sadeleştirilmis ceviricidir.
"""
import io
import json
import os
import re

SEED = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(SEED))
TP_RE = re.compile(r'^(?:TP\d{1,5}|T\d{3,5})$')
IC_TYPES = ('Logic', 'IC', 'Regulator', 'Analog', 'Microcontroller', 'Processor',
            'FPGA', 'DSP', 'Memory', 'Sensor', 'ADC', 'DAC', 'Oscillator')
PARALLEL_TYPES = ('Capacitor', 'Diode', 'TVS', 'Zener')


def _clean(s):
    return s or ''


_TYPE_WORDS = (('regülat', 'Regulator'), ('konnekt', 'Connector'), ('diyot', 'Diode'),
               ('direnç', 'Resistor'), ('kondansat', 'Capacitor'), ('bobin', 'Inductor'),
               ('transist', 'Transistor'), ('mosfet', 'Transistor'), ('ferrit', 'Ferrite'),
               ('karşılaştır', 'Comparator'), ('test nokta', 'TestPoint'))


def _type(c):
    """Turkce tur adina kodun tanidigi Ingilizce karsiligi ekler."""
    t = str(c.get('type') or '')
    if not t and c.get('category') in ('connector', 'test_point'):
        return {'connector': 'Connector', 'test_point': 'TestPoint'}[c['category']]
    for word, eng in _TYPE_WORDS:
        if word in t.lower() and eng.lower() not in t.lower():
            return '%s (%s)' % (t, eng)
    return t


def schematic_path(card):
    """<kart>_analyzedschems.json; yoksa sematik analiz uygulamasinin cikti adlari."""
    d = os.path.join(ROOT, 'data', 'analyzedschems')
    for name in ('%s_analyzedschems.json' % card, '%s_merged_analiz.json' % card):
        if os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    found = sorted(f for f in (os.listdir(d) if os.path.isdir(d) else [])
                   if f.startswith('%s_' % card) and f.endswith('_analiz.json'))
    if len(found) == 1:
        return os.path.join(d, found[0])
    raise FileNotFoundError('%s icin %s' % (card, 'birden fazla sematik analiz var: %s' % found
                                            if found else 'sematik analiz dosyasi yok: %s' % d))


def _fmt(v):
    if v is None:
        return ''
    if isinstance(v, float):
        s = ('%.6f' % v).rstrip('0').rstrip('.')
        return s.replace('.', ',')
    return str(v).replace('.', ',')


class AnCard:
    """Kartin sema ve test akisi gorunumu (evidence.py icin salt okunur)."""

    GND_CAND = ('GROUND', '/GND', 'GND', '/PWR_RTN', '/AGND')

    def __init__(self, card, an=None, full=None):
        """an ve full verilirse dosya okunmaz (yeni kart eklenirken icerik denetimi)."""
        self.card = card
        self.an = an if an is not None else json.load(io.open(
            schematic_path(card), encoding='utf-8'))
        self.full = full if full is not None else json.load(io.open(
            os.path.join(ROOT, 'data', 'testseqs',
                         '%s_full.json' % card), encoding='utf-8'))
        self.comp = {}
        self.nets = {}
        for c in self.an.get('components', []):
            ref = c.get('refdes')
            if not ref:
                continue
            pins = {}
            for p in c.get('pins') or []:
                net = p.get('net')
                pin = str(p.get('pin'))
                pins[pin] = net
                if net:
                    self.nets.setdefault(net, []).append((ref, pin))
            self.comp[ref] = {
                'ref': ref, 'type': _type(c),
                'value': c.get('value') or '', 'role': _clean(c.get('role')),
                'block': c.get('block_id'),
                'pop': c.get('populated') is not False,
                'category': str(c.get('category') or ''), 'pins': pins,
                'mpn': c.get('mpn') or '', 'dnp_note': c.get('dnp_note') or '',
            }
        self.rails = {r['net']: r for r in self.an.get('verified_rails', [])}
        tk = self.an.get('test_knowledge') or {}
        self.tp_by_net = {}
        for t in tk.get('test_points') or []:
            if t.get('net'):
                self.tp_by_net.setdefault(t['net'], []).append(t)
        self.hints = tk.get('fault_hints') or []
        self.ptree = {}
        for e in tk.get('power_tree') or []:
            r = e.get('rail')
            if r and r not in self.ptree:
                self.ptree[r] = e
        self.em_by_net = {}
        for e in tk.get('expected_measurements') or []:
            if e.get('net'):
                self.em_by_net.setdefault(e['net'], []).append(e)
        self.dcop_by_net = {}
        for d in tk.get('dc_operating_points') or []:
            if d.get('net'):
                self.dcop_by_net.setdefault(d['net'], []).append(d)
        self.railpins = {}
        for r in self.an.get('verified_rails', []):
            m = self.railpins.setdefault(r['net'], {})
            for x in r.get('ic_pins') or []:
                ref, _, pin = str(x).partition('.')
                m.setdefault(ref, []).append(pin)
        self.rails_set = set(self.railpins)
        self.kople = {}
        for c in self.an.get('components', []):
            ref = c.get('refdes')
            if not ref or not (self.comp.get(ref, {}).get('pop') is True):
                continue
            t0 = str(c.get('type') or '')
            v0 = str(c.get('value') or '').strip()
            if t0 not in ('FerriteBead', 'Inductor', 'CommonModeChoke',
                          'FerriteChoke', 'Choke', 'Fuse') and \
                    v0 not in ('0', '0R', '0r', '0.0'):
                continue
            ns = sorted({q.get('net') for q in (c.get('pins') or []) if q.get('net')})
            if len(ns) == 2 and ns[0] != ns[1] and \
                    ns[0] in self.rails_set and ns[1] in self.rails_set:
                self.kople.setdefault(ns[0], set()).add(ns[1])
                self.kople.setdefault(ns[1], set()).add(ns[0])
        self.steps = {}
        for s in self.full.get('steps', []):
            sid = s.get('step_id')
            if sid is not None and str(sid) != 'None':
                self.steps.setdefault(str(sid), []).append(s)
        self.blocks = {}
        for b in self.an.get('blocks') or []:
            bid = b.get('block_id')
            if bid:
                self.blocks[bid] = b

    def is_tp(self, ref):
        return bool(TP_RE.match(ref))

    def pins_on(self, ref, net):
        c = self.comp.get(ref) or {}
        return sorted([p for p, n in c.get('pins', {}).items() if n == net])

    def bridge(self, net_a, net_b):
        out, seen = [], set()
        for ref, pin in self.nets.get(net_a, []):
            c = self.comp.get(ref)
            if not c or not c['pop'] or self.is_tp(ref) or ref in seen:
                continue
            if any(n == net_b for n in c['pins'].values()):
                seen.add(ref)
                out.append({'ref': ref, 'pa': self.pins_on(ref, net_a),
                            'pb': self.pins_on(ref, net_b)})
        return out

    def rail_nominal(self, net):
        r = self.rails.get(net) or {}
        return r.get('nominal_voltage')

    def rail_loads(self, net):
        out = {}
        for n in [net] + sorted(self.kople.get(net, ())):
            for ref, pins in (self.railpins.get(n) or {}).items():
                if self.comp.get(ref, {}).get('pop') and not self.is_tp(ref):
                    out.setdefault(ref, set()).update(pins)
        return {k: sorted(v) for k, v in out.items()}

    def tps(self, net):
        return self.tp_by_net.get(net) or []

    def expected(self, net):
        return self.em_by_net.get(net) or []


def load(card):
    return AnCard(card)
