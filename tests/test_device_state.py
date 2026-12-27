# -*- coding: utf-8 -*-
"""Test anindaki cihaz durumu: akistan okunan son durum, belirsizlik ve ajanlara gidisi."""
import json
import re

import pytest

import agentic
import block_controller
import device_state
import evidence
import run_agentic
from cards import act, bench_flow, call, flow, volt
from conftest import DEMO

CARD = 'PWR-A'
PS_ON = (act('PS1 5V 0.5A Ayarla', 'SetVoltage', 'PS1.seq'), act('PS1 Çıkış Aç', 'OutputOn', 'PS1.seq'))
AWG_ON = act('AWG1 1 kHz Sinüs Aç', 'OutputOn', 'AWG1.seq')
END = act('Bitir', tip='NI_Flow_End')


@pytest.fixture
def state(data):
    def build(*main, test='9', **subs):
        data(CARD, seq=flow(*main, **subs))
        return evidence.condition_card(CARD, test)['device_state'] or {}
    return build


def rows(st):
    return {r['cihaz']: r['durum'] for r in st.get('cihazlar', [])}


def test_old_setting_survives_many_tests(state):
    st = state(*PS_ON, *[volt(str(100 + i)) for i in range(80)], volt('9'))
    assert rows(st) == {'PS1': 'akım 0.5 A, gerilim 5 V, çıkış açık'}
    assert any('PS1 5V' in k for k in st['cihazlar'][0]['kaynak'])


def test_later_change_does_not_leak_back(state):
    st = state(*PS_ON, volt('9'), act('PS1 Kapat', 'OutputOff', 'PS1.seq'), volt('10'))
    assert 'çıkış açık' in rows(st)['PS1']
    assert 'çıkış kapalı' in rows(evidence.condition_card(CARD, '10')['device_state'])['PS1']


def test_cut_relay_means_running_generator_does_not_reach_card(state):
    st = state(AWG_ON, act("RLY3 ile AWG1'i Bağla", 'CloseRelay', 'RLY.seq'),
               act('RLY3 Aç', 'SetRelay', 'RLY.seq'), volt('9'))
    assert 'çıkış açık' in rows(st)['AWG1'] and rows(st)['RLY3'] == 'bağlantı kesik'
    assert st['cihazlar'][1]['bagladigi'] == ['AWG1'] and 'ulaşmıyor' in st['sonuc'][0]


@pytest.mark.parametrize('step,name,expect', [
    (act('AWG1 Rölesini Kapat', 'SetRelay', 'RLY.seq'), 'AWG1 rölesi', 'bağlı'),
    (act('AWG1 Rölesini Aç', 'SetRelay', 'RLY.seq'), 'AWG1 rölesi', 'bağlantı kesik'),
    (act('RLY3 Kapat', 'CloseRelay', 'RLY.seq'), 'RLY3', 'bağlı'),
    (act('RLY3 Aç', 'OpenRelay', 'RLY.seq'), 'RLY3', 'bağlantı kesik'),
    (act('Open RLY3'), 'RLY3', 'bağlantı kesik'),
    (act('Close RLY3'), 'RLY3', 'bağlı'),
    (act('RLY3 Bağlantısını Kes'), 'RLY3', 'bağlantı kesik'),
    (act('RLY3 Enable'), 'RLY3', 'bağlı'),
    (act('RLY3 Devreden Çıkar'), 'RLY3', 'bağlantı kesik'),
    (act('RLY3 Kapat', 'OpenRelay', 'RLY.seq'), 'RLY3', 'çelişiyor'),
    (act('RLY3 Aç', 'SetRelay', 'RLY.seq', state='True'), 'RLY3', 'çelişiyor'),
    (act("RLY3 ile AWG1'i Aç", 'SetRelay', 'RLY.seq'), 'RLY3', 'belirsiz'),   # acilan hangisi?
    (act('Röle Ayarla', 'SetRelay', 'RLY.seq', relay='7', state='True'), 'RLY7', 'bağlı'),
    (act('RLY3 Ayarla', 'SetRelay', 'RLY.seq'), 'RLY3', 'belirsiz'),
    (act('Kısa Devre Rölesini Aç'), 'kisa devre rölesi', 'bağlantı kesik'),
    (act('RLY4 Ayır'), 'RLY4', 'bağlantı kesik'),
    (act('PS2 Kanal 1 Kapat', 'OutputOff', 'PS2.seq'), 'PS2 kanal 1', 'çıkış kapalı'),
    (act('Ayarla', 'SetVoltage', 'PS1.seq', voltage='Locals.V', channel='2'), 'PS1 kanal 2', 'okunamıyor'),
    (act('PS1 5 V Ayarla', 'SetVoltage', 'PS1.seq', voltage='12'), 'PS1', 'adında 5 V, çağrısında 12'),
    (act('SG1 1 kHz Uygula', 'SetWaveform', 'SG1.seq', Frequency='1000', Output='ON'), 'SG1', 'frekans 1 kHz, çıkış açık'),
    (act('Röle Ayarla', 'SetRelay', 'RLY1.seq', Relay='K4', State='OPEN'), 'K4', 'bağlantı kesik'),
    (act('Isıtıcıyı Aç', 'SetOutput', 'HEAT1.seq', Output='ON'), 'HEAT1', 'açık'),
    (act('Güç Kaynağı 1 Aç'), 'Güç kaynağı 1', 'çıkış açık'),
    (act('FPGA Yazılım Yükleme', 'LoadFpga', 'JTAG.seq'), 'FPGA', 'kod yüklü'),
    (act('İşlemci Yazılımını Sil', 'Erase', 'JTAG.seq'), 'İŞLEMCI', 'silinmiş'),
    (act('DIO1 Hat 3 Aç', 'WriteLine', 'DIO1.seq', state='1'), 'DIO1 kanal 3', 'yüksek'),
])
def test_single_step(state, step, name, expect):
    got = {device_state.low(k): v for k, v in rows(state(step, volt('9'))).items()}
    assert expect in got[device_state.low(name)], got


