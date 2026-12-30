# -*- coding: utf-8 -*-
"""Olculen hat, kisa devre niyeti, hattan beslenen malzemeler ve esit bloklar (plan 8.2, 8.11)."""
import json
import os

import agentic
import block_controller
import card_info
import conftest
import evidence
import final_control
import manual
import pytest
from cards import comp, lim, nlt, schematic, step

CARD = 'HAT-1'
MAIN = 'Guc Testleri'


def volt(order, sid, desc, seq=MAIN, lo=3.1, hi=3.5, unit='V', call='MeasureDCVoltage'):
    return step(order, sid, desc, seq, nlt('%s <= x <= %s' % (lo, hi), unit, call), lim(lo, hi, unit), call)


def parts(*more):
    return [comp('J1', None, {'1': '+12V', '2': 'GND'}, category='connector'),
            comp('U1', 'DC/DC dönüştürücü', {'1': '+12V', '2': 'GND', '3': '/PWR_3V3'}, category='ic'),
            comp('U5', 'Mikrodenetleyici', {'1': '/PWR_3V3', '2': 'GND', '7': '$N65'}, category='ic'),
            comp('R108', 'Resistor', {'1': '$N65', '2': 'GND'}), *more]


def board(*steps, more=(), rails=(('/PWR_3V3', 3.3, ['U1.3', 'U5.1']),)):
    sch = schematic(parts(*more), rails=list(rails))
    sch['test_knowledge']['power_tree'] = [{'rail': '/PWR_3V3', 'source': 'U1.3', 'input': '+12V'}]
    return sch, {'steps': list(steps)}


def cc_of(sid):
    return evidence.condition_card(CARD, sid)


def key_of(sid):
    return evidence.occurrence_key(CARD, next(s for s in evidence.full_steps(CARD) if s['step_id'] == sid))


# ---- hattan beslenenler

def test_fed_list_has_users_but_not_the_producer(data):
    data(CARD, *board(volt(1, '10', '/PWR_3V3 Gerilim Testi')))
    row = next(p for p in cc_of('10')['power'] if p['rail'] == '/PWR_3V3')
    assert [x['ref'] for x in row['beslenenler']] == ['U5'] and 'loads' not in row
    assert evidence.power_context(CARD, ['$N65'])[0]['loads'] == []     # bos liste eski adiyla durur: kanit degismez


# ---- hat arama

def test_voltage_name_finds_the_rail_without_asking(data):
    data(CARD, *board(volt(1, '10', '3V3 Güç Testi')))
    cc = cc_of('10')
    assert cc['nets'] == ['/PWR_3V3'] and cc['net_search']['durum'] == 'benzer_ad'
    assert evidence.resolve_net_name(CARD, '3.3V')[0] == '/PWR_3V3'


def test_exact_name_adds_nothing_to_the_evidence(data):
    data(CARD, *board(volt(1, '10', '/PWR_3V3 Gerilim Testi')))
    assert cc_of('10')['nets'] == ['/PWR_3V3'] and 'net_search' not in cc_of('10')


def test_two_equal_rails_are_candidates_not_a_choice(data):
    data(CARD, *board(volt(1, '10', '3V3 Güç Testi'), more=[comp('U7', 'LDO', {'1': '+12V', '3': '/3V3_A', '4': '/VCC_3V3'}, category='ic')]))
    cc = cc_of('10')
    assert not cc['nets'] and cc['net_search']['durum'] == 'bulunamadi'
    assert {x['net'] for x in cc['net_search']['adaylar']} == {'/PWR_3V3', '/VCC_3V3'}
    assert evidence.resolve_net_name(CARD, '3V3')[0] is None


def test_same_named_test_on_another_channel_is_only_a_candidate(data):
    other = volt(1, '10', 'Cikis Gerilim Testi', 'Kanal 1 /PWR_3V3')
    data(CARD, *board(other, volt(2, '20', 'Cikis Gerilim Testi', 'Kanal 2', 4.9, 5.1)))
    cc = cc_of('20')
    assert not cc['nets'] and cc['net_search']['durum'] == 'bulunamadi'
    row, = cc['net_search']['adaylar']
    assert row['net'] == '/PWR_3V3' and 'dogrulanmadi' in row['kaynak'] and 'limiti farkli' in row['kaynak']


