# -*- coding: utf-8 -*-
"""Karta Ozel Bilgiler: butun ajanlara ulasir, sematige dayanan kurallari ve kayitli analizleri etkiler."""
import json

import pytest

import agentic
import block_controller
import card_info
import evidence
import final_control
import run_agentic
from cards import comp, lim, nlt, schematic, step
from conftest import DEMO, clear
from test_loops import run

NOTE = 'U7 dizilmiyor, 2 ve 18 numaralı bacakları birbirine lehimleniyor. D3 bacaklarından 19 kOhm ile sinyal veriyoruz.'


def tell(card, text):
    card_info.save(card, text)
    clear()


@pytest.fixture
def buffer_card(data):
    """TP1 (/SIG_OUT), U7 tamponunun cikisinda; tamponun girisi /SIG_IN."""
    sch = schematic([
        comp('U7', 'Buffer', {'2': '/SIG_IN', '18': '/SIG_OUT', '10': 'GND'}, category='ic'),
        comp('D3', 'Photodiode', {'1': '/SIG_IN', '2': 'GND'}),
        comp('R5', 'Resistor', {'1': '/SIG_IN', '2': '/FAR'}),
        comp('R6', 'Resistor', {'1': '/OTHER', '2': '/OTHER2'}),
        comp('TP1', 'TestPoint', {'1': '/SIG_OUT'}, category='test_point')])
    data('BUF-1', sch, {'steps': [
        step(0, '10', 'SINYAL TESTLERI', 'MainSequence', 'Call S in <Current File>', call='S', file='<Current File>'),
        step(1, '11', 'TP1 Gerilim Testi', 'S', nlt('1 <= x <= 2', 'V'), lim(1, 2, 'V'), 'MeasureDCVoltage')]})
    return 'BUF-1'


def issues(card, q2, refs, test='11'):
    cc = evidence.condition_card(card, test)
    a = {'q1': 'x', 'q2': q2, 'q3': 'x', 'q5': ['x'], 'q4': [{'ref': r, 'pin': '1', 'reason': 'x'} for r in refs],
         'facts': {'value_text': cc['facts']['limit_text'], 'unit': 'V', 'mode': cc['mode']}}
    return [i['message'] for i in agentic.deterministic_issues(cc, a)]


def test_every_agent_reads_it(model):
    tell(DEMO, NOTE)
    agentic.synthesize(DEMO, {})
    for k in evidence.execution_order_keys(DEMO):
        run(k)
    block_controller.audit_card(DEMO, {})
    final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {})
    assert {c['kind'] for c in model.calls} >= {'kart', 'analist', 'verifier', 'blok', 'son'}
    assert all(NOTE in c['user'] and 'diger kurallardan ustundur' in c['user'] for c in model.calls)


def test_without_info_nothing_changes(model):
    cc = evidence.condition_card(DEMO, '2003')
    before = evidence.input_fingerprint(cc)
    tell(DEMO, '  \n')
    assert evidence.input_fingerprint(cc) == before
    run()
    assert not any('KARTA OZEL' in c['user'] for c in model.calls)


def test_soldered_pins_join_two_nets(buffer_card):
    assert any('test noktasi neti analizde yok' in m for m in issues(buffer_card, '/SIG_IN', ['U7']))
    assert any('kesismiyor' in m for m in issues(buffer_card, '/SIG_OUT', ['R6']))
    tell(buffer_card, NOTE)
    assert issues(buffer_card, '/SIG_IN', ['R5', 'D3']) == []
    # bilgiyle ilgisi olmayan ag ve malzeme hala hatadir
    assert any('neti analizde yok' in m for m in issues(buffer_card, '/OTHER', ['R5']))
    assert any('kesismiyor' in m for m in issues(buffer_card, '/SIG_OUT', ['R6']))


