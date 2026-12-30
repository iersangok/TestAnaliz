# -*- coding: utf-8 -*-
"""Son kontrol bulgusu butun bolumleri beklemeden, bos kanal varsa analiste gider."""
import threading
import time

import pytest

import final_control
import run_agentic
import runner
from conftest import DEMO
from test_final_resume import TESTS, Stop, chunk_of, record, resume
from test_lanes import until
from test_restart import audits, fast, go, hook, saved  # noqa: F401

# bolumler: [1001, 2001] [2002, 2003] [3001]; 1001 ve 2001 ayri bloklarda
ISSUE = {'key': '2001', 'issue': 'Sıra çelişiyor.', 'correction': 'düzelt'}


@pytest.fixture
def early(go, model, monkeypatch):  # noqa: F811
    """early(kanal, bulgular, step): step(kind, user) her cagridan once calisir."""
    monkeypatch.setattr(final_control, 'CHUNK', 2)

    def start(workers, issues, step=lambda kind, user: None, *args):
        monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': workers})

        def chat(cfg, messages, **kw):
            kind = {'# A': 'analist', '# V': 'verifier', '# B': 'blok', '# S': 'son'}.get(messages[0]['content'][:3])
            user = messages[1]['content']
            step(kind, user)
            if kind != 'son' or 'BULGULAR:' in user:
                return model(cfg, messages, **kw)
            keys = chunk_of(user)
            with lock:
                model.final = {'issues': [x for x in issues if x.get('in', x['key']) in keys], 'edits': []}
                return model(cfg, messages, **kw)
        lock = threading.Lock()
        monkeypatch.setattr(runner, 'chat', chat)
        return go(*TESTS, *args)
    return start


def fixing(model):
    return sum('[son_kontrol]' in c['user'] for c in model.calls if c['kind'] == 'analist')


def places(rows):
    """Son kontrolun olaylari, sirasiyla."""
    out = []
    for e in rows:
        if e['type'] == 'task' and e['kind'] == 'son':
            out.append('oku ' + e['tests'][0])
        elif e['type'] == 'final_chunk':
            out.append('bitti ' + e['tests'][0])
        elif e['type'] == 'sent_back' and e['source'] == 'final_control':
            out.append('gonder ' + e['key'])
    return out


def test_finding_is_fixed_while_another_chunk_is_still_read(early, model):
    def step(kind, user):
        if kind == 'son' and '3001' in chunk_of(user):
            until(lambda: fixing(model) == 1 and model.order()[-1] == 'verifier', 'duzeltme son bolumu bekledi')
    code, rows = early(3, [ISSUE], step)
    seen = places(rows)
    assert code == 0 and seen.index('bitti 1001') < seen.index('gonder 2001') < seen.index('bitti 3001')
    # erken duzelen test hicbir bolumu yeniden okutmaz, blogu bir kez daha denetlenir
    assert model.count('son') == 3 and audits(rows).count('2001') == 2 and audits(rows).count('3001') == 1
    rep = [e for e in rows if e['type'] == 'report'][-1]
    assert rep['reviewed'] and not rep['errors'] and record()['issues'][0]['status'] == 'resolved'


def test_unread_chunks_go_before_the_fixes(early):
    _code, rows = early(1, [ISSUE])
    assert places(rows) == ['oku 1001', 'bitti 1001', 'oku 2002', 'bitti 2002', 'oku 3001', 'bitti 3001', 'gonder 2001']


def test_reading_and_fixing_share_the_same_number(early):
    lock, now, peak = threading.Lock(), [0], [0]

    def step(kind, user):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(.03)
        with lock:
            now[0] -= 1
    _code, rows = early(2, [dict(ISSUE, key=k) for k in ('1001', '2001', '2002', '3001')], step)
    assert peak == [2] and len([x for x in places(rows) if x.startswith('gonder')]) == 4


def test_stop_while_a_chunk_is_read_keeps_the_early_fix(early, go, model, tmp_path):  # noqa: F811
    on = [True]

    def step(kind, user):
        if on and kind == 'son' and '3001' in chunk_of(user):
            until(lambda: [x.get('status') for x in (record() or {}).get('issues') or []] == ['resolved'], 'duzeltme kaydedilmedi')
            raise Stop()
    with pytest.raises(Stop):
        early(3, [ISSUE], step)
    assert record()['sig'] is None and len(record()['chunk_sigs']) == 2
    on.clear()
    rows = resume(go, model, tmp_path)
    assert places(rows)[:2] == ['oku 3001', 'bitti 3001'] and model.count('son') == 1 and not fixing(model)
    assert [e for e in rows if e['type'] == 'report'][-1]['reviewed'] and record()['issues'][0]['status'] == 'resolved'


def test_finding_about_an_unread_test_waits_for_its_own_chunk(early, model):
    """Bir bolum, baska bolumdeki testi anarsa iki bulgu tek geri gondermede birlesir."""
    def step(kind, user):
        if kind == 'son' and '3001' in chunk_of(user):
            until(lambda: model.count('son') == 2, 'obur bolumler okunmadi')
            time.sleep(.2)
            assert not fixing(model)
    _code, rows = early(3, [dict(ISSUE, key='3001', issue='Uzak bulgu.', **{'in': '1001'}),
                            dict(ISSUE, key='3001', issue='Yakın bulgu.')], step)
    back = [e['feedback'] for e in rows if e['type'] == 'sent_back']
    assert len(back) == 1 and 'Uzak bulgu.' in back[0] and 'Yakın bulgu.' in back[0]


def test_final_control_restarted_during_an_early_fix(early, go, model):  # noqa: F811
    """Suren bolum bastan okunur; suren duzeltme kesilmez, okunmus bolum yeniden okunmaz."""
    asked = []

    def step(kind, user):
        if kind == 'analist' and '[son_kontrol]' in user and not asked:
            asked.append(1)
            go.ask('son@')
            time.sleep(.3)
        if kind == 'son' and '3001' in chunk_of(user) and not asked:
            until(lambda: False, 'okuma kesilmedi')
    _code, rows = early(3, [ISSUE], step)
    seen = places(rows)
    assert seen.count('oku 3001') == 2 and seen.count('oku 1001') == 1 and seen.count('gonder 2001') == 1
    assert [e['reviewed'] for e in rows if e['type'] == 'report'] == [True]


def test_finding_that_cannot_be_sent_is_announced(early, model):
    early(2, [ISSUE])
    r = saved('2001')
    r['analysis']['q3'] = 'Yeni amaç.'
    run_agentic.agentic._save_result(DEMO, '2001', r, key='2001')
    _code, rows = early(2, [ISSUE], lambda kind, user: None, '--restart-final')
    assert [(e['key'], e['note']) for e in rows if e['type'] == 'final_done'] == [('2001', 'daha once geri gonderildi')]
    assert not [x for x in places(rows) if x.startswith('gonder')]
