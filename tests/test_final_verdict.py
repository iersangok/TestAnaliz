# -*- coding: utf-8 -*-
"""Son kontrol bulgusu once blok kontrolcuye gider; yalniz kabul ettigi analiste (plan.md 8.7)."""
import json
import os

import pytest

import agentic
import evidence
import final_control
import run_agentic
import verdicts
from conftest import DEMO
from test_final_early import ISSUE, early, fixing  # noqa: F401
from test_final_resume import Stop, record, resume
from test_restart import fast, go, hook, saved  # noqa: F401

PAIR = dict(ISSUE, issue='2002 ile çelişiyor.')


def by_key():
    return {x['key']: x for x in record()['issues']}


def report(rows):
    return [e for e in rows if e['type'] == 'report'][-1]


def judge(model, table):
    """table: {test: karar veya sirayla kararlar}"""
    seen = {}

    def one(_x, key):
        v = table[key]
        seen[key] = seen.get(key, -1) + 1
        return v[min(seen[key], len(v) - 1)] if isinstance(v, list) else v
    model.judge = one


def test_accepted_finding_reaches_analyst_and_verifier(early, model):  # noqa: F811
    model.judge = lambda x, k: {'verdict': 'yanlis', 'reason': 'Şemada öyle değil.', 'correction': 'U1 yazılmalı.'}
    _c, rows = early(2, [ISSUE])
    assert model.count('karar') == 1 and model.count('cevap') == 0 and fixing(model) == 1
    for kind in ('analist', 'verifier'):
        text = [c['user'] for c in model.calls if c['kind'] == kind][-1]
        assert 'Sıra çelişiyor. Blok kontrol: Şemada öyle değil. (duzeltme: U1 yazılmalı.)' in text
    steps = [e['st'] for e in rows if e['type'] == 'final_step']
    order = [e['type'] for e in rows if e['type'] in ('final_chunk', 'final_verdict', 'sent_back')]
    assert steps == ['fix'] and order[-2:] == ['final_verdict', 'sent_back']
    assert report(rows)['verdicts'] == dict.fromkeys(final_control.COUNTS, 0) | {'asked': 1, 'accepted': 1}


def test_block_is_told_to_check_the_confirmed_finding(early, model):  # noqa: F811
    early(2, [ISSUE])
    last = [c for c in model.calls if c['kind'] == 'blok'][-1]
    assert 'son_kontrol_bulgusu' in last['user'] and 'Sıra çelişiyor.' in last['user']


def test_withdrawn_finding_changes_nothing(early, model):  # noqa: F811
    model.judge = lambda x, k: 'dogru'
    _c, rows = early(2, [ISSUE])
    rep = report(rows)
    assert (model.count('karar'), model.count('cevap'), fixing(model)) == (1, 1, 0)
    assert by_key()['2001']['status'] == 'withdrawn' and rep['review'] == {} and rep['reviewed']
    assert (rep['verdicts']['rejected'], rep['verdicts']['withdrawn'], rep['verdicts']['disputed']) == (1, 1, 0)


@pytest.mark.parametrize('said,source', [('dogru', 'iki kez reddetti'), ('kanit_yetersiz', 'kanıtı yetersiz gördü')])
def test_two_rounds_without_agreement_need_review(early, model, said, source):  # noqa: F811
    model.judge, model.reply = lambda x, k: said, lambda x: {'decision': 'tekrar_sor', 'issue': 'Yeni ifade.'}
    _c, rows = early(2, [ISSUE])
    assert (model.count('karar'), model.count('cevap'), fixing(model)) == (2, 1, 0)
    second = [c['user'] for c in model.calls if c['kind'] == 'karar'][-1]
    assert 'Yeni ifade.' in second and 'onceki_yazisma' in second
    rep = report(rows)
    assert list(rep['review']) == ['2001'] and rep['reviewed'] and rep['verdicts']['disputed'] == 1
    doc = json.load(open(rep['paths'][0], encoding='utf-8'))
    t = next(t for t in doc['tests'] if t['key'] == '2001')
    assert source in t['review_source'] and t['review_issue'] == 'Yeni ifade.'
    assert [s['who'] for s in t['final_talk'][0]['steps']] == ['blok', 'son', 'blok'] and t['final_talk'][0]['issue'] == ISSUE['issue']


def test_second_question_can_convince(early, model):  # noqa: F811
    judge(model, {'2001': ['dogru', 'yanlis']})
    model.reply = lambda x: 'tekrar_sor'
    _c, rows = early(2, [ISSUE])
    assert fixing(model) == 1 and report(rows)['review'] == {} and by_key()['2001']['status'] == 'resolved'


@pytest.mark.parametrize('first,other,fixed', [
    ('yanlis', 'dogru', ['2001']), ('dogru', 'yanlis', ['2002']), ('yanlis', 'yanlis', ['2001', '2002']),
    ('kanit_yetersiz', 'yanlis', ['2002']), ('dogru', 'dogru', [])])
