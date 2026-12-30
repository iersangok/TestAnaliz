# -*- coding: utf-8 -*-
"""Son kontrol ozeti: motorun gercek kayitlarindan sayar, paylasilan ozete kart bilgisi yazmaz."""
import json
import os
import shutil
import sys

import pytest

import agentic
import block_controller
import evidence
import final_control
import live
import run_agentic
from conftest import DEMO, ROOT
from test_loops import run

sys.path.append(os.path.join(ROOT, 'app'))
import son_kontrol_teshis as teshis  # noqa: E402
import takilma_teshis  # noqa: E402

PAIR = '2003 testi 3001 ile aynı hattı ölçüyor, bant tutmuyor'


@pytest.fixture
def root(model, tmp_path, monkeypatch):
    """Demo kart motorla, sahte modelle kosulur; kayitlar motorun kendi yazdigidir."""
    top = tmp_path / 'TestAnaliz_v3'
    out = top / 'output' / 'agent'
    (out / 'runs' / 'r1').mkdir(parents=True)
    for mod, attr, name in ((agentic, 'WORK', 'work'), (agentic, 'CACHE', 'cache'), (agentic, 'RESULTS', 'results'),
                            (block_controller, 'OUT', 'block_controller')):
        monkeypatch.setattr(mod, attr, str(out / name))
    f = open(out / 'runs' / 'r1' / 'events.jsonl', 'w', encoding='utf-8')
    monkeypatch.setattr(live, '_file', f)
    live.emit('run', card=DEMO)
    for k in evidence.execution_order_keys(DEMO):
        run(k)
    model.final = {'issues': [{'key': '2003', 'issue': PAIR, 'correction': 'GIZLI düzelt'},
                              {'key': '2001', 'issue': 'Arıza sırası U77 ile başlamalı', 'correction': 'x (y)'}]}
    block_controller.audit_card(DEMO, {})
    final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {}, {})
    f.close()
    return top


def read(root, name):
    return (root / 'output' / 'agent' / name).read_text(encoding='utf-8-sig')


def test_findings_are_counted_once_without_card_words(root):
    teshis.run(str(root))
    text = read(root, teshis.NAMES[0])
    assert 'son kontrol           2     2' in text and 'blok kontrol          0     0' in text
    assert 'başka bir testin numarasını anan: 1, anmayan: 1' in text and '2  denetimden geçti' in text
    assert not [w for w in (DEMO, '2003', '2001', '3001', 'U77', 'GIZLI', '/V', 'tutmuyor') if w in text]


def test_sample_shows_finding_with_both_conditions(root):
    teshis.run(str(root))
    text = read(root, teshis.NAMES[1])
    assert text.startswith('KART BİLGİSİ İÇERİR') and PAIR in text and 'GIZLI düzelt' in text
    assert 'İSTEDİĞİ DÜZELTME: x (y)' in text and text.count('limit: ') == 3


def test_finding_survives_when_the_test_is_analysed_again(root):
    path = root / 'output' / 'agent' / 'results' / DEMO / '2003.json'
    r = json.loads(path.read_text(encoding='utf-8'))
    r['triggers'] = None
    path.write_text(json.dumps(r), encoding='utf-8')
    assert len(teshis.study(str(root / 'output' / 'agent'))['finds']) == 2


def test_one_double_click_writes_both_and_changes_no_record(root, monkeypatch):
    out = root / 'output' / 'agent'
    before = {p: p.read_bytes() for p in out.rglob('*') if p.is_file()}
    monkeypatch.setattr(sys, 'argv', ['x', str(root)])
    takilma_teshis.main()
    assert {p: p.read_bytes() for p in before} == before
    assert {p.name for p in out.rglob('*') if p.is_file() and p not in before} == {
        'takilma_teshis.txt', 'takilma_ornekleri.txt', *teshis.NAMES}
    shutil.rmtree(out / 'results')
    monkeypatch.setattr(teshis, 'run', lambda r: 1 / 0)
    takilma_teshis.main()       # ikinci ozetin hatasi ilkini durdurmaz


def test_same_net_under_another_supply_is_not_the_same_condition():
    a, b = ({'condition_card': evidence.condition_card('90000002', k)} for k in ('2001', '8004'))
    assert teshis.compare(a, b) == 'besleme ayarı veya yazılım farklı' and teshis.compare(a, a) == 'aynı koşul'


def test_cited_numbers_are_whole_words():
    ids = {'2001': '2001', '2002': '2002__a'}
    assert teshis.cited('2001 ile 2002 çelişiyor', '2001', ids) == ['2002__a']
    assert teshis.cited('12002, 2002.5 ve 2002_x', '2001', ids) == []