@pytest.mark.parametrize('step', [
    act('PS1 Akım Oku', 'Read Output', 'PS1.seq'), act('PS1 Kapat', 'OutputOff', 'PS1.seq', mode='Skip'),
    volt('8', 'Röle Kapatma Gerilimi'), act('AC Gerilim Hazırlığı PS1', 'ReadBack', 'PS1.seq'),
    act('Yazılım Sürüm Testi', 'ReadVersion', 'JTAG.seq')])
def test_reading_or_skipped_step_changes_nothing(state, step):
    assert 'çıkış açık' in rows(state(*PS_ON, step, volt('9')))['PS1']
    assert len(rows(state(*PS_ON, step, volt('9')))) == 1


def test_long_and_short_name_are_one_device(state):
    st = state(*PS_ON, act('Güç Kaynağı 1 Kapat'), volt('9'))
    assert list(rows(st)) == ['PS1'] and 'çıkış kapalı' in rows(st)['PS1']


def test_all_relays_and_later_exception(state):
    st = state(act('RLY1 Bağla'), act('RLY2 Bağla'), act('Tüm Röleleri Aç'), act('RLY2 Kapat'), volt('9'))
    assert rows(st) == {'RLY1': 'bağlantı kesik', 'RLY2': 'bağlı', 'Tüm röleler': 'bağlantı kesik'}


def test_condition_gives_two_options_after_block_but_not_inside(state):
    branch = (act('Eğer', tip='NI_Flow_If'), act('PS1 Kapat', 'OutputOff', 'PS1.seq'), volt('8'), END)
    st = state(*PS_ON, *branch, volt('9'))
    assert 'belirsiz' in rows(st)['PS1'] and ' YA DA ' in rows(st)['PS1']
    assert rows(evidence.condition_card(CARD, '8')['device_state'])['PS1'].endswith('çıkış kapalı')
    st = state(*PS_ON, *branch, act('PS1 Kapat', 'OutputOff', 'PS1.seq'), volt('9'))
    assert rows(st)['PS1'].endswith('çıkış kapalı') and 'belirsiz' not in rows(st)['PS1']


def test_else_and_pass_precondition(state):
    st = state(act('x', tip='NI_Flow_If'), act('PS1 Aç'), act('y', tip='NI_Flow_Else'), act('PS1 Aç'), END, volt('9'))
    assert rows(st) == {'PS1': 'çıkış açık'}
    passed = 'RunState.Sequence.Main["ID#:X"].Result.Status == "Passed"'
    assert rows(state(act('PS1 Aç', precond=passed), volt('9'))) == {'PS1': 'çıkış açık'}
    assert 'belirsiz' in rows(state(act('PS1 Aç', precond='Locals.Varyant == 2'), volt('9')))['PS1']


def test_loop_and_repeated_call_show_both_states(state):
    st = state(act('d', tip='NI_Flow_For'), volt('9'), act('RLY1 Bağla'), END)
    assert 'henüz ayarlanmamış YA DA bağlı' in rows(st)['RLY1']
    st = state(act('PS1 Aç'), call('Olc'), act('PS1 Kapat'), call('Olc'), Olc=[volt('9')])
    assert 'çıkış açık YA DA çıkış kapalı' in rows(st)['PS1']


