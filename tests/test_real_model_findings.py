# -*- coding: utf-8 -*-
"""Gercek modelle uctan uca denemede gorulen hatalar."""
import json

import agentic
import evidence
import final_control
import runner
from conftest import DEMO, reply


def test_neighbour_test_names_are_not_measured_nets():
    cc = evidence.condition_card(DEMO, '2004')     # VREF_2V5 Voltaj Monitor Testi
    assert cc['nets'][0] == '/VREF_2V5' and '/VREF_IN' not in cc['measured_nets']


def test_final_control_sees_program_step_and_instrument(monkeypatch):
    seen = []
    monkeypatch.setattr(runner, 'chat', lambda cfg, m, **kw: seen.append(m[1]['content']) or
                        reply({'issues': [], 'edits': []}))
    cc = evidence.condition_card(DEMO, '3001')
    final_control._review_chunk(DEMO, {}, 0, [{'occurrence_key': '3001', 'test': '3001',
                                               'condition_card': cc, 'analysis': {}}])
    row = json.loads(seen[0].split('\n', 1)[1])[0]
    assert 'ReadTemperature' in row['program_adimi'] and 'I2C1' in json.dumps(row['cihaz'])


def test_internal_field_names_do_not_reach_the_operator():
    t = agentic._op_text('Kartta test noktası (test_points) yok; open_questions alanında not edildi '
                         '(güç rölesi, relation=after).')
    assert t == ('Kartta test noktası yok; açık sorular bölümünde not edildi '
                 '(güç rölesi, bu testten sonra).')


def test_card_shows_a_single_test_mode():
    cc = evidence.condition_card(DEMO, '3001')
    assert cc['mode'] == 'temp' and 'mode' not in cc['facts']


def test_long_demo_card_modes_and_limits():
    """Olcum turu, ad soylemese de cagridan veya limit biriminden bulunur."""
    with open(evidence.os.path.join(evidence.ROOT, 'agent', 'golden', '90000002.json'),
              encoding='utf-8') as f:
        golden = json.load(f)
    assert len(golden) > 30
    for test, want in golden.items():
        cc = evidence.condition_card('90000002', test)
        assert cc['mode'] == want['mode'], test
        assert bool(cc['facts']['conflict']) == (test == '6002')


def test_voltage_call_beats_short_circuit_name():
    step = {'description': 'P1 Kısa Devre Testi', 'aciklama_metni': 'Call MeasureDCVoltage in X.seq'}
    assert evidence.mode_of('1', step, '') == 'voltage'
