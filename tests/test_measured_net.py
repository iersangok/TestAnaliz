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
    model.say = lambda n: {'info_missing': MISSING}
    monkeypatch.setattr(conftest, 'good_analysis', write)
    return model


def run(sid):
    return agentic.run_test(CARD, sid, key_of(sid), {})


def test_missing_net_is_searched_twice_then_waits_for_the_user(lost):
    r = run('10')
    assert lost.order() == ['analist', 'analist'] and [c['thinking'] for c in lost.calls] == [False, True]
    assert r['verifier']['info_missing']['needed'] == MISSING['needed'] and not r['incomplete']
    assert not agentic.accepted(r) and agentic.flags(r) == {'no_info': True}
    assert MISSING['needed'] in open(agentic.render(CARD, {}, [r]), encoding='utf-8').read()
    run('10')
    assert lost.count('analist') == 2           # kayitli sonuc yeniden kullanilir


def test_net_found_at_the_second_look_is_verified(lost):
    found = {'measured_net': {'net': '$N65', 'assumption': 'U5 çıkışı olduğu varsayıldı.'},
             'q4': [{'ref': 'R108', 'pin': '1', 'reason': 'bağlı'}, {'ref': 'U5', 'pin': '7', 'reason': 'sürer'}]}
    lost.say = lambda n: found if n > 1 else {'info_missing': MISSING}
    r = run('10')
    assert lost.order()[:3] == ['analist', 'analist', 'verifier'] and 'no_info' not in agentic.flags(r)
    assert agentic.nets_of(r)[0] == '$N65'


def test_net_that_is_not_on_the_card_is_an_error(lost):
    cc = cc_of('10')
    bad = lambda **kw: [i for i in agentic.deterministic_issues(cc, dict(conftest.good_analysis(CARD, '20'), **kw)) if i.get('locked')]  # noqa: E731
    assert bad(measured_net={'net': '/YOK'}) and bad() and not bad(measured_net={'net': '$N65'})


def test_missing_net_is_not_accepted_when_the_code_found_the_net(lost):
    assert agentic.info_missing(cc_of('20'), {'info_missing': MISSING}) is None
    assert agentic.info_missing(cc_of('10'), {'info_missing': MISSING, 'measured_net': {'net': '$N65'}}) is None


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
    assert t['status'] == final_control.NO_INFO and t['info_missing']['looked'] == MISSING['looked']
    assert doc['counts']['no_info'] == 1 and doc['counts']['needs_review'] == 0 and doc['status'] != 'tamam'
    assert not doc['handoff']['ready'] and any('bilgi eksik' in x for x in doc['handoff']['reasons'])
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
    assert lost.count('analist') == n + 1 and agentic.nets_of(r)[0] == '$N65' and 'no_info' not in agentic.flags(r)


# ---- esit bloklar

@pytest.mark.parametrize('n,want', [(0, []), (1, [1]), (15, [15]), (16, [8, 8]), (34, [12, 11, 11]), (45, [15] * 3), (46, [12, 12, 11, 11])])
def test_equal_blocks(n, want):
    got = block_controller.split(list(range(n)), 15)
    assert [len(x) for x in got] == want and sum(got, []) == list(range(n))


# ---- sematik analizde olmayan malzeme

@pytest.mark.parametrize('desc,want', [
    ('U12 /PWR_3V3 Gerilim Testi', ['U12']), ('U5 /PWR_3V3 Gerilim Testi', []), ('RS422_TXP Gerilim Testi', []),
    ('RS422 ve DIN1 /PWR_3V3 Testi', []), ('K7 Bagli /PWR_3V3 Testi', []), ('N65 Gerilim Testi', [])])
def test_only_real_part_names_are_reported_unknown(data, desc, want):
    """Hat adi, haberlesme standardi, kanal ve test duzenegi cihazi eksik malzeme sayilmaz."""
    relay = dict(step(0, None, 'Role Bagla', MAIN, 'Call CloseRelay in RLY1.seq', call='CloseRelay', file='RLY1.seq', tip='Action'))
    relay['module']['parametreler'] = [{'ad': 'Relay', 'deger': 'K7'}]
    data(CARD, *board(relay, volt(1, '10', desc)))
    assert (cc_of('10').get('part_search') or {}).get('bulunmayan', []) == want


