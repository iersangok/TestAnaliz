# -*- coding: utf-8 -*-
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'agent'), os.path.join(ROOT, 'docs', 'analysis'),
                os.path.dirname(os.path.abspath(__file__))]
import _analiz_core as core  # noqa: E402
import agentic  # noqa: E402
import block_controller  # noqa: E402
import card_info  # noqa: E402
import evidence  # noqa: E402
import runner  # noqa: E402
from cards import CARDS  # noqa: E402

DEMO = '90000001'


def clear():
    for c in (evidence._CARDS, evidence._OCC_INDEX, evidence._INFER_CACHE, evidence._EXEC_RANK):
        c.clear()
    card_info._RUN.clear()


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Gecici veri klasoru: sentetik kartlar + demo kart. write(...) ile girdi degistirilir."""
    for d in ('analyzedschems', 'testseqs'):
        (tmp_path / 'data' / d).mkdir(parents=True)

    def write(card, sch=None, seq=None, name='%s_analyzedschems.json'):
        if sch is not None:
            (tmp_path / 'data' / 'analyzedschems' / (name % card)).write_text(
                json.dumps(sch, ensure_ascii=False), encoding='utf-8')
        if seq is not None:
            (tmp_path / 'data' / 'testseqs' / ('%s_full.json' % card)).write_text(
                json.dumps(seq, ensure_ascii=False), encoding='utf-8')
        clear()

    for card, build in CARDS.items():
        write(card, *build())
    src = os.path.join(ROOT, 'data')
    write(DEMO, json.load(open(os.path.join(src, 'analyzedschems', DEMO + '_analyzedschems.json'),
                               encoding='utf-8')),
          json.load(open(os.path.join(src, 'testseqs', DEMO + '_full.json'), encoding='utf-8')))
    monkeypatch.setattr(core, 'ROOT', str(tmp_path))
    out = tmp_path / 'output'
    for mod, attr in ((agentic, 'WORK'), (agentic, 'CACHE'), (agentic, 'RESULTS'),
                      (agentic, 'DOCS'), (block_controller, 'OUT'),
                      (block_controller, 'LEGACY_OUT')):
        monkeypatch.setattr(mod, attr, str(out / attr.lower()))
    write.path = tmp_path
    yield write
    clear()


def reply(obj):
    return {'choices': [{'message': {'content': json.dumps(obj, ensure_ascii=False)}}]}


def good_analysis(card, test):
    cc = evidence.condition_card(card, test)
    ref = next((r for r in cc['facts_key_refs']), cc['card_known_refs'][0])
    return {'q1': 'Ölçüm yapılır.', 'q2': 'Net: %s' % ', '.join(cc['nets']), 'q3': 'Amaç.',
            'q4': [{'ref': r, 'pin': '1', 'reason': 'bağlı'}
                   for r in dict.fromkeys([ref] + cc['namesake_refs'] +
                                          (cc.get('load_path') or {}).get('zincir', []))],
            'q5': ['%s ölçülür.' % ref], 'q6_prev': '', 'q6_next': '',
            'facts': {'value_text': cc['facts']['limit_text'], 'unit': cc['facts']['unit'],
                      'mode': cc['mode']}}


class Model:
    """Senaryolu sahte model: her katmanin kac kez ve hangi ayarla cagrildigini kaydeder."""

    def __init__(self):
        self.calls, self.verifier_fails, self.findings, self.break_analysis = [], 0, [], None
        self.states = lambda user: []
        self.after_fix = []             # blok kontrolcunun duzeltme sonrasi kisa kontrolu
        self.final = {'issues': [], 'edits': []}
        self.judge = lambda x, key: 'yanlis'    # blok kontrolcunun son kontrol bulgusuna karari: str veya dict
        self.reply = lambda x: 'vazgec'         # son kontrolun kabul edilmeyen bulguya cevabi

    def __call__(self, cfg, messages, **kw):
        system, user = messages[0]['content'], messages[1]['content']
        kind = {'# A': 'analist', '# V': 'verifier', '# B': 'blok', '# C': 'kart', '# S': 'son',
                '# D': 'durum'}[system[:3]]
        if system.startswith('# Blok Düzeltme'):
            kind = 'kontrol'
        kind = {'# Blok Bulgu Kararı': 'karar', '# Son Kontrol Cevabı': 'cevap'}.get(system.split(' (', 1)[0], kind)
        kwargs = (kw.get('extra') or {}).get('chat_template_kwargs') or {}
        self.calls.append({'kind': kind, 'thinking': kwargs.get('thinking'), 'system': system,
                           'user': user, 'same_key': kwargs.get('enable_thinking'),
                           'temperature': kw.get('temperature')})
        if kind == 'kart':
            return reply({'working_logic_md': 'KART OZETI ' + 'uzun metin ' * 900,
                          'power_md': 'güç', 'test_flow_md': 'akış'})
        if kind == 'durum':
            return reply({'steps': self.states(user)})
        if kind == 'son':
            return reply(self.final)
        if kind in ('karar', 'cevap'):
            read = json.JSONDecoder().raw_decode
            found, tests = (read(user.split(x + ':\n', 1)[1])[0] for x in ('BULGULAR', 'TEST_KAYITLARI'))
            text = {t['key']: t['q3'] for t in tests}
            if kind == 'cevap':
                got = [(x, self.reply(x)) for x in found]
                return reply({'answers': [dict({'id': x['id'], 'reason': 'cevap', 'evidence': 'kanıt'}, **(
                    a if isinstance(a, dict) else {'decision': a})) for x, a in got if a]})
            got = [(x, k, self.judge(x, k)) for x in found for k in x['karar_verilecek']]
            return reply({'decisions': [dict({'id': x['id'], 'occurrence': k, 'quote': text.get(k), 'reason': 'gerekçe',
                                              'basis': 'metin', 'correction': ''}, **(v if isinstance(v, dict) else {'verdict': v}))
                                        for x, k, v in got if v]})
        if kind == 'kontrol':
            return reply({'findings': self.after_fix.pop(0) if self.after_fix else []})
        if kind == 'blok':
            return reply({'findings': self.findings, 'family_notes': []})
        if kind == 'verifier':
            bad = self.count('verifier') <= self.verifier_fails
            return reply({'pass': not bad, 'issues': [
                {'severity': 'major', 'area': 'q5', 'message': 'hata', 'correction': 'düzelt'}]
                if bad else []})
        card, test = user.split('\n', 1)[0].split(' ')[:2]
        a = good_analysis(card.split('=')[1], test.split('=')[1])
        if self.break_analysis and self.count('analist') == 1:
            self.break_analysis(a)
        return reply(a)

    def count(self, kind):
        return sum(1 for c in self.calls if c['kind'] == kind)

    def order(self):
        return [c['kind'] for c in self.calls]


@pytest.fixture
def model(data, monkeypatch):
    m = Model()
    monkeypatch.setattr(runner, 'chat', m)
    return m