def test_cut_track_may_read_differently_on_one_net(buffer_card):
    step5 = ['D3.1 ile R5.1 farklı okunuyorsa aradaki yolu kontrol et.']
    assert agentic.same_node_issues(buffer_card, step5)
    tell(buffer_card, 'D3.1 ile R5 arasındaki yol kesik.')
    assert agentic.same_node_issues(buffer_card, step5) == []


def test_part_known_only_to_the_engineer_is_accepted(buffer_card):
    assert any('kartta yok: R99' in m for m in issues(buffer_card, '/SIG_OUT', ['U7', 'R99']))
    tell(buffer_card, "U7 yerine R99 takılıyor.")
    assert issues(buffer_card, '/SIG_OUT', ['U7', 'R99']) == []
    assert any('kartta yok: R98' in m for m in issues(buffer_card, '/SIG_OUT', ['U7', 'R98']))


def test_unpopulated_rail_ic_is_not_demanded(data):
    data('REF-1', schematic([comp('VREF_2V5U1', 'IC', {'1': '/VREF_2V5', '2': 'GND'}, category='ic'),
                             comp('R1', 'Resistor', {'1': '/VREF_2V5', '2': 'GND'})]),
         {'steps': [step(0, '11', 'VREF_2V5 Gerilim Testi', 'S', nlt('1 <= x <= 2', 'V'), lim(1, 2, 'V'),
                         'MeasureDCVoltage')]})
    assert any('isimdas' in m for m in issues('REF-1', '/VREF_2V5', ['R1']))
    tell('REF-1', 'VREF_2V5U1 dizilmiyor, referans dışarıdan veriliyor.')
    assert issues('REF-1', '/VREF_2V5', ['R1']) == []


def test_limit_still_comes_from_the_test_program(buffer_card):
    tell(buffer_card, 'TP1 limiti 5-6 V olmalı.')
    cc = evidence.condition_card(buffer_card, '11')
    a = {'q2': '/SIG_OUT', 'facts': {'value_text': '5 - 6 V', 'unit': 'V', 'mode': cc['mode']}}
    assert any(i['area'] == 'limit' for i in agentic.deterministic_issues(cc, a))


@pytest.mark.parametrize('text,refs,nets', [
    ("U7'nin karşılıklı bacakları lehimli", {'U7'}, {'/SIG_IN', '/SIG_OUT'}),
    ('U7.2 kesik', {'U7'}, {'/SIG_IN'}),
    ('U7-D3 arası tel', {'U7', 'D3'}, {'/SIG_IN', '/SIG_OUT'}),
    ('SIG_OUT hattı kesik, SIG_OUTX değil', set(), {'/SIG_OUT'}),
    ('FPGA test kodu 19 kOhm sürer', set(), set())])
def test_names_in_the_text(buffer_card, text, refs, nets):
    f = card_info.facts(buffer_card, text)
    assert (f['refs'], f['nets']) == (refs, nets)


def test_changed_info_renews_saved_work(model):
    agentic.synthesize(DEMO, {})
    run()
    n = len(model.calls)
    tell(DEMO, NOTE)
    assert agentic.load_synthesis(DEMO) is None
    run()
    assert len(model.calls) == n + 2
    tell(DEMO, NOTE.replace(' ', '  ') + '\n')      # yalniz bosluk
    run()
    assert len(model.calls) == n + 2


def test_running_analysis_keeps_its_text(data):
    tell(DEMO, 'ilk')
    assert card_info.text(DEMO) == 'ilk'
    card_info.save(DEMO, 'ikinci')
    assert card_info.text(DEMO) == 'ilk' and card_info.read(DEMO) == 'ikinci'


def test_old_note_file_is_read_until_saved(data):
    (data.path / 'agent').mkdir()
    (data.path / 'agent' / 'card_notes.json').write_text(json.dumps({DEMO: 'eski not'}), encoding='utf-8')
    assert card_info.read(DEMO) == 'eski not'
    card_info.save(DEMO, '')
    assert card_info.read(DEMO) == ''