def test_unknown_part_brings_candidates_from_the_schematic(data):
    data(CARD, *board(volt(1, '10', 'U12 Cikis Testi'), more=[comp('IC12', 'LDO', {'1': '+12V'}, category='ic'),
                                                             comp('U7', 'LDO', {'1': '+12V'}, role='U12 yedeği', category='ic')]))
    assert {x['ref'] for x in cc_of('10')['part_search']['adaylar']} == {'IC12', 'U7'}


@pytest.fixture
def parted(model, data, monkeypatch):
    """10 numarali testin adindaki U12 sematik analizde yoktur; hatti bellidir."""
    data(CARD, *board(volt(1, '10', 'U12 /PWR_3V3 Gerilim Testi')))
    good = conftest.good_analysis
    monkeypatch.setattr(conftest, 'good_analysis', lambda c, t: dict(good(c, t), **model.say(model.count('analist'))))
    model.say = lambda n: {}
    return model


def test_reasoned_part_is_analyzed_and_only_marked_as_a_question(parted):
    parted.say = lambda n: {'assumed_parts': [{'name': 'U12', 'means': 'U1', 'basis': '3V3 hattını üreten tek malzeme.'}]}
    r = run('10')
    assert parted.order() == ['analist', 'verifier'] and agentic.accepted(r)
    q, = agentic.questions(r)
    assert 'U1 olduğu varsayıldı' in q and agentic.flags(r) == {'questions': 1}
    doc = final_control.finalize(CARD, {}, lambda: [r], None, None, ai=True)
    t, = doc['tests']
    assert t['status'] == 'onayli' and t['questions'] == [q] and doc['counts']['no_info'] == 0
    manual.apply(CARD, r['occurrence_key'], 'approve')
    assert 'questions' not in agentic.flags(agentic._read_result(CARD, r['occurrence_key']))     # kullanici gordu, onayladi


def test_part_that_was_silently_skipped_is_still_shown(parted):
    r = run('10')
    assert agentic.accepted(r) and agentic.questions(r) == ['Test adında geçen U12 şematik analizde yok.']


def test_part_assumed_to_be_something_not_on_the_card_is_an_error(parted):
    a = dict(conftest.good_analysis(CARD, '10'), assumed_parts=[{'name': 'U12', 'means': 'U99', 'basis': 'x'}])
    assert any('U99' in i['message'] and i.get('locked') for i in agentic.deterministic_issues(cc_of('10'), a))


def test_part_nobody_can_identify_waits_for_the_user(parted):
    parted.say = lambda n: {'info_missing': dict(MISSING, kind='malzeme')}
    r = run('10')
    assert parted.order() == ['analist', 'analist'] and r['verifier']['info_missing']['kind'] == 'malzeme'
    assert agentic.flags(r) == {'no_info': True}


def test_assumption_wins_over_giving_up(lost):
    """Analist hem vazgecip hem dayanakli malzeme yazdiysa analiz vardir."""
    cc = cc_of('10')
    assert agentic.info_missing(cc, {'info_missing': MISSING, 'assumed_parts': [{'name': 'x', 'means': 'U5'}]}) is None
    a = dict(conftest.good_analysis(CARD, '20'), assumed_parts=[{'name': 'x', 'means': 'U5', 'basis': 'b'}])
    assert not [i for i in agentic.deterministic_issues(cc, a) if i.get('locked')]


# ---- limiti test programinin baska adiminda duran test

def bare(sid, desc, call='OlcSekansi', tip='PassFailTest'):
    return step(1, sid, desc, MAIN, 'Call %s in <Current File>' % call, None, call, tip=tip)