def test_the_wrong_test_of_a_pair_is_fixed(early, model, first, other, fixed):  # noqa: F811
    judge(model, {'2001': first, '2002': other})
    _c, rows = early(2, [PAIR])
    assert sorted(e['key'] for e in rows if e['type'] == 'sent_back') == fixed
    assert model.count('cevap') == (0 if fixed else 1) and report(rows)['review'] == {}
    assert report(rows)['verdicts']['asked'] == 1


def test_each_test_is_judged_by_its_own_block(early, model):  # noqa: F811
    judge(model, {'2001': 'dogru', '3001': 'yanlis'})
    _c, rows = early(3, [dict(ISSUE, issue='Uyuşmuyor.', other='3001')])
    asked = [(e['tests'], e['decide']) for e in rows if e['type'] == 'task' and e.get('decide')]
    assert sorted(d for _t, d in asked) == [['2001'], ['3001']] and all(set(d) <= set(t) for t, d in asked)
    assert all('"key": "2001"' in c['user'] and '"key": "3001"' in c['user'] for c in model.calls if c['kind'] == 'karar')
    assert [e['key'] for e in rows if e['type'] == 'sent_back'] == ['3001']


def test_findings_of_a_block_share_one_question(early, model):  # noqa: F811
    early(1, [ISSUE, dict(ISSUE, key='2002', issue='b'), dict(ISSUE, key='2003', issue='c')])
    assert model.count('karar') == 1 and fixing(model) == 3


def test_block_that_cannot_answer_does_not_stop_the_run(early, model, go):  # noqa: F811
    model.judge = lambda x, k: None
    _c, rows = early(2, [ISSUE])
    rep = report(rows)
    assert model.count('karar') == 2 and not fixing(model) and list(rep['review']) == ['2001'] and not rep['reviewed']
    assert 'tamamlayamadı' in final_control.source_of(by_key()['2001']) and rep['verdicts']['unanswered'] == 1
    model.calls.clear()                 # "Yeniden baslat": bolumler okunmaz, yalniz karar yeniden sorulur
    model.judge = lambda x, k: 'yanlis'
    _c, rows = early(2, [ISSUE], lambda kind, user: None, '--restart-final')
    assert model.count('son') == 0 and fixing(model) == 1 and report(rows)['reviewed'] and report(rows)['review'] == {}


def test_final_control_that_cannot_answer_needs_review(early, model):  # noqa: F811
    model.judge, model.reply = lambda x, k: 'dogru', lambda x: None
    _c, rows = early(2, [ISSUE])
    assert list(report(rows)['review']) == ['2001'] and 'son kontrol cevabı' in final_control.source_of(by_key()['2001'])


def test_stop_keeps_the_verdicts(early, go, model, tmp_path):  # noqa: F811
    model.judge = lambda x, k: 'dogru'
    on = [True]

    def step(kind, user):
        if on and user.startswith('BULGULAR') and 'blok_kontrolcu' in user:
            raise Stop()
    with pytest.raises(Stop):
        early(1, [ISSUE], step)
    assert by_key()['2001']['talk'][0]['verdicts']['2001']['verdict'] == 'dogru'
    on.clear()
    rows = resume(go, model, tmp_path)
    assert (model.count('son'), model.count('karar'), model.count('cevap')) == (0, 0, 1)
    first = next(e for e in rows if e['type'] == 'final_chunks')
    assert [x['st'] for c in first['chunks'] for x in c['issues']] == ['reply'] and report(rows)['review'] == {}


def test_settled_finding_is_not_asked_again_when_the_section_is_reread(early, model):  # noqa: F811
    """Bolumdeki baska test duzelince bolum yeniden okunur; anlasilamayan bulgu 'incele' kalir, yeniden sorulmaz."""
    judge(model, {'2002': 'dogru'})
    model.reply = lambda x: 'tekrar_sor'
    issue = dict(ISSUE, key='2002')
    early(2, [issue])
    r = saved('2003')
    r['analysis']['q3'] = 'Yeni amaç.'
    agentic._save_result(DEMO, '2003', r, key='2003')
    model.calls.clear()
    _c, rows = early(2, [issue], lambda kind, user: None, '--restart-final')
    son = [c['user'] for c in model.calls if c['kind'] == 'son']
    assert len(son) == 1 and 'KARARA_BAGLANANLAR' in son[0] and model.count('karar') == 0
    assert list(report(rows)['review']) == ['2002']


def test_old_flow_is_one_setting_away(early, model, monkeypatch):  # noqa: F811
    monkeypatch.setitem(evidence.OPTIONS, 'final_via_block', True)      # sonunda geri alinsin
    monkeypatch.setitem(evidence.DEFAULTS, 'final_via_block', False)
    _c, rows = early(2, [ISSUE])
    assert model.count('karar') == 0 and fixing(model) == 1 and report(rows)['verdicts']['asked'] == 0


