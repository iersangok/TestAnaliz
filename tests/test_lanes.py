# -*- coding: utf-8 -*-
"""Paralel kanallar: blok kendi testleri bitince baslar, sayilar kosu surerken degisir."""
import json
import threading
import time

import pytest

import agent_decide
import block_controller
import final_control
import lanes
import live
import runner
from conftest import DEMO
from test_restart import analyses, audits, fast, go, hook, summary  # noqa: F401

THREE = ('--tests', '1001,2001,2002,3001')      # uc blok: 1001 | 2001, 2002 | 3001


def until(ok, what):
    end = time.time() + 10
    while not ok():
        assert time.time() < end, what
        live.check()
        time.sleep(.01)


def test_block_starts_as_soon_as_its_own_tests_end(go, model, monkeypatch):
    """3001 surerken oteki bloklar denetlenir; 3001'in blogu ve son kontrol onu bekler."""
    def step(kind, user):
        if kind == 'analist' and 'TEST=3001' in user:
            until(lambda: model.count('blok') == 2, 'bloklar 3001 bitmeden baslamadi')
    hook(model, monkeypatch, step)
    code, rows = go(*THREE)
    assert code == 0 and sorted(audits(rows)) == ['1001', '2001', '3001']
    order = [(e['type'], e.get('key') or (e.get('tests') or [''])[0]) for e in rows]
    assert order.index(('block', '2001')) < order.index(('test', '3001')) < order.index(('task', '3001'), order.index(('test', '3001')))
    assert model.order()[-1] == 'son' and summary()['status'] == 'complete'
    assert [e['name'] for e in rows if e['type'] == 'stage'] == ['hazirlik', 'on_analiz', 'test', 'blok', 'son']
    assert [len(e['chunks']) for e in rows if e['type'] == 'blocks'] == [3]


def test_block_waits_for_all_of_its_tests_even_for_a_retry(go, model, monkeypatch):
    tries = []

    def step(kind, user):
        if kind == 'analist' and 'TEST=2001' in user:
            tries.append(1)
            if len(tries) == 1:
                raise agent_decide.ApiError('HTTP 500')
        if kind == 'blok' and '"2002"' in user:
            assert len(tries) == 2
    hook(model, monkeypatch, step)
    code, rows = go(*THREE)
    assert code == 0 and [e['tests'] for e in rows if e['type'] == 'block' and '2002' in e['tests']] == [['2001', '2002']]


def test_test_without_a_result_leaves_its_block_and_returns_later(go, model, monkeypatch):
    broken = [1]

    def step(kind, user):
        if kind == 'analist' and 'TEST=2001' in user and broken:
            raise ValueError('istek reddedildi')
    hook(model, monkeypatch, step)
    code, rows = go(*THREE)
    assert code == 1 and [e['keys'] for e in rows if e['type'] == 'block_left_out'] == [['2001']]
    assert ['2002'] in [e['tests'] for e in rows if e['type'] == 'block'] and summary()['chunk_errors'] == 0
    broken.clear()
    n = model.count('blok')
    code, rows = go(*THREE, '--restart', '2001')
    assert code == 0 and model.count('blok') == n + 1 and audits(rows) == ['2001']


def test_failed_test_does_not_shift_the_blocks_after_it(go, model, monkeypatch):
    """Sonucu olmayan test yerini korur: obur parcalarin denetimi yinelenmez."""
    monkeypatch.setattr(block_controller, 'CHUNK', 2)
    monkeypatch.setattr(block_controller.audit_card, '__defaults__', (2,) + block_controller.audit_card.__defaults__[1:])
    broken = [1]

    def step(kind, user):
        if kind == 'analist' and 'TEST=2001' in user and broken:
            raise ValueError('istek reddedildi')
    hook(model, monkeypatch, step)
    keys = ('--tests', '2001,2002,2003,2004')
    go(*keys)
    broken.clear()
    _code, rows = go(*keys, '--restart', '2001')
    assert audits(rows) == ['2001'] and not [c for e in rows if e['type'] == 'blocks' for c in e['chunks'] if c.get('left')]


def test_one_number_limits_every_agent(go, model, monkeypatch):
    monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': 3})
    lock, now, peak = threading.Lock(), [0], [0]

    def chat(cfg, messages, **kw):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(.03)
        try:
            return model(cfg, messages, **kw)
        finally:
            with lock:
                now[0] -= 1
    monkeypatch.setattr(runner, 'chat', chat)
    _code, rows = go()
    assert peak == [3] and max(e['lane'] for e in rows if e['type'] == 'task') == 2