def test_limit_in_the_called_sequence_reaches_the_analyst(model, data):
    sub = step(5, None, 'Olc', 'OlcSekansi', nlt('3.1 <= x <= 3.5', 'V'), lim(3.1, 3.5, 'V'), 'MeasureDCVoltage')
    other = volt(6, '99', '/PWR_3V3 Baska Test', 'OlcSekansi', 1, 2)
    data(CARD, *board(bare('10', '/PWR_3V3 Gerilim Testi'), sub, other))
    s = cc_of('10')['limit_search']
    assert [x['limit'] for x in s['adaylar']] == ['3.1 - 3.5 V'] and 'OlcSekansi' in s['sekanslar']
    _, tools, _ = agentic._tools(CARD)
    assert any(x.get('limit') == '3.1 - 3.5 V' for x in tools['find_steps'](text='OlcSekansi')['adimlar'])
    r = run('10')
    assert agentic.accepted(r) and agentic.questions(r) == ['Testin limiti test programında bulunamadı.']
    r['analysis']['facts'].update(value_text='3.1 - 3.5', unit='V', limit_source='Olc')
    assert agentic.limit_of(r) == '3.1 - 3.5 V' and not agentic.questions(r)


def test_limit_in_the_step_after_the_test_is_a_candidate(data):
    after = step(2, None, 'Sonucu Degerlendir', MAIN, nlt('3.1 <= x <= 3.5', 'V'), lim(3.1, 3.5, 'V'), 'MeasureDCVoltage')
    data(CARD, *board(bare('10', '/PWR_3V3 Gerilim Testi', 'MeasureDCVoltage'), after, volt(3, '20', '/PWR_3V3 Testi', lo=1, hi=2)))
    assert [x['adim'] for x in cc_of('10')['limit_search']['adaylar']] == ['Sonucu Degerlendir']


@pytest.mark.parametrize('desc,tip', [('PWR_LED Yaniyor Kontrolu', 'MessagePopup'), ('Kapak Kontrolu', 'PassFailTest'),
                                      ('PWR_LED Yaniyor Kontrolu', 'PassFailTest')])
def test_pass_fail_test_without_a_limit_is_normal(data, desc, tip):
    data(CARD, *board(bare('10', desc, 'Bak', tip)))
    assert 'limit_search' not in cc_of('10')


def test_test_with_its_own_limit_gets_no_search(data):
    data(CARD, *board(volt(1, '10', '/PWR_3V3 Gerilim Testi')))
    assert not {'limit_search', 'part_search', 'net_search'} & set(cc_of('10'))


def test_open_questions_mark_the_test_but_keep_it_approved(lost):
    r = run('20')
    r['analysis']['open_questions'] = ['Yazılım yüklü mü?']
    assert agentic.accepted(r) and agentic.flags(r) == {'questions': 1}
    assert not agentic.questions(run('10'))         # analizi olmayan testte soru degil eksik bilgi yazar


# ---- ust basliklar ve onceki ayar adimlari

def head(order, sid, desc, seq, call):
    return step(order, sid, desc, seq, 'Call %s in <Current File>' % call, call=call, file='<Current File>', tip='PassFailTest')


def nested(name='Cikis Gerilim Testi', middle='U5 Sensor Testleri', *before):
    """200000 -> 202000 -> 202100: baslik yalniz ustteki numarali adimda yazar, sekans adinda yazmaz."""
    return [head(1, '200000', 'Enerjili Testler', 'MainSequence', 'SeqA'), head(2, '202000', middle, 'SeqA', 'SeqB'),
            *before, volt(9, '202100', name, 'SeqB')]


def test_part_in_the_heading_reaches_a_test_three_levels_down(data):
    data(CARD, *board(*nested()))
    cc = cc_of('202100')
    assert [(h['test'], h['baslik']) for h in cc['ust_basliklar']] == [('202000', 'U5 Sensor Testleri')]
    assert cc['ust_basliklar'][0]['malzemeler'] == ['U5'] == cc['net_search']['malzemeler']
    assert '202000' in cc['net_search']['malzeme_kaynagi'] and 'U5' in cc['facts_key_refs']


def test_upper_headings_come_only_when_the_nearest_says_nothing(data):
    rows = nested(middle='Genel Olcumler')
    rows[0]['description'] = 'U5 Testleri'
    data(CARD, *board(*rows))
    cc = cc_of('202100')
    assert [h['test'] for h in cc['ust_basliklar']] == ['202000', '200000'] and cc['net_search']['malzemeler'] == ['U5']
    rows = nested('/PWR_3V3 Testi', 'Genel Olcumler')
    data(CARD, *board(*rows))
    assert [h['test'] for h in cc_of('202100')['ust_basliklar']] == ['202000']        # hat test adinda


