# -*- coding: utf-8 -*-
"""Gercek modelle uctan uca denemede gorulen hatalar."""
import json
import os
import re

import pytest

import agentic
import evidence
import final_control
import runner
import validate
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


@pytest.mark.parametrize('step, bad', [
    ("Düşük değer U2 pin 5'te değil, C1 pin 1'de ölçülüyorsa C1 kısa devredir.", True),
    ('U1 (pin 6) ile U2 (pin 5) gerilimini ölçün. İki değer aynı ise sorun U1 çıkışındadır.', True),
    ('U1.6 normal, U2.5 farklıysa U2 arızalıdır.', True),
    ('U1 pin 2 ile pin 6 gerilimlerini karşılaştır; çıkış farklıysa U1 şüphelidir.', False),
    ('C1 pin 1, U1 pin 6 ve U2 pin 5 aynı ağda olduğu için ölçümle ayrılamaz.', False),
    ('U1 pin 6 ile U2 pin 5 farklı okunuyorsa aradaki hatta kopukluk ara.', False),
    ('D1 pin 1 ile D1 pin 2 farkı büyük değilse diyot sağlamdır.', False),
    ('C1 pin 2 ile U2 pin 2 arasında farklı okuma bekleme.', False)])
def test_same_node_cannot_separate_parts(step, bad):
    out = agentic.same_node_issues(DEMO, [step])
    assert bool(out) == bad
    if bad:
        assert '/VREF_2V5' in out[0]['message'] and not out[0].get('locked')


def test_long_demo_card_is_consistent():
    """Yapay sematik analiz kendi icinde ve test akisiyla tutarlidir."""
    base = evidence.os.path.join(evidence.ROOT, 'data')
    with open(base + '/analyzedschems/90000002_analyzedschems.json', encoding='utf-8') as f:
        sch = json.load(f)
    pins = {'%s.%s' % (c['refdes'], p['pin']): p['net'] for c in sch['components'] for p in c['pins']}
    refs = [c['refdes'] for c in sch['components']]
    nets = list(pins.values())
    assert len(refs) == len(set(refs))
    assert [n for n in set(nets) if nets.count(n) < 2] == []
    for r in sch['verified_rails']:
        assert all(pins[p] == r['net'] for p in r['ic_pins'])
    assert sorted(x for b in sch['blocks'] for x in b['components']) == sorted(refs)
    words = ' '.join(b['function'] for b in sch['blocks'])
    assert set(re.findall(r'/[A-Z0-9_]+', words)) - {'/2'} <= set(nets)
    assert set(re.findall(r'\b[A-Z]{1,2}\d+\b', words)) <= set(refs)
    with open(evidence.ROOT + '/agent/golden/90000002.json', encoding='utf-8') as f:
        golden = json.load(f)
    for g in golden.values():
        assert set(g['q4_refs']) <= set(refs)
        assert {t for t in g['q5_terms'] if t.startswith('/')} <= set(nets)


def test_state_score_needs_every_expected_fact():
    g = {'durum': [['24 v'], ['k3'], ['ayrı', 'kesil']]}
    assert validate.state_missing({'analysis': {'q1': 'PS1 24V verir, K3 ayrıktır.'}}, g) == []
    assert validate.state_missing({'analysis': {'q1': 'PS1 28 V verir, K3 ayrıktır.'}}, g) == [['24 v']]


