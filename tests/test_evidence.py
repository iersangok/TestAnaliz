# -*- coding: utf-8 -*-
"""Kanit paketi: ayni kurallar farkli yapidaki kartlarda dogru sonuc vermeli."""
import pytest

import evidence
from cards import CARDS, power_card
from conftest import DEMO

EXPECTED = [  # kart, test, mod, niyet, limit, olculen netler, cihaz
    (DEMO, '1001', 'unpowered_resistance', 'verify_open', '100000 - 1000000 ohm', {'/VREF_IN'}, 'DMM_MUX1'),
    (DEMO, '1002', 'unpowered_resistance', 'verify_no_short', '1000 - 100000 ohm', {'/VREF_2V5', 'GROUND'}, 'DMM_MUX1'),
    (DEMO, '2001', 'voltage', 'measure', '4.75 - 5.25 V', {'/VREF_IN'}, 'DMM_MUX1'),
    (DEMO, '2002', 'current', 'measure', '0 - 30 mA', {'/VIN'}, 'PS1'),
    (DEMO, '2003', 'voltage', 'measure', '2.49 - 2.51 V', {'/VREF_2V5'}, 'DMM_MUX1'),
    (DEMO, '3001', 'temp', 'measure', '15 - 45 C', {'/VREF_2V5'}, 'I2C1'),
    ('PWR-A', '0100100', 'voltage', 'measure', '4.9 - 5.1 V', {'+5V'}, 'DMM1'),
    ('PWR-A', '0100200', 'voltage', 'measure', '-5.1 - -4.9 V', {'-5V'}, 'DMM1'),
    ('PWR-A', '0100300', 'current', 'measure', '< 0.25 A', {'+12V'}, 'PS3'),
    ('PWR-A', '0100400', 'voltage', 'measure', '4.9 - 5.1 V', {'N$7'}, 'DMM1'),
    ('PWR-A', '0200100', 'unpowered_resistance', 'verify_no_short', '1 - 100 kohm', {'+5V', 'GND'}, 'DMM1'),
    ('PWR-A', '0200200', 'unpowered_resistance', 'verify_continuity', '0 - 50 mohm', set(), 'DMM1'),
    ('DIG-B', '71', 'freq', 'measure', '24.95 - 25.05 MHz', {'CLK_25M'}, 'OSC1'),
    ('DIG-B', '72', 'current', 'measure', '0 - 0.00001 A', {'VCCINT'}, 'DMM1'),
]


@pytest.mark.parametrize('card,test,mode,intent,limit,nets,device', EXPECTED)
def test_condition_card(data, card, test, mode, intent, limit, nets, device):
    cc = evidence.condition_card(card, test)
    assert (cc['mode'], cc['intent'], cc['facts']['limit_text']) == (mode, intent, limit)
    assert set(cc['nets']) == nets
    assert device in cc['instrument']['device']
    assert cc['facts']['conflict'] is False


def test_prior_tests_follow_execution_not_numbering(data):
    first = {p['test'] for p in evidence.condition_card('PWR-A', '0200100')['prior_tests']}
    later = {p['test'] for p in evidence.condition_card('PWR-A', '0100100')['prior_tests']}
    assert not first & {'0100100', '0100200', '0100300'}
    assert '0200100' in later
    assert evidence.execution_order_keys('PWR-A')[:3] == ['0200000', '0200100', '0200200']


def test_reordering_groups_changes_prior_tests(data):
    sch, seq = power_card()
    seq['steps'][0]['order'], seq['steps'][1]['order'] = 1, 0
    data('PWR-A', seq=seq)
    assert '0200100' not in {p['test'] for p in
                             evidence.condition_card('PWR-A', '0100100')['prior_tests']}


def test_group_and_precondition_found_without_fixed_numbers(data):
    flow = evidence.condition_card('PWR-A', '0100200')['flow']
    assert flow['top_group'] == '0100000'
    assert [r['test'] for r in flow['preconditions']['refs']] == ['0200000']
    assert evidence.condition_card('DIG-B', '71')['flow']['top_group'] == '7'
    assert {g['test'] for g in evidence.flow_summary('DIG-B')['top_groups']} == {'7', '7.1', '7.2'}


def test_same_number_different_tests_stay_separate(data):
    keys = [k for k in evidence.execution_order_keys('DIG-B') if k.startswith('80')]
    assert len(keys) == 2
    assert [a['relation'] for a in evidence.condition_card('DIG-B', '80')['state_actions']
            if a['kind'] == 'firmware_load_delete'] == ['before']


def test_symbolic_limit_kept(data):
    f = evidence.condition_card('DIG-B', '73')['facts']
    assert f['symbolic'] and 'Locals.Ref' in f['limit_text']


def test_turkish_component_types_and_test_points(data):
    producers = evidence.test_point_context('PWR-A', {'description': 'TP1 Gerilim'})[0]
    assert producers['net'] == 'N$7'
    assert any(r['ref'] == 'U1' for r in evidence.related_context('PWR-A', '+5V'))


def test_schematic_hints_reach_the_analyst(data):
    h = evidence.condition_card(DEMO, '2001')['schematic_hints']
    assert '4.3 V' in h['expected_measurements'][0]['expected']
    assert h['fault_hints'][0]['possible_causes']


def test_schematic_app_output_name_accepted(data):
    sch, seq = power_card()
    data('YENI', sch, seq, name='%s_merged_analiz.json')
    assert evidence.condition_card('YENI', '0100100')['nets'] == ['+5V']


def test_every_card_builds_every_test(data):
    for card in list(CARDS) + [DEMO]:
        for key in evidence.execution_order_keys(card):
            assert 'error' not in evidence.condition_card(card, key.split('__')[0], key)
        assert evidence.card_summary(card)['blocks']