def test_net_in_the_heading_is_the_first_candidate(data):
    data(CARD, *board(*nested(middle='3V3 Besleme Testleri')))
    first = cc_of('202100')['net_search']['adaylar'][0]
    assert first['net'] == '/PWR_3V3' and '202000 ust basliginda' in first['kaynak']


def test_name_of_the_test_wins_over_the_heading(data):
    data(CARD, *board(*nested('/PWR_3V3 Gerilim Testi', '+12V Besleme Testleri')))
    cc = cc_of('202100')
    assert cc['nets'] == ['/PWR_3V3'] and 'net_search' not in cc and cc['ust_basliklar'][0]['hatlar'] == ['+12V']


def test_headings_in_the_same_sequence_are_found_by_number(data):
    rows = [step(i, sid, d, MAIN, tip='PassFailTest') for i, (sid, d) in enumerate(
        [('200000', 'Enerjili'), ('201000', 'U1 Testleri'), ('202000', 'U5 Testleri')], 1)]
    data(CARD, *board(*rows, volt(5, '202100', 'Cikis Testi'), volt(6, '202110', 'Dalga Testi')))
    assert [h['test'] for h in cc_of('202100')['ust_basliklar']] == ['202000']
    around = agentic._tools(CARD)[1]['flow_around']
    assert [h['test'] for h in around(test='202110')['ust_basliklar']] == ['202000', '200000']      # 202100 olcumdur, baslik degil


def test_sequence_called_from_two_headings_is_not_certain(data):
    data(CARD, *board(head(1, '100', 'U1 Testleri', 'MainSequence', 'Ortak'), head(2, '200', 'U5 Testleri', 'MainSequence', 'Ortak'),
                      volt(9, '301', 'Cikis Gerilim Testi', 'Ortak')))
    cc = cc_of('301')
    assert [bool(h.get('uyari')) for h in cc['ust_basliklar']] == [True, True] and 'kesin degil' in cc['net_search']['malzeme_kaynagi']


def test_heading_already_in_the_sequence_name_is_not_repeated(data):
    data(CARD, *board(head(1, '2000', 'Besleme Testleri', 'MainSequence', '2000. Besleme Testleri'),
                      volt(2, '2001', '/PWR_3V3 Gerilim Testi', '2000. Besleme Testleri')))
    assert 'ust_basliklar' not in cc_of('2001')


def test_unnumbered_setup_step_before_the_test_is_shown(data):
    def act(i, d, seq='SeqB'):
        return step(i, None, d, seq, 'Statement', tip='Statement')
    data(CARD, *board(*nested('Cikis Gerilim Testi', 'Genel Testler', act(3, 'U1 regulator ayari'), volt(4, '202050', '/PWR_3V3 Testi', 'SeqB'),
                              act(5, 'U5 kazanc ayari'), act(6, 'Bekleme'))))
    rows = cc_of('202100')['onceki_ayar_adimlari']
    assert [r['adim'] for r in rows] == ['U5 kazanc ayari', 'Bekleme'] and rows[0]['malzemeler'] == ['U5']
    assert [r['adim'] for r in cc_of('202050')['onceki_ayar_adimlari']] == ['U1 regulator ayari']


def test_analyst_can_search_the_whole_flow(data):
    data(CARD, *board(*nested()))
    row, = [x for x in agentic._tools(CARD)[1]['find_steps'](text='Cikis Gerilim')['adimlar'] if x.get('test') == '202100']
    assert row['limit'] == '3.1 - 3.5 V' and row['ust_basliklar'] == ['U5 Sensor Testleri', 'Enerjili Testler']


# ---- limiti hemen onceki numarasiz adimda duran test