def test_setting_is_read_from_env(tmp_path):
    env = tmp_path / '.env'
    base = 'WORKER_BASE_URL=http://x/v1\nWORKER_API_KEY=k\nWORKER_MODEL=m\n'
    for line, on in (('', True), ('FINAL_VIA_BLOCK=0\n', False)):
        env.write_text(base + line, encoding='utf-8')
        assert run_agentic.agent_decide.load_env(str(env))['final_via_block'] is on


ROW = {'limit': {'limit_text': '4.75 - 5.25 V'}, 'q1': 'Çıkışta 4.75 - 5.25 V ölçülür.', 'q5': ['U1 lehimine bakın.'],
       'device_state': {'cihazlar': [{'cihaz': 'K1', 'durum': 'belirsiz (x)'}, {'cihaz': 'PS1', 'durum': '28 V'}]}}


@pytest.mark.parametrize('d,ok', [
    ({'verdict': 'yanlis', 'quote': 'U1 lehimine  bakın', 'reason': 'a'}, True),
    ({'verdict': 'yanlis', 'quote': 'U2 lehimine bakın', 'reason': 'a'}, False),
    ({'verdict': 'yanlis', 'quote': '4.75 - 5.25 V', 'reason': 'a'}, False),
    ({'verdict': 'yanlis', 'quote': 'Çıkışta 4.75 - 5.25 V ölçülür.', 'reason': 'a'}, True),
    ({'verdict': 'yanlis', 'quote': '', 'reason': 'a'}, False),
    ({'verdict': 'dogru', 'reason': ''}, False), ({'verdict': 'dogru', 'reason': 'a'}, True), ({'verdict': 'evet', 'reason': 'a'}, False)])
def test_code_checks_the_verdict(d, ok):
    assert (verdicts.problem(ROW, d) == '') is ok


@pytest.mark.parametrize('basis,device,weak', [('cihaz_durumu', 'K1', True), ('cihaz_durumu', 'PS1', False),
                                               ('cihaz_durumu', '', True), ('sema', 'K1', False)])
def test_unknown_device_state_is_not_evidence(basis, device, weak):
    assert verdicts._doubtful(ROW, {'basis': basis, 'device': device}) is weak


def test_edits_survive_a_rejected_finding(model):
    from test_final_control import all_tests
    all_tests()
    model.judge = lambda x, k: 'dogru'
    model.final = {'issues': [dict(ISSUE, key='2003')], 'edits': [{'key': '2003', 'field': 'q3', 'old': 'Amaç.', 'new': 'Amacı.'}]}
    d = final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {}, blocks=lambda keys: None)
    assert next(t for t in d['tests'] if t['key'] == '2003')['analysis']['q3'] == 'Amacı.' and os.path.exists(d['paths'][0])


def past_of(rows, type_, field):
    last = [e for e in rows if e['type'] == type_][-1]
    return {x['key']: x for c in last[field] for x in c['past']}


def test_finished_findings_stay_on_the_screen_after_a_resume(early, model):  # noqa: F811
    """Duzelen, vazgecilen ve anlasilamayan bulgular sonraki kosuda da satirinda durur; bastan analiz edilen testinki silinir."""
    judge(model, {'2001': 'yanlis', '2002': 'dogru', '2003': 'kanit_yetersiz'})
    model.reply = lambda x: 'tekrar_sor' if x['yazildigi_test'] == '2003' else 'vazgec'
    issues = [ISSUE, dict(ISSUE, key='2002', issue='b'), dict(ISSUE, key='2003', issue='c')]
    early(2, issues)
    want = {'2001': 'resolved', '2002': 'withdrawn', '2003': 'needs_review'}
    r = saved('3001')
    r['analysis']['q3'] = 'Yeni amaç.'
    agentic._save_result(DEMO, '3001', r, key='3001')       # yalniz son bolum yeniden okunur
    _c, rows = early(2, [], lambda kind, user: None, '--restart-final')
    for got in (past_of(rows, 'audit_plan', 'finals'), past_of(rows, 'final_chunks', 'chunks')):
        assert {k: x['end'] for k, x in got.items()} == want
        assert 'gerekçe' in got['2002']['why'] and 'yetersiz' in got['2003']['why'] and got['2001']['issue'] == ISSUE['issue']
    _c, rows = early(2, [], lambda kind, user: None, '--restart', '2001')
    assert '2001' not in past_of(rows, 'audit_plan', 'finals')


def test_history_outlives_a_reread_of_its_own_section(early, model):  # noqa: F811
    early(2, [ISSUE])
    r = saved('1001')                   # 2001 ile ayni bolumde
    r['analysis']['q3'] = 'Yeni amaç.'
    agentic._save_result(DEMO, '1001', r, key='1001')
    rec = record()
    rec['issues'][0]['texts'] = {'2001': 'duzeltmeden onceki metin'}    # sahte model hep ayni metni yazar
    final_control.block_controller._save_json(final_control._path(DEMO), rec)
    early(2, [], lambda kind, user: None, '--restart-final')
    assert record()['past']['2001']['end'] == 'resolved' and not by_key()