def test_line_between_two_parts_is_understood(data):
    data(CARD, *board(volt(1, '10', 'Cikis Gerilim Testi'), volt(2, '20', 'Baska Test')))
    assert cc_of('10')['net_search']['durum'] == 'bulunamadi'
    key, untouched = key_of('10'), cc_of('20')
    card_info.save(CARD, 'Ölçülen hat U5 ile R108 arasındaki hattır.', key)
    conftest.clear()
    cc = cc_of('10')
    assert cc['nets'][0] == '$N65' and cc['net_search']['durum'] == 'kullanici'
    assert '$N65' in card_info.prompt(CARD, [key])
    assert cc_of('20') == untouched


# ---- kisa devre niyeti

@pytest.mark.parametrize('desc,lo,hi,unit,want', [
    ('/PWR_3V3-GND Kısa Devre Testi', 0, 5, 'ohm', 'verify_continuity'),
    ('/PWR_3V3-GND Kısa Devre Testi', None, 200, 'ohm', 'verify_continuity'),
    ('/PWR_3V3-GND Kısa Devre Testi', 1, 1000, 'ohm', 'read_limit'),
    ('/PWR_3V3-GND Kısa Devre Testi', 20, 10000, 'ohm', 'read_limit'),
    ('/PWR_3V3-GND Kısa Devre Testi', 1, 100, 'mA', 'measure'),
    ('/PWR_3V3-GND Açık Devre Testi', None, 5, 'ohm', 'read_limit'),
    ('/PWR_3V3-GND Açık Devre Testi', 100000, None, 'ohm', 'verify_open'),
])
def test_short_circuit_intent_comes_from_the_limit(data, desc, lo, hi, unit, want):
    expr = '%s <= x <= %s' % (lo, hi) if None not in (lo, hi) else 'x >= %s' % lo if hi is None else 'x <= %s' % hi
    s = step(1, '10', desc, MAIN, nlt(expr, unit, 'MeasureResistance'),
             lim(lo if hi is None or lo is not None else hi, hi if lo is not None else None, unit,
                 'GELE' if None not in (lo, hi) else 'GE' if hi is None else 'LE'), 'MeasureResistance')
    data(CARD, *board(s))
    assert cc_of('10')['intent'] == want


def test_every_agent_gets_the_short_circuit_rule():
    for f in ('analyst_system.md', 'verifier_system.md', 'block_controller_system.md', 'final_control_system.md'):
        assert '## Kısa devre testleri' in agentic.system_prompt(f), f


# ---- hat bulunamadi

MISSING = {'reason': 'Test adında hat yok.', 'looked': ['test adı', 'şema'], 'needed': 'Ölçülen iki noktayı yazın.'}


@pytest.fixture
def lost(model, data, monkeypatch):
    """10 numarali testin hatti bulunamaz. lost.say(cagri no) analistin yazdigi ek alanlari verir."""
    data(CARD, *board(volt(1, '10', 'Cikis Gerilim Testi'), volt(2, '20', '/PWR_3V3 Gerilim Testi')))
    good = conftest.good_analysis

    def write(card, test):
        a = good(card, test)
        if test.split('__')[0] == '10':
            a.update(model.say(model.count('analist')))
        return a
    model.say = lambda n: {'net_missing': MISSING}
    monkeypatch.setattr(conftest, 'good_analysis', write)
    return model


def run(sid):
    return agentic.run_test(CARD, sid, key_of(sid), {})


def test_missing_net_is_searched_twice_then_waits_for_the_user(lost):
    r = run('10')
    assert lost.order() == ['analist', 'analist'] and [c['thinking'] for c in lost.calls] == [False, True]
    assert r['verifier']['net_missing']['needed'] == MISSING['needed'] and not r['incomplete']
    assert not agentic.accepted(r) and agentic.flags(r) == {'no_net': True}
    assert MISSING['needed'] in open(agentic.render(CARD, {}, [r]), encoding='utf-8').read()
    run('10')
    assert lost.count('analist') == 2           # kayitli sonuc yeniden kullanilir


