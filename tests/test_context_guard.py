# -*- coding: utf-8 -*-
"""Komsu test ve cihaz durumu yalniz baglamdir: testin kendi kanitini degistiremez."""
import copy

import pytest

import agent_decide
import agentic
import block_controller
import evidence
from cards import CARDS, act, flow, lim, nlt, step, volt
from conftest import DEMO, good_analysis

CARD = 'PWR-A'
OWN = ('facts', 'mode', 'intent', 'nets', 'measured_nets', 'measured_node', 'test_points', 'named_components',
       'namesake_refs', 'facts_key_refs', 'facts_probe_points', 'instrument', 'forbidden', 'numeric_step',
       'power', 'schematic_hints', 'test_note')
PS_ON = act('PS1 5V Aç', 'OutputOn', 'PS1.seq')


def own(card, key):
    cc = evidence.condition_card(card, key.split('__')[0], key)
    return {k: cc[k] for k in OWN}


def odd(sid, desc, tip='NumericLimitTest'):
    return step(0, sid, desc, '', nlt('1 <= x <= 2', 'V'), lim(1, 2, 'V'), 'MeasureDCVoltage', tip=tip)


@pytest.fixture(autouse=True)
def options():
    yield
    evidence.set_options({})


@pytest.mark.parametrize('card', list(CARDS) + [DEMO])
def test_renaming_every_other_test_keeps_own_evidence(data, card):
    seq = copy.deepcopy(evidence.card_obj(card).full)
    nets, refs = list(evidence.card_obj(card).nets), list(evidence.card_obj(card).comp)
    keys = [k for k in evidence.execution_order_keys(card) if '__' not in k]
    for key in keys:
        data(card, seq=seq)
        before, me = own(card, key), evidence.find_occurrence(card, key)
        changed = copy.deepcopy(seq)
        for i, s in enumerate(changed['steps']):
            if s.get('step_id') and s['step_id'] != key and not evidence.is_container_step(card, s):
                s['description'] = '%s %s Açılma Testi %d' % (nets[i % len(nets)].strip('/'), refs[i % len(refs)], i)
                s['limit'] = lim(7, 8, 'V')
        at = next(i for i, s in enumerate(changed['steps']) if s['order'] == me['order'])
        extra = [dict(act(d, 'CloseRelay', 'RLY1.seq'), order=me['order'] - .5, sekans_adi=me['sekans_adi'])
                 for d in ('RLY3 ile AWG1 Bağla', '%s Rölesini Bağla' % refs[0])]
        changed['steps'][at:at] = extra
        data(card, seq=changed)
        assert own(card, key) == before, key


@pytest.mark.parametrize('desc', ['+5V Açılma Eşiği Testi', '+5V Voltaj Monitor Testi', 'Açılma Eşiği Testi'])
def test_neighbor_net_is_context_not_measured(data, desc):
    data(CARD, seq=flow(odd('1', '-5V Gerilim Testi'), odd('2', desc), odd('3', '+12V Gerilim Testi')))
    cc = evidence.condition_card(CARD, '2')
    assert cc['nets'] == (['+5V'] if '+5V' in desc else []) and not cc['measured_nets']
    assert {'-5V', '+12V'} <= set(cc['context_nets'])
    assert ('U2' in cc['namesake_refs']) is False
    user = agentic._user_analyst(cc)
    card, context = user.split('YALNIZ_BAGLAM', 1)
    assert 'context_nets' not in card.split('CONDITION_CARD')[1] and '+12V' in context


def test_limit_is_not_taken_from_another_test(data):
    data(CARD, seq=flow(odd('1', '+5V Gerilim Testi Uzun'),
                        step(0, '2', '+5V Gerilim Testi', '', 'Message Popup', tip='MessagePopup')))
    assert evidence.condition_card(CARD, '2')['facts']['limit_text'] == ''


def test_analysis_that_uses_neighbor_net_is_sent_back(model, data):
    data(CARD, seq=flow(odd('1', '-5V Gerilim Testi'), odd('2', '+12V Gerilim Testi')))
    cc = evidence.condition_card(CARD, '2')
    a = good_analysis(CARD, '2')
    assert not agentic.deterministic_issues(cc, a)
    model.break_analysis = lambda x: x.update(q2='Ölçülen ağ -5V hattıdır.')
    r = agentic.run_test(CARD, '2', '2', {})
    assert model.order() == ['analist', 'verifier'] * 2 and r['deterministic_issues'] == []
    assert 'komsu testin agi' in model.calls[2]['user']


def test_station_relay_is_not_a_board_part(data):
    data(CARD, seq=flow(act('RLY3 ile AWG1 Bağla'), odd('2', '+12V Gerilim Testi')))
    cc, a = evidence.condition_card(CARD, '2'), good_analysis(CARD, '2')
    a['q4'].append({'ref': 'RLY3', 'reason': 'röle'})
    assert any('duzenegi' in i['message'] for i in agentic.deterministic_issues(cc, a))


def test_block_finding_based_on_neighbor_is_dropped(model, data):
    tests = [volt(str(100 + i), 'Nokta %d' % i) for i in range(20)]
    data(CARD, seq=flow(*tests))
    for i in range(20):
        agentic.run_test(CARD, str(100 + i), str(100 + i), {})
    n = model.count('analist')
    model.findings = [{'test': '103', 'severity': 'major', 'issue': '111 testindeki malzeme eksik', 'correction': 'ekle'}]
    s = block_controller.audit_card(CARD, {}, workers=1)
    assert model.count('analist') == n and s['counts']['findings'] == 0
    model.findings = [{'test': '103', 'severity': 'major', 'issue': '102 testiyle çelişiyor', 'correction': 'düzelt'}]
    block_controller.audit_card(CARD, {}, workers=1, force=True)
    assert model.count('analist') == n + 1


def test_both_contexts_can_be_switched_off_separately(model, data, monkeypatch):
    tests = [odd(str(100 + i), 'Nokta %d Monitor Voltajı %s' % (i, '-5V' if i % 2 else '')) for i in range(20)]
    data(CARD, seq=flow(PS_ON, *tests))

    def audit():
        for i in range(20):
            agentic.run_test(CARD, str(100 + i), str(100 + i), {})
        block_controller.audit_card(CARD, {}, workers=1)
        got = {k: ' '.join(c['user'] for c in model.calls if c['kind'] == k) for k in ('analist', 'blok')}
        model.calls.clear()
        return ('device_state": {' in got['analist'] + got['blok'] or 'ORTAK_CIHAZ_DURUMU' in got['blok'],
                'context_nets": [' in got['analist'] or 'KOMSU_TESTLER (' in got['blok'], bool(got['blok']))
    assert audit() == (True, True, True)
    evidence.set_options({'neighbors': False})
    assert audit() == (True, False, True)
    evidence.set_options({'device_state': False})
    assert audit() == (False, True, True)
    for k, v in (('WORKER_BASE_URL', 'u'), ('WORKER_API_KEY', 'k'), ('WORKER_MODEL', 'm'), ('NEIGHBOR_TESTS', '0')):
        monkeypatch.setenv(k, v)
    cfg = agent_decide.load_env()
    assert cfg['neighbors'] is False and cfg['device_state'] is True