def test_changes_inside_the_test_are_listed_in_order(state):
    st = state(*PS_ON, call('OlcVref', '9', 'VREF Testi'), OlcVref=[
        act('RLY1 Bağla'), volt(None, 'VREF ölç'), act('RLY1 Ayır')])
    assert [x.split(':')[0] for x in st['test_icinde']] == ['RLY1', 'ölçüm', 'RLY1']
    assert 'RLY1' not in rows(st)


def test_measurement_moment_is_used_when_relay_is_opened_before_verdict(state):
    verdict = dict(call('x', '9', '+5V Gerilim Testi'), module=None, aciklama_metni='', tip='PassFailTest')
    st = state(act('RLY1 Bağla'), volt(None), act('RLY1 Ayır'), verdict)
    assert rows(st)['RLY1'] == 'bağlı'


def test_power_cut_after_code_load_is_uncertain(state):
    st = state(*PS_ON, act('FPGA Yazılım Yükleme'), act('PS1 Kapat'), act('PS1 Aç'), volt('9'))
    assert 'sonra güç kesildi' in rows(st)['FPGA']


def test_supply_opened_after_code_load_does_not_threaten_code(state):
    st = state(*PS_ON, act('FPGA Yazılımı Yükle', 'LoadFpga', 'JTAG1.seq', File='A.bit'),
               act('PS2 Aç'), act('PS2 Kapat'), volt('9'))
    assert rows(st)['FPGA'] == 'dosya A.bit, kod yüklü'


def test_name_and_call_conflict_is_not_left_to_ai(state):
    state(act('AWG1 Rölesini Kapat', 'OpenRelay', 'RLY1.seq', Relay='K7'), volt('9'))
    assert device_state.unread_steps(CARD) == []


def test_unread_step_warns_instead_of_guessing(state):
    st = state(act('Röle Ayarla', 'SetRelay', 'RLY.seq', relay='Locals.i'), volt('9'))
    assert 'okunamadı' in st['uyari'][0] and not rows(st)


def test_card_without_state_steps_keeps_old_results(data):
    cc = evidence.condition_card(DEMO, '2003')
    assert cc['device_state'] is None
    old = {k: v for k, v in cc.items() if k != 'device_state'}
    assert evidence.input_fingerprint(old) == evidence.input_fingerprint(cc)


def test_changed_state_invalidates_saved_analysis(model, data):
    data(CARD, seq=flow(*PS_ON, volt('9')))
    agentic.run_test(CARD, '9', '9', {})
    agentic.run_test(CARD, '9', '9', {})
    assert model.count('analist') == 1 and 'gerilim 5 V, çıkış açık' in model.calls[0]['user']
    data(CARD, seq=flow(act('PS1 3.3V Ayarla', 'SetVoltage', 'PS1.seq'), PS_ON[1], volt('9')))
    agentic.run_test(CARD, '9', '9', {})
    assert model.count('analist') == 2 and 'gerilim 3.3 V' in model.calls[-1]['user']


def test_block_gets_common_state_once_and_neighbor_names_only(model, data):
    tests = [volt(str(100 + i), 'Nokta %d' % i) for i in range(20)]
    data(CARD, seq=flow(*PS_ON, *tests[:8], act('RLY1 Bağla'), *tests[8:]))
    for i in range(20):
        agentic.run_test(CARD, str(100 + i), str(100 + i), {})
    block_controller.audit_card(CARD, {}, workers=1)
    a, b = [c['user'] for c in model.calls if c['kind'] == 'blok']
    assert a.count('gerilim 5 V') == 1 and a.count('"cihaz": "RLY1"') == 7
    near = [json.loads(re.search(r'KOMSU_TESTLER.*\n(.*)', x).group(1)) for x in (a, b)]
    assert near == [{'sonra': ['115 Nokta 15', '116 Nokta 16', '117 Nokta 17']},
                    {'once': ['112 Nokta 12', '113 Nokta 13', '114 Nokta 14']}]


# --- on analizcinin yorumlari

SWITCH = act("SW2 anahtarını ON konumuna alın", tip='MessagePopup')


def answer(**kw):
    c = {'target': 'SW2', 'kind': 'elle açılan anahtar', 'op': 'on', 'settings': {}, 'evidence': 'SW2 anahtarını ON'}
    return lambda user: [{'id': int(i), 'changes': [dict(c, **kw)]} for i in re.findall(r'^{"id": (\d+)', user, re.M)]


def test_ai_reads_manual_switch_once_and_is_marked(model, data):
    data(CARD, seq=flow(SWITCH, volt('9')))
    model.states = answer()
    before = evidence.condition_card(CARD, '9')
    agentic.interpret_states(CARD, {}), agentic.interpret_states(CARD, {})
    after = evidence.condition_card(CARD, '9')
    row = after['device_state']['cihazlar'][0]
    assert (row['cihaz'], row['durum']) == ('SW2', 'açık') and 'yapay zeka' in row['yorumlayan']
    assert model.count('durum') == 1 and model.calls[0]['thinking'] is True
    assert evidence.input_fingerprint(before) != evidence.input_fingerprint(after)


