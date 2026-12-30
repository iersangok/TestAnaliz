# -*- coding: utf-8 -*-
"""Yarida durdurulan son kontrol: okunan bolumler ve bulgulari korunur, sonraki kosu yalniz kalanlari yapar."""
import json
import os
import shutil
import time

import pytest

import agentic
import block_controller
import evidence
import final_control
import run_agentic
from conftest import DEMO
from test_restart import fast, go, hook, saved  # noqa: F401

TESTS = ('--tests', '1001,2001,2002,2003,3001')
FOUND = {'issues': [{'key': '2001', 'issue': 'Sıra çelişiyor.', 'correction': 'düzelt'}], 'edits': []}


class Stop(BaseException):
    """Kosu durduruldu (gercekte surec kapanir)."""


def record():
    return block_controller._load_json(final_control._path(DEMO))


def chunk_of(user):
    return [r['key'] for r in json.JSONDecoder().raw_decode(user.split('TESTLER:\n', 1)[1])[0]]


@pytest.fixture
def cut(go, model, monkeypatch, tmp_path):  # noqa: F811
    """3 bolumlu son kontrol; '3001' okunurken kosu durur. Bulgu 2001'dedir. Donen: devam kosusu."""
    monkeypatch.setattr(final_control, 'CHUNK', 2)
    monkeypatch.setattr(run_agentic.runner, 'load_cfg', lambda: {'test_workers': 1})
    state = {'on': True, 'read': []}

    def step(kind, user):
        if kind == 'son':
            keys = chunk_of(user)
            if state['on'] and '3001' in keys:
                raise Stop()
            state['read'].append(keys)
            model.final = FOUND if '2001' in keys else {'issues': [], 'edits': []}
    hook(model, monkeypatch, step)
    with pytest.raises(Stop):
        go(*TESTS)
    state.update(on=False, read=[], runs=tmp_path / 'kosu')
    return state


def resume(go, model, tmp_path, *args):  # noqa: F811
    if (tmp_path / 'kosu').exists():
        os.rename(tmp_path / 'kosu', tmp_path / ('durdu%d' % time.time_ns()))
    model.calls.clear()
    return go(*TESTS, *(args or ('--restart-final',)))[1]


def test_finished_chunks_are_saved_before_the_control_ends(cut):
    rec = record()
    assert rec['sig'] is None and len(rec['chunk_sigs']) == 2 and rec['errors'] == []
    assert [(x['key'], x.get('status')) for x in rec['issues']] == [('2001', None)]


def test_only_the_unread_chunk_is_read_and_the_waiting_finding_is_sent(go, model, cut, tmp_path):  # noqa: F811
    rows = resume(go, model, tmp_path)
    plan = next(e for e in rows if e['type'] == 'audit_plan')
    assert [c['state'] for c in plan['finals']] == ['kayitli', 'kayitli', 'yenilenir']
    first = next(e for e in rows if e['type'] == 'final_chunks')
    assert (first['count'], first['kept']) == (1, 2) and cut['read'][0] == ['3001']
    assert [e['key'] for e in rows if e['type'] == 'sent_back' and e['source'] == 'final_control'] == ['2001']
    # ekran: geri alinan bolumun bulgusu bastan gorunur, test analiste gidince kapanir
    waiting = [[x['key'] for x in c['issues']] for c in first['chunks']]
    assert waiting == [[x['key'] for x in c['issues']] for c in plan['finals']] and sum(waiting, []) == ['2001']
    assert [(c['state'], c['found']) for c in first['chunks']] == [(c['state'], c['found']) for c in plan['finals']]
    assert [(e['key'], e['ok']) for e in rows if e['type'] == 'final_done'] == [('2001', True)]
    rep = [e for e in rows if e['type'] == 'report'][-1]
    assert rep['reviewed'] and not rep['errors'] and record()['issues'][0]['status'] == 'resolved'