def test_ready_block_goes_before_the_waiting_tests(go, model, monkeypatch):
    """Tek kanal: testleri biten blok, sirada baska test varken araya girer."""
    monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': 1})
    _code, rows = go('--tests', '1001,2001,3001')
    assert [(e['kind'], e.get('key') or e['tests'][0]) for e in rows if e['type'] == 'task' and e['kind'] in ('analist', 'blok')] == [
        (k, t) for t in ('1001', '2001', '3001') for k in ('analist', 'blok')]


def test_numbers_change_while_the_run_goes_on(go, model, monkeypatch, tmp_path):
    monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': 1})
    monkeypatch.setattr(lanes, 'POLL_S', .02)
    lock, now, seen = threading.Lock(), [0], []

    def step(kind, user):
        if kind != 'analist':
            return
        with lock:
            now[0] += 1
            seen.append(now[0])
            first = len(seen) == 1
        if first:
            (tmp_path / 'kosu' / 'paralel.json').write_text('{"workers": 3}')
            until(lambda: now[0] == 3, 'yeni sayi suren kosuda gecerli olmadi')
        time.sleep(.05)
        with lock:
            now[0] -= 1
    hook(model, monkeypatch, step)
    code, rows = go()
    assert code == 0 and seen[0] == 1 and max(seen) == 3
    assert [e['workers'] for e in rows if e['type'] == 'lanes'] == [3]
    run = next(e for e in rows if e['type'] == 'run')
    assert run['lanes'] and run['workers'] == 1


def test_lowered_number_does_not_cut_running_work(tmp_path, monkeypatch):
    monkeypatch.setattr(lanes, 'POLL_S', .02)
    path = tmp_path / 'paralel.json'
    ln, lock, now, seen = lanes.Lanes(3, str(path)), threading.Lock(), [0], []
    gate = threading.Barrier(3)

    def work(i):
        with lock:
            now[0] += 1
            seen.append(now[0])
        if i < 3:
            gate.wait(5)
            path.write_text('{"workers": 1}')
            time.sleep(.1)
        with lock:
            now[0] -= 1
        return i * 10
    todo, out = [lambda i=i: work(i) for i in range(6)], []
    ln.drain(lambda: todo.pop(0) if todo else None, out.append)
    assert sorted(out) == [0, 10, 20, 30, 40, 50]
    assert max(seen[:3]) == 3 and set(seen[3:]) == {1}


@pytest.mark.parametrize('text', ['', '{', '[]', '{"workers": "x"}', '{"tests": 2}'])
def test_broken_file_keeps_the_numbers(tmp_path, text):
    (tmp_path / 'p.json').write_text(text)
    ln = lanes.Lanes(4, str(tmp_path / 'p.json')).refresh()
    assert ln.size == 4


def test_block_can_be_restarted_while_other_tests_run(go, model, monkeypatch):
    state = {'fail': True}

    def step(kind, user):
        if kind == 'blok' and '"2001"' in user and state['fail']:
            state['fail'] = False
            raise ValueError('sunucu hatasi')
        if kind == 'analist' and 'TEST=3001' in user:
            until(lambda: not state['fail'], 'blok baslamadi')
            time.sleep(.2)
            go.ask('blok@2001')
            until(lambda: any('"2001"' in c['user'] for c in model.calls if c['kind'] == 'blok'), 'blok yeniden baslamadi')
    hook(model, monkeypatch, step)
    code, rows = go(*THREE)
    assert code == 0 and audits(rows).count('2001') == 2 and summary()['chunk_errors'] == 0


@pytest.mark.parametrize('args', [(), ('--no-block-controller',)])
def test_tests_finish_even_without_a_block_controller(go, model, monkeypatch, args):
    if not args:
        monkeypatch.setattr(block_controller, '_chunk_descs', lambda *a, **k: 1 / 0)
    code, rows = go(*THREE, *args)
    assert code == 0 and model.count('analist') == 4 and not model.count('blok')
    assert [e['type'] for e in rows][-1] == 'run_end' and len(analyses(model, '3001')) == 1


def test_final_control_follows_the_test_number(model, monkeypatch, data):
    assert final_control.review(DEMO, [], {}, lanes=lanes.Lanes(2))['errors'] == []