def test_net_found_at_the_second_look_is_verified(lost):
    found = {'measured_net': {'net': '$N65', 'assumption': 'U5 çıkışı olduğu varsayıldı.'},
             'q4': [{'ref': 'R108', 'pin': '1', 'reason': 'bağlı'}, {'ref': 'U5', 'pin': '7', 'reason': 'sürer'}]}
    lost.say = lambda n: found if n > 1 else {'net_missing': MISSING}
    r = run('10')
    assert lost.order()[:3] == ['analist', 'analist', 'verifier'] and 'no_net' not in agentic.flags(r)
    assert agentic.nets_of(r)[0] == '$N65'


def test_net_that_is_not_on_the_card_is_an_error(lost):
    cc = cc_of('10')
    bad = lambda **kw: [i for i in agentic.deterministic_issues(cc, dict(conftest.good_analysis(CARD, '20'), **kw)) if i.get('locked')]  # noqa: E731
    assert bad(measured_net={'net': '/YOK'}) and bad() and not bad(measured_net={'net': '$N65'})


def test_missing_net_is_not_accepted_when_the_code_found_the_net(lost):
    assert agentic.net_missing(cc_of('20'), {'net_missing': MISSING}) is None
    assert agentic.net_missing(cc_of('10'), {'net_missing': MISSING, 'measured_net': {'net': '$N65'}}) is None


def test_report_and_handoff_with_a_missing_net(lost):
    rs = [run('10'), run('20')]
    s = block_controller.audit_card(CARD, {}, workers=1)
    assert s['status'] == 'complete', s
    blok = next(c['user'] for c in lost.calls if c['kind'] == 'blok')
    assert '"key": "%s"' % rs[1]['occurrence_key'] in blok and '"key": "%s"' % rs[0]['occurrence_key'] not in blok
    doc = final_control.finalize(CARD, {}, lambda: rs, None, None, ai=True)
    son = next(c['user'] for c in lost.calls if c['kind'] == 'son')
    assert '"key": "%s"' % rs[0]['occurrence_key'] not in son
    t = next(t for t in doc['tests'] if t['test'] == '10')
    assert t['status'] == final_control.NO_NET and t['net_missing']['looked'] == MISSING['looked']
    assert doc['counts']['no_net'] == 1 and doc['counts']['needs_review'] == 0 and doc['status'] != 'tamam'
    assert not doc['handoff']['ready'] and any('hattı bulunamadı' in x for x in doc['handoff']['reasons'])
    assert all(os.path.exists(p) for p in doc['paths'])         # JSON ve Markdown yine yazilir
    json.dumps(doc, ensure_ascii=False)
    with pytest.raises(ValueError, match='Bilgi ekle'):
        manual.apply(CARD, rs[0]['occurrence_key'], 'approve')


def test_block_with_only_missing_nets_is_done_without_a_model(lost, data):
    data(CARD, *board(volt(1, '10', 'Cikis Gerilim Testi')))
    run('10')
    n = len(lost.calls)
    s = block_controller.audit_card(CARD, {}, workers=1)
    assert len(lost.calls) == n and s['counts']['findings'] == 0


def test_writing_the_net_renews_only_that_test(lost):
    r = run('10')
    run('20')
    n = lost.count('analist')
    card_info.save(CARD, 'Ölçülen hat U5 ile R108 arasındaki hattır.', r['occurrence_key'])
    conftest.clear()
    lost.say = lambda _: {}
    r = run('10')
    run('20')
    assert lost.count('analist') == n + 1 and agentic.nets_of(r)[0] == '$N65' and 'no_net' not in agentic.flags(r)


# ---- esit bloklar

@pytest.mark.parametrize('n,want', [(0, []), (1, [1]), (15, [15]), (16, [8, 8]), (34, [12, 11, 11]), (45, [15] * 3), (46, [12, 12, 11, 11])])
def test_equal_blocks(n, want):
    got = block_controller.split(list(range(n)), 15)
    assert [len(x) for x in got] == want and sum(got, []) == list(range(n))