def test_findings_reach_the_screen_before_the_test_is_sent(go, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(final_control, 'CHUNK', 2)
    hook(model, monkeypatch, lambda kind, user: kind != 'son' or setattr(
        model, 'final', FOUND if '2001' in chunk_of(user) else {'issues': [], 'edits': []}))
    monkeypatch.setattr(run_agentic.runner, 'load_cfg', lambda: {'test_workers': 1})
    rows = go(*TESTS, '--no-block-controller')[1]
    at = lambda type_, **kw: next(i for i, e in enumerate(rows) if e['type'] == type_ and all(e.get(k) == v for k, v in kw.items()))  # noqa: E731
    got = [e for e in rows if e['type'] == 'final_chunk']
    assert len(got) == 3 and [(e['found'], [x['key'] for x in e['issues']]) for e in got if e['found']] == [(1, ['2001'])]
    assert at('final_chunk', found=1) < at('sent_back', key='2001') < at('final_done', key='2001')


def test_a_chunk_with_a_changed_test_is_read_again(go, model, cut, tmp_path):  # noqa: F811
    r = saved('2001')
    r['analysis']['q3'] = 'Yeni amaç.'
    agentic._save_result(DEMO, '2001', r, key='2001')
    resume(go, model, tmp_path)
    keys = [k for c in cut['read'] for k in c]
    assert {'2001', '3001'} <= set(keys) and '2002' not in keys


def test_stop_while_findings_are_sent_keeps_the_sent_one(go, model, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(final_control, 'CHUNK', 2)
    monkeypatch.setattr(run_agentic.runner, 'load_cfg', lambda: {'test_workers': 1})
    two = [dict(FOUND['issues'][0], key=k) for k in ('2001', '3001')]
    real, sent, on = agentic.escalate_test, [], [True]

    def send(card, test, cfg, **kw):
        if on and test == '3001':
            raise Stop()
        sent.append(test)
        return real(card, test, cfg, **kw)
    monkeypatch.setattr(agentic, 'escalate_test', send)
    hook(model, monkeypatch, lambda kind, user: kind != 'son' or setattr(
        model, 'final', {'issues': [x for x in two if x['key'] in chunk_of(user)], 'edits': []}))
    with pytest.raises(Stop):
        go(*TESTS)
    assert {x['key']: x.get('status') for x in record()['issues']} == {'2001': 'resolved', '3001': None}
    on.clear()
    resume(go, model, tmp_path)
    assert model.count('son') == 0 and sent == ['2001', '3001']
    assert {x['key']: x['status'] for x in record()['issues']} == {'2001': 'resolved', '3001': 'resolved'}


@pytest.fixture
def old_version(cut, tmp_path):
    """Eski surumde duran kosu: ara kayit yok, yalniz olaylar ve model gunlugu var."""
    os.remove(final_control._path(DEMO))
    run = os.path.join(os.path.dirname(agentic.WORK), 'runs', '20261230-101010')
    shutil.copytree(cut['runs'], run)
    return os.path.join(run, 'events.jsonl')


def test_chunks_read_by_the_old_version_come_back_from_the_log(go, model, cut, old_version, tmp_path):  # noqa: F811
    rows = resume(go, model, tmp_path)
    assert cut['read'][0] == ['3001'] and next(e for e in rows if e['type'] == 'final_chunks')['kept'] == 2
    assert [e['key'] for e in rows if e['type'] == 'sent_back'] == ['2001']
    assert [e for e in rows if e['type'] == 'report'][-1]['reviewed']


def recovered():
    program = evidence.execution_order_keys(DEMO)
    rec = final_control._record(DEMO, [r for r in run_agentic.load_results(DEMO) if r['occurrence_key'] in program])
    return len(rec.get('chunk_sigs') or [])


@pytest.mark.parametrize('why', ['metin', 'bilgi', 'sayi', 'demo', 'rapor'])
def test_a_doubtful_log_is_not_used(cut, old_version, why):
    log = os.path.join(agentic.WORK, DEMO, '_final_control_00.jsonl')
    if why == 'metin':
        r = saved('1001')
        r['edited_at'] = time.time() + 5
        agentic._write_json(os.path.join(agentic.RESULTS, DEMO, '1001.json'), r)
    elif why == 'bilgi':
        path = final_control.card_info._path(DEMO)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w').write('{}')
        os.utime(path, (time.time() + 5,) * 2)
    elif why == 'sayi':
        shutil.copy(log.replace('_00.', '_01.'), log)       # baska bolumun cevabi
    elif why == 'demo':
        block_controller._save_json(os.path.join(os.path.dirname(old_version), 'meta.json'), {'demo': True})
    else:
        open(old_version, 'a').write('{"t": 1, "type": "report"}\n')
    assert recovered() == {'metin': 1, 'bilgi': 0, 'sayi': 1, 'demo': 0, 'rapor': 0}[why]


def test_report_without_the_model_does_not_write_the_record(cut, old_version):
    final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), ai=False)
    assert record() is None and recovered() == 2 and len(record()['chunk_sigs']) == 2
