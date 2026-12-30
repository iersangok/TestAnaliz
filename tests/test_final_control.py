# -*- coding: utf-8 -*-
import json

import pytest

import agentic
import block_controller
import evidence
import final_control as fc
import run_agentic
from conftest import DEMO
from test_loops import change_limit, run


def finish(ai=True):
    return fc.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {}, ai=ai)


def all_tests():
    for k in evidence.execution_order_keys(DEMO):
        run(k)


def test_complete_card_writes_single_json(model):
    all_tests()
    d = finish()
    assert d['status'] == 'tamam' and [t['test'] for t in d['tests']][:3] == ['1000', '1001', '1002']
    saved = json.load(open(d['paths'][0], encoding='utf-8'))
    assert saved['tests'][1]['limit']['limit_text'] == '100000 - 1000000 ohm'
    finish()
    assert model.count('son') == 1


def test_language_edit_applied_without_touching_record(model):
    model.final = {'issues': [], 'edits': [{'key': '2003', 'field': 'q3', 'old': 'Amaç.', 'new': 'Amacı.'}]}
    run()
    d = finish()
    assert d['tests'][0]['analysis']['q3'] == 'Amacı.'
    assert run()['analysis']['q3'] == 'Amaç.'


@pytest.mark.parametrize('old,new', [
    ('4.75 V ölçülür', '4.57 V ölçülür'), ('U1 arızalıdır', 'U2 arızalıdır'),
    ('kısa devre yok', 'kısa devre var'), ('kısa devre beklenmez', 'kısa devre beklenir'),
    ('5 mA geçer', '5 A geçer'), ('/VREF_IN ölçülür', '/VIN ölçülür')])
def test_edit_changing_facts_is_rejected(data, old, new):
    assert fc.edit_problem(DEMO, {'q1': old}, {'field': 'q1', 'old': old, 'new': new})


def test_contradiction_returns_to_analyst_once(model):
    model.final = {'issues': [{'key': '2003', 'issue': 'çelişki', 'correction': 'düzelt'}]}
    run()
    d = finish()
    assert model.count('analist') == 2 and d['final_control']['issues'][0]['status'] == 'resolved'
    assert '[son_kontrol] çelişki' in [c for c in model.calls if c['kind'] == 'analist'][-1]['user']


def test_missing_failed_and_stale_tests_are_flagged(model, data):
    model.verifier_fails = 3
    run('2003'), run('2001')
    change_limit(data)
    d = finish(ai=False)
    t = {x['test']: x for x in d['tests']}
    assert d['status'] == 'incele' and d['counts']['missing'] == 8
    assert len(t['2003']['review_reasons']) == 2 and t['2001']['status'] == 'onayli'
    assert 'İnceleme gerekli' in open(d['paths'][1], encoding='utf-8').read()


def test_failed_review_is_reported_and_retried(model, monkeypatch):
    run()
    monkeypatch.setattr(fc.runner, 'extract_json', lambda t: None)
    assert finish()['final_control']['reviewed'] is False


@pytest.mark.parametrize('counts,summary,reviewed,reason', [
    ({}, {}, True, None),
    ({'missing': 2}, {}, True, 'analiz edilmedi'),
    ({'needs_review': 1}, {}, True, 'incelenmeli'),
    ({}, {'chunk_errors': 1, 'status': 'incomplete'}, True, 'denetleyemedi'),
    ({}, {'status': 'needs_review'}, True, 'açık bulgusu'),
    ({}, {'chunks': []}, True, 'bütün testleri'),
    ({}, {}, False, 'Son kontrol')])
def test_handoff_only_when_everything_is_clean(data, counts, summary, reviewed, reason):
    s = dict({'status': 'complete', 'chunks': [{'occurrence_keys': ['1', '2']}]}, **summary)
    block_controller._save_json(block_controller.OUT + '/block_controller_summary_X.json', s)
    doc = {'counts': dict({'missing': 0, 'needs_review': 0}, **counts), 'missing_tests': [],
           'final_control': {'reviewed': reviewed}}
    h = fc.handoff('X', ['1', '2'], doc)
    assert h['ready'] is (reason is None) and all(reason in r for r in h['reasons'])


def test_unfinished_run_report_keeps_read_sections_and_names_the_unread(model, monkeypatch):
    monkeypatch.setattr(fc, 'CHUNK', 5)
    model.final = {'issues': [{'key': '1001', 'issue': 'çelişki'}]}
    all_tests()
    res = agentic._read_result(DEMO, '1001')
    agentic._save_result(DEMO, '1001', dict(res, triggers=[{'source': fc.SOURCE}]), key='1001')    # geri gonderme hakki bitti
    finish()
    r = agentic._read_result(DEMO, '3001')
    agentic._save_result(DEMO, '3001', dict(r, analysis=dict(r['analysis'], q3='Yeni amaç.')), key='3001')
    n = len(model.calls)
    d = finish(ai=False)
    f, t = d['final_control'], {x['test']: x for x in d['tests']}
    assert len(model.calls) == n and not f['reviewed'] and not d['handoff']['ready']
    assert '3001' in f['unread_tests'] and '1001' not in f['unread_tests'] and str(len(f['unread_tests'])) in f['note']
    assert set(t['1001']['review_reasons']) == {'Son kontrol: çelişki'} and t['3001']['analysis']['q3'] == 'Yeni amaç.'
    assert f['note'] in open(d['paths'][1], encoding='utf-8').read()


def test_old_block_finding_does_not_mark_a_rewritten_test(model):
    all_tests()
    s = {'at': '2020-01-01 00:00:00', 'status': 'needs_review',
         'findings': [{'occurrence_key': '2003', 'status': 'deferred_max_rounds', 'issue': 'eski'}],
         'chunks': [{'occurrence_keys': evidence.execution_order_keys(DEMO)}]}
    path = block_controller.OUT + '/block_controller_summary_%s.json' % DEMO
    block_controller._save_json(path, s)
    d = finish(ai=False)
    assert d['counts']['needs_review'] == 0 and any('bütün testleri' in x for x in d['handoff']['reasons'])
    block_controller._save_json(path, dict(s, at='2099-01-01 00:00:00'))
    assert finish(ai=False)['counts']['needs_review'] == 1