def test_answer_made_with_old_relay_rule_is_asked_again(model, data):
    data(CARD, seq=flow(SWITCH, volt('9')))
    model.states = answer()
    agentic.interpret_states(CARD, {})
    path = agentic._states_path(CARD)
    old = {k: {n: v for n, v in r.items() if n != 'kural'} for k, r in agentic.load_states(CARD).items()}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(old, f)
    assert old and agentic.load_states(CARD) == {}
    agentic.interpret_states(CARD, {})
    assert model.count('durum') == 2 and agentic.load_states(CARD)


@pytest.mark.parametrize('op,expect', [('connect', 'bağlı'), ('cut', 'bağlantı kesik'), ('on', 'belirsiz')])
def test_ai_relay_answer_must_say_connected_or_cut(model, data, op, expect):
    data(CARD, seq=flow(act('Röle Hazırlığı', tip='MessagePopup'), volt('9')))
    model.states = answer(target='RLY3', kind='röle', op=op, evidence='Röle Hazırlığı')
    agentic.interpret_states(CARD, {})
    assert expect in rows(evidence.condition_card(CARD, '9')['device_state'])['RLY3']


@pytest.mark.parametrize('bad', [{'evidence': 'uydurma alıntı'}, {'settings': {'gerilim': '12 V'}}, {'op': 'patlat'}])
def test_ai_claim_without_support_becomes_unread(model, data, bad):
    data(CARD, seq=flow(SWITCH, volt('9')))
    model.states = answer(**bad)
    agentic.interpret_states(CARD, {})
    st = evidence.condition_card(CARD, '9')['device_state']
    assert 'cihazlar' not in st and 'okunamadı' in st['uyari'][0]


def test_cut_answer_is_asked_again_in_smaller_parts(model, data, monkeypatch):
    data(CARD, seq=bench_flow(2, 10))
    real, sizes = agentic.runner.chat, []

    def chat(cfg, messages, **kw):
        n = len(re.findall(r'^{"id"', messages[1]['content'], re.M))
        sizes.append(n)
        if n > 12:      # sinirda kesilmis cevap: bozuk JSON
            return {'choices': [{'message': {'content': '{"steps": [{"id": 1, "cha'}, 'finish_reason': 'length'}]}
        return real(cfg, messages, **kw)
    model.states = lambda user: [{'id': int(i), 'changes': []} for i in re.findall(r'^{"id": (\d+)', user, re.M)]
    monkeypatch.setattr(agentic.runner, 'chat', chat)
    out = agentic.interpret_states(CARD, {'test_workers': 1})
    assert sizes[0] == 40 and max(sizes[1:]) <= 20 and len(out) == len(device_state.unread_steps(CARD)) == 40


def test_unanswered_step_stays_visible(model, data):
    data(CARD, seq=flow(SWITCH, volt('9')))
    agentic.interpret_states(CARD, {})
    assert 'okunamadı' in evidence.condition_card(CARD, '9')['device_state']['uyari'][0]
    model.states = answer()
    agentic.interpret_states(CARD, {})      # sonraki kosuda yeniden sorulur
    assert rows(evidence.condition_card(CARD, '9')['device_state']) == {'SW2': 'açık'}


def test_run_prepares_states_before_any_test(model, data, monkeypatch):
    data(CARD, seq=flow(*PS_ON, SWITCH, volt('9'), volt('10')))
    model.states = answer()
    monkeypatch.setattr(agentic.runner, 'load_cfg', lambda: {'test_workers': 2})
    monkeypatch.setattr('sys.argv', ['x', '--cards', CARD, '--all-numbered'])
    assert run_agentic.main() == 0
    order = model.order()
    assert order.count('durum') == 1 and order.index('durum') < order.index('analist')
    assert all('SW2' in c['user'] for c in model.calls if c['kind'] == 'analist')


def test_long_flow_every_test_has_right_state(data):
    data(CARD, seq=bench_flow())
    keys = [k for k in evidence.execution_order_keys(CARD) if not k.endswith('000')]
    assert len(keys) == 280
    for k in keys:
        r = rows(evidence.condition_card(CARD, k)['device_state'])
        t = (int(k) - 1) % 1000 % 6 + 1
        assert r['PS1'] == 'akım 0.5 A, gerilim 5 V, çıkış açık' and r['FPGA'] == 'kod silinmiş'
        assert 'frekans 1 kHz' in r['AWG1']
        assert [n for n, v in r.items() if n.startswith('RLY') and v == 'bağlı'] == ['RLY%d' % t]