def test_parallel_first_load_keeps_context(monkeypatch):
    """Kart ilk kez ayni anda birkac is parcaciginda yuklenirse onceki testler ve cihaz durumu kaybolmaz."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    real = evidence.core.AnCard

    def slow(card):
        time.sleep(0.05)
        return real(card)
    monkeypatch.setattr(evidence.core, 'AnCard', slow)
    for name in ('_CARDS', '_EXEC_RANK', '_OCC_INDEX', '_INFER_CACHE'):
        monkeypatch.setattr(evidence, name, {})
    monkeypatch.setattr(agentic.device_state, '_TIMELINES', {})
    with ThreadPoolExecutor(6) as ex:
        cards = list(ex.map(lambda t: evidence.condition_card('90000002', t),
                            ['8004', '7003', '6003', '5004', '8003', '7001']))
    assert all(c['prior_tests'] and c['device_state'] for c in cards)


def test_score_accepts_same_limit_in_another_unit():
    g = {'mode': 'current', 'value': [0.02, 0.25], 'unit': 'A'}
    a = {'q1': 'Sınır 20 - 250 mA.', 'facts': {'mode': 'current', 'unit': 'mA'}}
    assert validate.score({'analysis': a}, g)[0] == 1.0
    a['q1'] = 'Sınır 20 - 25 mA.'
    assert validate.score({'analysis': a}, g)[0] < 1.0


def test_extra_closing_bracket_does_not_lose_the_analysis():
    assert runner.extract_json('{"q4": [{"ref": "C9"}]}, "q5": ["a"]}') == {'q4': [{'ref': 'C9'}], 'q5': ['a']}
    assert runner.extract_json('{"q4": [{"ref": "C9"}}], "q5": ["a"]}') == {'q4': [{'ref': 'C9'}], 'q5': ['a']}
    assert runner.extract_json('{"q4": [{"ref": "C9"') is None          # yarim cevap kurtarilmaz
    assert runner.extract_json('{"a": 1} {"b": 2}') is None


def test_card_summary_is_asked_again_after_broken_json(monkeypatch, data):
    seen = []

    def chat(cfg, messages, **kw):
        seen.append(messages[-1]['content'])
        if len(seen) == 1:
            return {'choices': [{'message': {'content': '{"working_logic_md": "yarım'}}]}
        return reply({'working_logic_md': 'tamam'})
    monkeypatch.setattr(runner, 'chat', chat)
    assert agentic.synthesize(DEMO, {}, force=True)['working_logic_md'] == 'tamam'
    assert len(seen) == 2 and 'kullanilamadi' in seen[1]


def test_transistor_named_q1_is_not_an_abbreviation():
    a = agentic.normalize_analysis({'q1': "Q1 transistörü; Q2'deki bilgi; Q1-Q6"}, '90000002')
    assert a['q1'].startswith('Q1 transistörü; ölçülen blok') and a['q1'].endswith('test analizi')
    b = agentic.normalize_analysis({'q1': 'Q1 bölümü; Q1-Q6'}, DEMO)
    assert 'Q1' not in b['q1']


def test_finished_loop_does_not_repeat_later_tests():
    loops = evidence.condition_card('90000002', '7005')['flow']['loops']
    assert loops and all(x['contains_test'] is False for x in loops)
    rows = [{'tip': 'NI_Flow_For', 'order': 1}, {'tip': 'NI_Flow_If', 'order': 2}, {'tip': 'x', 'order': 3},
            {'tip': 'NI_Flow_End'}, {'tip': 'NI_Flow_End'}]
    assert evidence._loops_around(rows, rows[2])[0]['contains_test'] is True
    assert 'contains_test' not in evidence._loops_around(rows[:3], rows[2])[0]


def test_final_control_sees_both_limits_of_a_conflict(monkeypatch):
    seen = {}

    def loop(cfg, system, user, *a, **k):
        seen['rows'] = json.loads(user.split('TESTLER:\n', 1)[1])
        return json.dumps({'issues': [], 'edits': []})
    monkeypatch.setattr(runner, 'run_tool_loop', loop)
    rows = [{'occurrence_key': t, 'test': t, 'analysis': {},
             'condition_card': evidence.condition_card('90000002', t)} for t in ('6002', '6001')]
    final_control._review_chunk('90000002', {}, 0, rows)
    assert '2.2' in json.dumps(seen['rows'][0]['limit_celiskisi'])
    assert 'limit_celiskisi' not in seen['rows'][1]


@pytest.mark.parametrize('step, bad', [
    ("Malzemeleri tek tek lehim pad'lerinden ölç: C6, C7 ve C8 için pin 1 ile pin 2 arasını ölç.", True),
    ('C6, C7 ve C8 için pin 1 ile GND arasını ölç. Düşük değer veren malzeme şüphelidir.', True),
    ('C6, C7 ve C8 için pin 1 noktalarını mili-ohm ile tek tek ölç; en düşük okuma en yakındır.', False),
    ('C6, C7 ve C8 çevresini tek tek gözle kontrol et.', False),
    ('U2 pin 1 yükünü değerlendir. Bu adım yalnızca diğer adımlar sonuç vermezse yapılır.', False)])
def test_parallel_parts_are_not_picked_by_measuring_each(step, bad):
    assert bool(agentic.same_node_issues('90000002', [step])) == bad


def test_rail_normal_voltage_reaches_the_analyst():
    _defs, impl, ledger = agentic._tools('90000002')
    assert impl['get_component'](ref='U5')['normal_gerilim'] == {'/3V3': '3.3 V ±3%'}
    assert impl['get_net'](net='/3V3')['normal_gerilim'] == '3.3 V ±3%'
    assert impl['get_net'](net='/TX_TTL')['normal_gerilim'] == ''
    assert ledger[0]['result']['normal_gerilim'] and ledger[1]['result']['normal_gerilim']


def test_current_path_reaches_the_loads():
    path = evidence.condition_card('90000002', '9002')['load_path']
    assert [x['ref'] for x in path['seri']][:2] == ['F1', 'D1']
    assert [x['ref'] for x in path['ureten']] == ['U1', 'U2', 'U3']
    assert path['yukler'][0]['ref'] == 'U4' and path['yukler'][0]['yazilimla_calisir']
    # akimin geldigi tarafa geri yurunmez
    refs = {x['ref'] for x in evidence.load_path('90000002', ['/3V3'])['seri']}
    assert not refs & {'L1', 'L2', 'F1', 'D1'}


def test_short_nodes_tell_what_can_be_separated():
    node, = evidence.condition_card('90000002', '1003')['short_nodes']
    assert {'C6.1', 'C7.1', 'U2.4', 'U4.A2'} <= set(node['tek_dugum'])
    kinds = {x['ref']: x['tur'] for x in node['seri']}
    assert kinds['FB1'] == kinds['L2'] == 'dc_kisa' and kinds['R5'] == 'direnc' and 'C6' not in kinds
    assert 'short_nodes' not in evidence.condition_card('90000002', '5001')


def test_coverage_of_the_measured_path(monkeypatch):
    def bad(test, refs, q5=''):
        cc = evidence.condition_card('90000002', test)
        return [i['message'] for i in agentic.path_issues(
            cc, {'q4': [{'ref': r} for r in refs], 'q5': [q5]}, set(refs))]
    assert 'D1, U1' in bad('2002', ['J1', 'F1'])[0]
    assert bad('2002', ['F1', 'D1', 'U1']) == []
    assert '/TX_TTL' in bad('5001', ['U5', 'U2', 'J2'])[0]
    assert bad('5001', ['U5', 'U4']) == [] and bad('5001', ['U5'], '/TX_TTL ağını ölç.') == []
    assert '/AIN_DIV' in bad('6001', ['U6', 'U7'])[0]
    cc = evidence.condition_card('90000002', '6003')      # agi yalniz gerekcede anmak kontrol degildir
    assert agentic.path_issues(cc, {'q4': [{'ref': 'U6', 'reason': '/AIN_DIV ağına bağlı'}], 'q5': []}, {'U6'})
    assert bad('2003', ['U1']) == [] and bad('1003', ['U2']) == []
    monkeypatch.setitem(agentic.card_info._RUN, '90000002', 'D1 yerine tel takıldı, U5 kullanılmıyor.')
    assert 'U1' in bad('2002', ['F1'])[0] and 'D1' not in bad('2002', ['F1'])[0]
    assert bad('5001', ['J2']) == []
    monkeypatch.setitem(agentic.card_info._RUN, '90000002', 'U6 pin 3 ve 4 lehimli.')
    assert bad('6001', ['U7']) == []


def test_probe_words_do_not_hide_a_same_node_pick():
    step = ('En düşük okumayı bulmak için tek tek ölçüm yapın: C1 pin 1 ile GND, C2 pin 1 ile GND. '
            'D2 her iki prob yönünde okunmalıdır.')
    assert agentic.same_node_issues('90000002', [step])


def test_text_without_turkish_letters_is_sent_back():
    ascii_text = 'Okuma bandin altindaysa once harici kablo ve prob temasini kontrol edin, sonra olcumu tekrarlayin. ' * 2
    assert 'ariza kontrol' in agentic.letter_issues({'q5': [ascii_text]})[0]['message']
    assert agentic.letter_issues({'q5': [ascii_text, 'Ölçün.'], 'q6_prev': 'Kanit yok.'}) == []


def test_every_agent_gets_the_shared_role_and_reader():
    folder = os.path.join(agentic.ROOT, 'agent', 'prompts')
    names = [n for n in os.listdir(folder) if n.endswith('_system.md')]
    assert len(names) == 6
    for name in names:
        text = agentic.system_prompt(name)
        own = open(os.path.join(folder, name), encoding='utf-8').read()
        assert text.startswith(own.splitlines()[0]) and text.count('daha az bilgili mühendisler') == 1
        assert text.rstrip().endswith(own.rstrip()[-200:])


def test_pass_decision_must_be_read_on_the_measured_net():
    cc = evidence.condition_card('90000002', '1001')
    bad = lambda *points: agentic.probe_issues(cc, {'facts': {'probe_points': list(points)}})
    assert '/28V_IN' in bad('J1.1', 'J1.3')[0]['message']        # araya D1 diyodu giriyor
    assert bad('U1.1', 'J1.3') == bad('J1.3') == bad() == []