def ohm(order, sid, desc, var='', lo=1000, hi=9999, seq=MAIN):
    s = step(order, sid, desc, seq, nlt('%s <= x <= %s' % (lo, hi), 'Ohm', 'MeasureResistance'), lim(lo, hi, 'Ohm'), 'MeasureResistance')
    s['ayarlar'] = dict(s.get('ayarlar') or {}, **({'son_ifade': var + ' = Step.Result.PassFail'} if var else {}))
    return s


def passed(order, sid, desc, source=''):
    s = step(order, sid, desc, MAIN, 'Pass/Fail Test', tip='PassFailTest')
    s['ayarlar'] = dict(s.get('ayarlar') or {}, **({'veri_kaynagi': source} if source else {}))
    return s


def test_limit_measured_just_before_the_numbered_test(data):
    data(CARD, *board(ohm(1, '10', '+12V Direnc Testi', lo=1, hi=2), ohm(2, None, 'Direnc Olc', 'Locals.AcikMi'),
                      passed(3, '20', '/PWR_3V3 Acik Devre Testi', 'Locals.AcikMi == True'),
                      ohm(4, '21', '/PWR_3V3 Acik Devre Direnci', lo=1, hi=5)))
    s = cc_of('20')['limit_search']
    row, = s['onceki_adimlar']
    assert row['adim'] == 'Direnc Olc' and row['limit'] == '1000 - 9999 ohm' and 'AcikMi' in row['destek'][0]
    assert 'adaylar' not in s and [x['test'] for x in s['kalinca_kosulan_test']] == ['21']
    assert 'limit_search' not in cc_of('10')


def test_limit_of_another_measurement_is_not_supported(data):
    data(CARD, *board(ohm(1, None, '+12V Acik Devre Olcumu'), passed(2, '20', '/PWR_3V3 Acik Devre Testi')))
    row, = cc_of('20')['limit_search']['onceki_adimlar']
    assert row['destek'] == []


def test_steps_inside_the_previous_numbered_test_are_not_offered(data):
    data(CARD, *board(head(1, '10', '/PWR_3V3 Birinci Test', MAIN, 'AltOlcum'), ohm(1, None, '/PWR_3V3 Alt Olcum', seq='AltOlcum'),
                      passed(3, '20', '/PWR_3V3 Acik Devre Testi')))
    assert 'onceki_adimlar' not in cc_of('20').get('limit_search', {})


def test_step_measured_for_the_next_test_is_not_the_limit_of_this_one(data):
    data(CARD, *board(passed(1, '10', '+12V Acik Devre Testi'), ohm(2, None, '/PWR_3V3 Olcumu', 'Locals.Ikinci'),
                      passed(3, '20', '/PWR_3V3 Acik Devre Testi', 'Locals.Ikinci')))
    assert not (cc_of('10').get('limit_search') or {}).get('adaylar')
    assert cc_of('20')['limit_search']['onceki_adimlar'][0]['destek']


def test_verifier_block_and_final_see_where_the_limit_came_from(model, data):
    data(CARD, *board(ohm(2, None, 'Hat Direncini Olc', 'Locals.AcikMi'), passed(3, '20', '/PWR_3V3 Acik Devre Testi', 'Locals.AcikMi')))
    r = run('20')
    r['analysis']['facts'].update(value_text='1000 - 9999', unit='Ohm', limit_source='20 öncesindeki "Hat Direncini Olc" adımı')
    text = agentic._user_verifier(r['condition_card'], r['analysis'], [])
    part = text.split('DAYANAK_ADIMLARI')[1]
    assert '1000 - 9999 ohm' in part
    assert 'Hat Direncini Olc' in block_controller._limit(r)['limit_kaynagi'] and agentic.limit_of(r) == '1000 - 9999 Ohm'
    assert not [i for i in agentic.deterministic_issues(r['condition_card'], r['analysis']) if 'limit' in i['message'].lower()]


def test_approving_hides_the_mark_but_keeps_the_question(parted):
    r = run('10')
    text = agentic.questions(r)
    done = manual.apply(CARD, r['occurrence_key'], 'approve')
    assert agentic.flags(done) == {'approved': True} and agentic.questions(done) == text
    assert agentic.flags(manual.apply(CARD, r['occurrence_key'], 'unapprove')) == {'questions': 1}
