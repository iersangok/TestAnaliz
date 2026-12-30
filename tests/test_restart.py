# -*- coding: utf-8 -*-
"""Kosu surerken testi yeniden baslatma: eski sonuc korunur, blok yeniden denetlenir, takilan is kesilir."""
import json
import os
import threading
import time

import pytest

import agent_decide
import agentic
import block_controller
import card_info
import final_control
import live
import restarts
import run_agentic
import runner
from conftest import DEMO

ISSUE = [{'test': '2003', 'severity': 'major', 'area': 'q5', 'correction': 'düzelt',
          'issue': 'Kontrol sırası aynı ailedeki öbür testle uyuşmuyor.'}]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(restarts, 'POLL_S', .02)
    yield
    live.interrupts = False


@pytest.fixture
def go(tmp_path, monkeypatch, model):
    """go(...): motoru canli olaylarla calistirir. go.ask(key): ekrandaki Yeniden baslat."""
    run = tmp_path / 'kosu'
    monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': 2})
    monkeypatch.setenv('TESTANALIZ_EVENTS', str(run / 'events.jsonl'))

    monkeypatch.setenv('TESTANALIZ_OUTPUT', str(tmp_path / 'cikti'))

    def start(*args):
        (run / 'restart').mkdir(parents=True)
        (run / 'events.jsonl').write_text('')
        monkeypatch.setattr('sys.argv', ['x', '--cards', DEMO, *args])
        code = run_agentic.main()
        rows = [json.loads(x) for x in (run / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
        os.rename(run, tmp_path / ('eski%d' % time.time_ns()))
        return code, rows
    start.ask = lambda key: (run / 'restart' / key).touch()
    return start


def hook(model, monkeypatch, fn):
    """fn(kind, user) her model cagrisindan once calisir."""
    def chat(cfg, messages, **kw):
        fn({'# A': 'analist', '# V': 'verifier', '# B': 'blok', '# S': 'son'}.get(messages[0]['content'][:3]),
           messages[1]['content'])
        return model(cfg, messages, **kw)
    monkeypatch.setattr(runner, 'chat', chat)


def analyses(model, key):
    return [c for c in model.calls if c['kind'] == 'analist' and 'TEST=%s ' % key in c['user'] + ' ']


def saved(key):
    return json.load(open(os.path.join(agentic.RESULTS, DEMO, key + '.json'), encoding='utf-8'))


def test_running_test_is_cut_and_starts_over_with_new_info(go, model, monkeypatch):
    seen = []

    def wait(kind, user):
        if kind == 'analist' and 'TEST=2003' in user:
            seen.append(user)
            if len(seen) == 1:
                card_info.save(DEMO, 'U1 dizilmiyor', '2003')
                go.ask('2003')
                time.sleep(.3)
    hook(model, monkeypatch, wait)
    code, rows = go('--tests', '2001,2003')
    assert code == 0 and len(seen) == 2
    assert 'U1 dizilmiyor' not in seen[0] and 'U1 dizilmiyor' in seen[1]
    assert [e['running'] for e in rows if e['type'] == 'restart'] == [True]
    assert [e['error'] for e in rows if e['type'] == 'task_end' and e.get('aborted')] == [None]
    assert not [e for e in rows if e['type'] == 'test_error']


def test_block_is_audited_again_after_a_restart_and_keeps_earlier_returns(go, model, monkeypatch):
    """2003 bloktan donmustu; 2001 yeniden baslatilinca blok yeniden denetlenir, donus kaydi kaybolmaz."""
    model.findings = ISSUE
    go('--tests', '2001,2002,2003')
    n, blocks = len(analyses(model, '2001')), model.count('blok')
    model.findings = []
    code, rows = go('--tests', '2001,2002,2003,3001', '--restart', '2001')
    assert code == 0 and len(analyses(model, '2001')) == n + 1 and not analyses(model, '3001')
    assert [e['key'] for e in rows if e['type'] == 'skipped'] == ['3001']
    assert model.count('blok') > blocks
    s = json.load(open(os.path.join(block_controller.OUT, 'block_controller_summary_%s.json' % DEMO), encoding='utf-8'))
    assert s['status'] == 'complete' and s['trigger_reconciliation']['summary_trigger_events'] == 1
    blocks = model.count('blok')
    go('--tests', '2001,2002,2003')
    assert model.count('blok') == blocks         # degismeyen blok yeniden denetlenmez


@pytest.mark.parametrize('cut', [True, False])
def test_restart_while_its_block_is_audited(go, model, monkeypatch, cut):
    """Denetim kesilse de istek geldigi anda bitse de blok yeni sonuctan sonra bastan denetlenir."""
    asked = []

    def wait(kind, user):
        if kind == 'blok' and not asked:
            asked.append(1)
            go.ask('2003')
            time.sleep(.3)
            if cut:
                live.check()
    hook(model, monkeypatch, wait)
    code, rows = go('--tests', '2001,2002,2003')
    ends = [e for e in rows if e['type'] == 'task_end' and e.get('aborted')]
    assert code == 0 and len(ends) == cut and len(analyses(model, '2003')) == 2
    order = [e['kind'] for e in rows if e['type'] == 'task']
    assert order[order.index('blok'):] == ['blok', 'analist', 'verifier', 'blok', 'son']


def test_restart_during_the_final_control_renews_the_report(go, model, monkeypatch):
    asked = []

    def wait(kind, user):
        if kind == 'son' and not asked:
            asked.append(1)
            go.ask('2003')
            time.sleep(.1)
    hook(model, monkeypatch, wait)
    code, rows = go('--tests', '2001,2003')
    assert code == 0 and [e['name'] for e in rows if e['type'] == 'stage'] == [
        'hazirlik', 'on_analiz', 'test', 'blok', 'son', 'test', 'blok', 'son']
    assert sum(e['type'] == 'report' for e in rows) == 2 and len(analyses(model, '2003')) == 2


def test_failed_restart_keeps_the_old_result(go, model, monkeypatch):
    go('--tests', '2003')
    old = saved('2003')

    def fail(kind, user):
        assert saved('2003') == old             # yenisi gelene kadar eskisi durur
        if kind == 'verifier':
            raise RuntimeError('API hatasi')
    hook(model, monkeypatch, fail)
    code, rows = go('--tests', '2003', '--restart', '2003')
    assert code == 0 and saved('2003') == old
    assert {e['kept'] for e in rows if e['type'] == 'test_error'} == {'ok'}


def test_half_done_restart_does_not_replace_the_old_result(go, model, monkeypatch):
    go('--tests', '2003')
    old, model.verifier_fails, seen = saved('2003'), model.count('verifier') + 1, []

    def look(kind, user):
        if kind == 'analist':
            seen.append(saved('2003') == old)
    hook(model, monkeypatch, look)
    go('--tests', '2003', '--restart', '2003')
    assert seen == [True, True] and saved('2003')['repair_rounds'] == 1


def test_first_result_of_a_failed_test_gets_a_block_audit(go, model, monkeypatch):
    """Analiz asamasinda hata alan test blok asamasinda yeniden baslatilir; blogu da denetlenir."""
    state = {'fail': True}

    def step(kind, user):
        if kind == 'analist' and 'TEST=2003' in user and state['fail']:
            raise ValueError('istek reddedildi')
        if kind == 'blok' and state['fail']:
            state['fail'] = False
            go.ask('2003')
            time.sleep(.1)
    hook(model, monkeypatch, step)
    code, rows = go('--tests', '2001,2002,2003')
    assert code == 0 and saved('2003')['incomplete'] is False
    s = json.load(open(os.path.join(block_controller.OUT, 'block_controller_summary_%s.json' % DEMO), encoding='utf-8'))
    assert '2003' in sum((c['occurrence_keys'] for c in s['chunks']), []) and s['status'] == 'complete'


@pytest.mark.parametrize('times,again', [(1, 0), (9, 1)], ids=['duzelir', 'duzelmez'])
def test_api_error_gets_one_more_try_before_the_blocks(go, model, monkeypatch, times, again):
    seen = []

    def fail(kind, user):
        if kind == 'analist':
            seen.append(user[:40])
            if 'TEST=2001' in user and sum('TEST=2001' in x for x in seen) <= times:
                raise agent_decide.ApiError('API hatasi')
            if 'TEST=2002' in user:
                raise ValueError('istek reddedildi')     # tekrar denemekle duzelmez
    hook(model, monkeypatch, fail)
    got, rows = go('--tests', '2001,2002,2003')
    kinds = [e['type'] for e in rows]
    assert [e['keys'] for e in rows if e['type'] == 'retry_failed'] == [['2001']]
    assert sum('TEST=2001' in x for x in seen) == 2 and sum('TEST=2002' in x for x in seen) == 1
    assert kinds.index('retry_failed') < next(i for i, e in enumerate(rows) if e.get('name') == 'blok')
    assert got == 1 and sum(e['type'] == 'test_error' and e['key'] == '2001' for e in rows) == 1 + again


def test_failed_test_takes_the_first_free_lane(go, model, monkeypatch):
    """Oburu hala surerken yeniden denenir; butun testlerin bitmesi beklenmez."""
    tries, slow = [], threading.Event()

    def step(kind, user):
        if kind == 'analist' and 'TEST=2001' in user:
            tries.append(1)
            if len(tries) == 1:
                raise agent_decide.ApiError('HTTP 500')
            slow.set()
        elif kind == 'analist' and 'TEST=2002' in user:
            assert slow.wait(10)
    hook(model, monkeypatch, step)
    code, rows = go('--tests', '2001,2002,2003')
    assert code == 0 and len(tries) == 2
    order = [(e['type'], e.get('key')) for e in rows]
    assert order.index(('retry_failed', None)) > order.index(('task', '2003'))      # sirada bekleyen once


@pytest.mark.parametrize('args', [(), ('--force',), ('--restart', '2001')], ids=['ilk', 'force', 'yeniden'])
@pytest.mark.parametrize('broken', [1, 2])
def test_finished_analyst_text_survives_a_verifier_error(go, model, monkeypatch, args, broken):
    """Verifier API hatasi alinca o turun analisti yeniden calismaz; kosunun basindaki force eskiyi yine atar."""
    if args:
        go('--tests', '2001')
    model.calls.clear()
    model.verifier_fails, seen = broken - 1, []

    def step(kind, user):
        if kind == 'verifier':
            seen.append(1)
            if len(seen) == broken:
                raise agent_decide.ApiError('HTTP 500')
    hook(model, monkeypatch, step)
    code, rows = go('--tests', '2001', *args)
    assert code == 0 and len(analyses(model, '2001')) == broken
    assert not saved('2001')['incomplete'] and any(e['type'] == 'draft' for e in rows)
    assert not [f for f in os.listdir(os.path.join(agentic.WORK, DEMO)) if f.endswith(('_taslak.json', '_yarim.json'))]


def test_restart_does_not_reuse_the_unfinished_text(go, model, monkeypatch):
    def step(kind, user):
        if kind == 'verifier':
            raise ValueError('istek reddedildi')
    hook(model, monkeypatch, step)
    go('--tests', '2001')
    monkeypatch.setattr(runner, 'chat', model)
    n = len(analyses(model, '2001'))
    go('--tests', '2001', '--restart', '2001')
    assert len(analyses(model, '2001')) == n + 1


def test_failed_calls_wait_longer_each_time(monkeypatch):
    waits = []
    monkeypatch.setattr(live, 'pause', waits.append)

    def down(*a, **kw):
        raise RuntimeError('HTTP 500')
    monkeypatch.setattr(agent_decide, '_post', down)
    with pytest.raises(agent_decide.ApiError):
        agent_decide.chat({'base_url': 'http://x', 'api_key': '', 'model': 'm', 'max_tokens': 1, 'timeout': 1,
                           'max_retries': 3}, [])
    assert waits == [5, 15, 60]


def test_silent_model_call_is_left_at_once(monkeypatch):
    """Model hic veri gondermiyorken de yeniden baslatma beklemez."""
    monkeypatch.setattr(live, 'interrupts', True)
    hang, out = threading.Event(), []
    monkeypatch.setattr(agent_decide, '_post', lambda *a: hang.wait(20))
    cfg = {'base_url': 'http://x', 'api_key': 'k', 'model': 'm', 'max_tokens': 1, 'max_retries': 3, 'timeout': 900}

    def work():
        with live.context(key='2003'):
            try:
                agent_decide.chat(cfg, [])
            except live.Aborted as e:
                out.append(e)
    t = threading.Thread(target=work)
    t.start()
    t0 = time.time()
    while not live.abort('2003') and time.time() - t0 < 5:
        time.sleep(.01)
    t.join(5)
    hang.set()
    assert out and time.time() - t0 < 4 and not live.abort('2003')


def test_late_request_is_never_lost(tmp_path):
    d = tmp_path / 'restart'
    d.mkdir()
    r = restarts.Restarts(str(d))
    (d / '2003').touch()
    assert r.close() is False and r.take() == ['2003']
    assert r.close() is True and not d.exists()
    with pytest.raises(OSError):
        (d / '2001').touch()            # sunucu "kapaniyor" der, istek sessizce kaybolmaz


# --- blok ve son kontrol: testler yeniden analiz edilmez

TESTS = ('--tests', '2001,2002,3001')          # iki blok


def audits(rows):
    return [e['tests'][0] for e in rows if e['type'] == 'task' and e['kind'] == 'blok' and not e.get('decide')]


def summary():
    return json.load(open(os.path.join(block_controller.OUT, 'block_controller_summary_%s.json' % DEMO), encoding='utf-8'))


def test_running_block_audit_is_cut_and_redone_alone(go, model, monkeypatch):
    asked = []

    def wait(kind, user):
        if kind == 'blok' and '"3001"' in user and not asked:
            asked.append(1)
            go.ask('blok@3001')
            for _ in range(100):
                time.sleep(.02)
                live.check()
    hook(model, monkeypatch, wait)
    code, rows = go(*TESTS)
    assert code == 0 and sorted(audits(rows)) == ['2001', '3001', '3001'] and model.count('analist') == 3
    assert [e['error'] for e in rows if e['type'] == 'task_end' and e.get('aborted')] == [None]
    assert summary()['chunk_errors'] == 0 and summary()['status'] == 'complete'


def test_failed_block_is_redone_during_the_run_and_a_finished_one_is_not(go, model, monkeypatch):
    seen = []

    def step(kind, user):
        if kind == 'blok' and '"3001"' in user:
            seen.append(1)
            if len(seen) == 1:
                raise ValueError('sunucu hatasi')
        elif kind == 'blok':
            time.sleep(.3)                  # 3001 hata alip kapandi, bu blok hala suruyor
            go.ask('blok@3001')
            time.sleep(.3)
    hook(model, monkeypatch, step)
    _code, rows = go(*TESTS)
    assert len(seen) == 2 and [bool(e['error']) for e in rows if e['type'] == 'block' and e['tests'] == ['3001']] == [True, False]

    def late(kind, user):
        if kind == 'son':
            go.ask('blok@2001')             # blok coktan basariyla bitti
            time.sleep(.1)
            monkeypatch.setattr(runner, 'chat', model)
    hook(model, monkeypatch, late)
    n = model.count('analist')
    _code, rows = go(*TESTS, '--restart-final')
    assert model.count('analist') == n and not audits(rows)


def test_only_the_asked_block_is_audited_after_the_run(go, model, monkeypatch):
    """Iki blok da hata aldi: biri yeniden denetlenir, oburu ekranda ve ozette hatali kalir."""
    def fail(kind, user):
        if kind == 'blok':
            raise ValueError('sunucu hatasi')
    hook(model, monkeypatch, fail)
    go(*TESTS)
    assert summary()['chunk_errors'] == 2
    monkeypatch.setattr(runner, 'chat', model)
    n = model.count('analist')
    code, rows = go(*TESTS, '--restart-block', '3001')
    assert code == 0 and audits(rows) == ['3001'] and model.count('analist') == n
    left = [(c['tests'], c.get('left')) for e in rows if e['type'] == 'blocks' for c in e['chunks']]
    assert sorted(left) == [(['2001', '2002'], 'hata'), (['3001'], None)] and summary()['chunk_errors'] == 1
    go(*TESTS, '--restart-block', '2002')           # bloktaki herhangi bir test blogu gosterir
    assert summary()['chunk_errors'] == 0 and model.count('analist') == n


def test_several_failed_blocks_are_redone_together(go, model, monkeypatch):
    """Biri kosu surerken istenir, ikisi birden bittikten sonra; sorunsuz blok yeniden denetlenmez."""
    broken = ['"2001"', '"3001"']

    def fail(kind, user):
        if kind == 'blok' and any(k in user for k in broken):
            raise ValueError('sunucu hatasi')
    hook(model, monkeypatch, fail)
    tests = ('--tests', '1001,2001,2002,3001')          # uc blok
    _code, rows = go(*tests)
    assert summary()['chunk_errors'] == 2 and len(audits(rows)) == 3
    broken.clear()
    n = model.count('analist')
    code, rows = go(*tests, '--restart-block', '2002,3001')
    assert code == 0 and sorted(audits(rows)) == ['2001', '3001'] and model.count('analist') == n
    assert summary()['chunk_errors'] == 0 and summary()['status'] == 'complete'

    broken[:] = ['"2001"', '"3001"']

    def once(kind, user):
        if kind == 'son' and broken:            # ikisi de hatali kaldi, istekler birlikte geldi
            broken.clear()
            go.ask('blok@2001')
            go.ask('blok@3001')
            time.sleep(.1)
        fail(kind, user)
    hook(model, monkeypatch, once)
    _code, rows = go(*tests, '--force')
    assert sorted(audits(rows)) == ['1001', '2001', '2001', '3001', '3001'] and summary()['chunk_errors'] == 0


def test_block_asked_during_the_final_control_runs_after_it_without_other_failed_blocks(go, model, monkeypatch):
    state = {'fail': True}

    def step(kind, user):
        if kind == 'blok' and state['fail']:
            raise ValueError('sunucu hatasi')
        if kind == 'son' and state['fail']:
            state['fail'] = False
            go.ask('blok@3001')
            time.sleep(.1)
    hook(model, monkeypatch, step)
    _code, rows = go(*TESTS)
    assert audits(rows).count('3001') == 2 and audits(rows).count('2001') == 1 and model.count('analist') == 3
    assert [e['name'] for e in rows if e['type'] == 'stage'][-4:] == ['blok', 'son', 'blok', 'son']


def test_final_control_is_cut_and_redone(go, model, monkeypatch):
    asked = []

    def wait(kind, user):
        if kind == 'son' and not asked:
            asked.append(1)
            go.ask('son@')
            for _ in range(100):
                time.sleep(.02)
                live.check()
    hook(model, monkeypatch, wait)
    code, rows = go(*TESTS)
    assert code == 0 and sum(e['type'] == 'task' and e['kind'] == 'son' for e in rows) == 2
    assert [e['reviewed'] for e in rows if e['type'] == 'report'] == [True] and model.count('analist') == 3


def test_failed_final_control_rereads_only_the_unread_part(go, model, monkeypatch):
    monkeypatch.setattr(final_control, 'CHUNK', 2)
    model.final = {'issues': [], 'edits': []}

    def fail(kind, user):
        if kind == 'son' and '"3001"' in user.split('TESTLER:')[1]:
            raise ValueError('sunucu hatasi')
    hook(model, monkeypatch, fail)
    _code, rows = go(*TESTS)
    assert [(e['reviewed'], len(e['errors'])) for e in rows if e['type'] == 'report'] == [(False, 1)]
    monkeypatch.setattr(runner, 'chat', model)
    n = len(model.calls)
    _code, rows = go(*TESTS, '--restart-final')
    assert [c['kind'] for c in model.calls[n:]] == ['son'] and [
        e['reviewed'] for e in rows if e['type'] == 'report'] == [True]


def test_check_of_a_fix_is_cut_and_repeated_from_the_screen(go, model, monkeypatch):
    seen = []

    def wait(kind, user):
        if kind == 'blok' and 'DUZELTILENLER' in user:
            seen.append(user)
            if len(seen) == 1:
                go.ask('blok@2003')
                end = time.time() + 5
                while time.time() < end:
                    live.check()
                    time.sleep(.01)
    model.findings = ISSUE
    hook(model, monkeypatch, wait)
    code, rows = go()
    audits = model.count('blok')
    assert code == 0 and len(seen) == 2 and model.count('kontrol') == 1
    done = [r for r in rows if r['type'] == 'block_check']
    assert len(done) == 1 and not done[0]['error'] and '2003' in done[0]['checked']
    assert audits == sum(1 for r in rows if r['type'] == 'block')      # blok bastan denetlenmedi


def test_screen_is_told_when_a_returned_test_stays_unfixed(go, model, monkeypatch):
    model.findings = ISSUE

    def fail(kind, user):
        if kind == 'analist' and '[block_controller:' in user:
            raise ValueError('sunucu hatasi')
    hook(model, monkeypatch, fail)
    _code, rows = go()
    gone = [r for r in rows if r['type'] == 'not_fixed']
    assert [r['key'] for r in gone] == ['2003'] and 'sunucu hatasi' in gone[0]['error']


def told(rows):
    """Ekrana bildirilen tahmin ile gercekte olan: (bloklar, bolumler, modelin denetledigi bloklar, okudugu bolumler)"""
    p = next(e for e in rows if e['type'] == 'audit_plan')
    return ({tuple(c['tests']): c['state'] for c in p['blocks']}, [c['state'] for c in p['finals']],
            {tuple(e['tests']) for e in rows if e['type'] == 'block' and not e['cached']},
            next((e['count'] for e in rows if e['type'] == 'final_chunks'), 0))


def matches(rows, same_text=False):
    """same_text: sahte model yeniden yazarken ayni metni verir; bolum bu yuzden yeniden okunmaz."""
    blocks, finals, audited, read = told(rows)
    assert {t for t, st in blocks.items() if st in ('yenilenir', 'yeni')} == audited
    assert same_text or not finals or finals.count('yenilenir') == read
    return sorted(blocks.values()), finals


def test_screen_is_told_which_earlier_audits_will_be_used(go, model, data):
    first = matches(go('--tests', '2001,2002,3001')[1])
    assert set(first[0]) == {'yeni'} and first[1] == []             # ilk kosu: onceki denetim yok
    blocks, finals = matches(go('--tests', '2001,2002,3001')[1])
    assert set(blocks) == {'kayitli'} and set(finals) == {'kayitli'}
    blocks, finals = matches(go('--tests', '2001,2002,2003,3001')[1])       # onceden sonucu olmayan test
    assert blocks == ['kayitli', 'yenilenir'] and finals == ['yenilenir']
    blocks, _finals = matches(go('--tests', '2001,2002,2003,3001', '--restart', '3001')[1], same_text=True)
    assert blocks == ['kayitli', 'yenilenir']
    card_info._RUN.clear()
    card_info.save(DEMO, 'U1 dizilmiyor', '2002')                   # girdisi degisen test
    blocks, _finals = matches(go('--tests', '2001,2002,2003,3001')[1])
    assert blocks == ['kayitli', 'yenilenir']
    blocks, _finals = matches(go('--tests', '2001,2002,2003,3001', '--force')[1])
    assert blocks == ['yenilenir', 'yenilenir'] and set(finals_of(DEMO)) == {'kayitli'}


def finals_of(card):
    return [c['state'] for c in final_control.plan(card, run_agentic.load_results(card), [])]


def test_from_scratch_reads_every_new_text_and_resumes_where_it_stopped(go, model, monkeypatch):
    """Kutu isaretliyken kayitli denetim kullanilmaz; yarida kalirsa devaminda biten blok ve bolum yinelenmez."""
    keys = ('--tests', '2001,2002,3001')
    go(*keys)
    state = {'fail': True}

    def step(kind, user):
        if kind == 'blok' and '"3001"' in user and state['fail']:
            raise ValueError('kesildi')
    hook(model, monkeypatch, step)
    model.calls.clear()
    rows = go(*keys, '--force')[1]
    assert model.count('analist') == 3 and model.count('son') == 1
    assert not [e for e in rows if e['type'] == 'task' and e.get('changed')]        # hizli degil, tam denetim
    done = {tuple(e['tests']): e['error'] for e in rows if e['type'] == 'block'}
    assert not done[('2001', '2002')] and done[('3001',)]
    state['fail'] = False
    model.calls.clear()
    rows = go(*keys)[1]
    assert not model.count('analist') and not model.count('son') and model.count('blok') == 1
    assert {tuple(e['tests']) for e in rows if e['type'] == 'block' and not e['cached']} == {('3001',)}
    model.calls.clear()
    go(*keys)
    assert not model.calls


def test_a_failing_audit_plan_does_not_stop_the_run(go, model, monkeypatch):
    monkeypatch.setattr(block_controller, 'plan', lambda *a: 1 / 0)
    code, rows = go('--tests', '2001')
    assert code == 0 and not [e for e in rows if e['type'] == 'audit_plan'] and rows[-1]['type'] == 'run_end'


def test_every_thinking_layer_uses_the_thinking_temperature(go, model):
    model.findings = ISSUE
    assert go()[0] == 0
    on = {(c['kind'], c['temperature']) for c in model.calls if c['thinking']}
    assert {k for k, _t in on} >= {'analist', 'verifier', 'blok', 'kontrol', 'son'} and {t for _k, t in on} == {0.6}
    assert {c['temperature'] for c in model.calls if not c['thinking']} == {0.0}


def heat(model, *kinds):
    return [c['temperature'] for c in model.calls if c['kind'] in kinds]


def test_restarted_test_is_asked_one_step_hotter(go, model):
    go('--tests', '2003')
    model.calls.clear()
    model.verifier_fails = 1
    go('--tests', '2003', '--restart', '2003')
    assert heat(model, 'analist', 'verifier') == [0.6, 0.6, 1.0, 1.0]
    assert heat(model, 'blok', 'son') == [0.6, 0.6]         # kendiliginden yenilenen denetim olagan sicaklikta


def test_test_restarted_during_the_run_is_hotter_and_its_block_is_not(go, model, cut_verifier):
    temps = cut_verifier(1, '2003')
    go('--tests', '2003')
    assert temps == [0.0, 0.6] and heat(model, 'analist') == [0.0, 0.6] and heat(model, 'blok') == [0.6]


@pytest.mark.parametrize('during', [False, True])
def test_restarted_block_is_hotter_until_it_succeeds(go, model, monkeypatch, during):
    left = [1]

    def fail(kind, user):
        if kind == 'blok' and '"3001"' in user and left:
            left.pop()
            raise ValueError('sunucu hatasi')
        if kind == 'son' and during and not heat(model, 'son'):
            go.ask('blok@3001')
            time.sleep(.1)
    hook(model, monkeypatch, fail)
    go('--tests', '3001')
    if not during:
        go('--tests', '3001', '--restart-block', '3001')
    assert heat(model, 'blok') == [1.0]         # hata alan ilk cagri sayilmaz
    go('--tests', '3001', '--restart', '3001')
    assert heat(model, 'blok') == [1.0, 0.6, 0.6]       # once kisa, sonra tam denetim


def test_restarted_check_of_a_fix_is_hotter(go, model, monkeypatch):
    left = [1]

    def fail(kind, user):
        if 'DUZELTILENLER' in user and left:
            left.pop()
            raise ValueError('sunucu hatasi')
    model.findings = ISSUE
    hook(model, monkeypatch, fail)
    go()
    assert not heat(model, 'kontrol')
    go('--restart-block', '2003')
    assert heat(model, 'kontrol') == [1.0]


@pytest.mark.parametrize('during', [False, True])
def test_restarted_final_control_is_hotter(go, model, monkeypatch, during):
    left = [1]

    def fail(kind, user):
        if kind == 'son' and left:
            left.pop()
            if during:
                go.ask('son@')
                time.sleep(.3)
            raise ValueError('sunucu hatasi')
    hook(model, monkeypatch, fail)
    go(*TESTS)
    if not during:
        go(*TESTS, '--restart-final')
    assert heat(model, 'son') == [1.0]


# ---- yalniz verifier -----------------------------------------------------------------------

@pytest.fixture
def cut_verifier(go, model, monkeypatch):
    """cut_verifier(n, istek...): n. verifier cagrisi surerken ekrandan istek gelir. Donen: sicakliklar."""
    def arm(n, *asks):
        temps = []

        def chat(cfg, messages, **kw):
            if messages[0]['content'].startswith('# V'):
                temps.append(kw.get('temperature'))
                if len(temps) == n:
                    for a in asks:
                        go.ask(a)
                    time.sleep(.3)
                    live.check()
            return model(cfg, messages, **kw)
        monkeypatch.setattr(runner, 'chat', chat)
        return temps
    return arm


def test_only_the_verifier_starts_over(go, model, cut_verifier):
    temps = cut_verifier(1, 'verifier@2003')
    code, rows = go('--tests', '2003')
    assert code == 0 and model.count('analist') == 1 and temps == [0.0, 0.6]
    assert [e['late'] for e in rows if e['type'] == 'restart_verifier'] == [False]
    assert not [e for e in rows if e['type'] in ('restart', 'test_error')]
    tasks = [e for e in rows if e['type'] == 'task' and e['kind'] == 'verifier']
    assert [bool(e.get('again')) for e in tasks] == [False, True] and tasks[0]['lane'] == tasks[1]['lane']
    assert saved('2003')['verifier']['pass'] and saved('2003')['repair_rounds'] == 0


def test_verifier_of_a_repair_round_keeps_the_round_and_its_text(go, model, cut_verifier):
    model.verifier_fails = 1
    temps = cut_verifier(2, 'verifier@2003')
    code, rows = go('--tests', '2003')
    assert code == 0 and model.count('analist') == 2 and temps == [0.0, 0.6, 1.0]
    assert [e['round'] for e in rows if e['type'] == 'task' and e['kind'] == 'verifier'] == [1, 2, 2]
    assert [c['thinking'] for c in model.calls if c['kind'] == 'verifier'] == [False, True]
    assert saved('2003')['repair_rounds'] == 1 and not saved('2003')['incomplete']


def test_restarted_verifier_keeps_the_third_round_temperature(go, model, cut_verifier):
    model.verifier_fails = 2
    temps = cut_verifier(3, 'verifier@2003')
    assert go('--tests', '2003')[0] == 0 and temps == [0.0, 0.6, 1.0, 1.0]


def test_verifier_after_a_block_finding_starts_over_alone(go, model, cut_verifier):
    model.findings = ISSUE
    cut_verifier(2, 'verifier@2003')
    code, rows = go('--tests', '2003')
    assert code == 0 and len([e for e in rows if e['type'] == 'restart_verifier' and not e['late']]) == 1
    assert [e['kind'] for e in rows if e['type'] == 'task'][1:7] == ['analist', 'verifier', 'blok', 'analist', 'verifier', 'verifier']


@pytest.mark.parametrize('asks', [['2003'], ['2003', 'verifier@2003']])
def test_full_restart_during_the_verifier_still_calls_the_analyst(go, model, cut_verifier, asks):
    temps = cut_verifier(1, *asks)
    code, _rows = go('--tests', '2003')
    assert code == 0 and model.count('analist') == 2 and temps == [0.0, 0.6]


def test_verifier_request_without_a_running_verifier_is_dropped(go, model, monkeypatch):
    def ask(kind, user):
        if kind == 'blok':
            go.ask('verifier@2003')
            time.sleep(.3)
    hook(model, monkeypatch, ask)
    code, rows = go('--tests', '2003')
    assert code == 0 and all(e['late'] for e in rows if e['type'] == 'restart_verifier')
    assert model.count('verifier') == model.count('analist') == 1


def test_blocks_are_told_before_the_tests_and_can_be_asked_then(go, model, monkeypatch):
    """Durdurulan kosudan sonra tek test yeniden baslatilir: ekran bloklari hemen gosterir. Test islenirken istenen
    blok ile o sirada yeniden baslatilan testin blogu da denetlenir; istenmeyen blok denetlenmez."""
    keys = ['--tests', '1001,1002,2001,2002,3001']
    go(*keys, '--no-block-controller')
    go(*keys, '--restart-block', '2001')
    plan = next(e for e in go(*keys, '--restart', '2001', '--no-block-controller')[1] if e['type'] == 'audit_plan')
    assert [(c['family'][:4], c['state'], c.get('left')) for c in plan['blocks']] == [
        ('1000', 'atlanir', 'yok'), ('2000', 'yenilenir', None), ('3000', 'atlanir', 'yok')]

    def ask(kind, user):
        if kind == 'analist' and 'TEST=2001' in user:
            for x in asks:
                go.ask(x)
            time.sleep(.3)
    hook(model, monkeypatch, ask)
    asks = ['blok@1001']
    rows = go(*keys, '--restart', '2001')[1]
    assert {e['tests'][0] for e in rows if e['type'] == 'block' and not e['cached']} == {'1001', '2001'}
    assert [c.get('left') for e in rows if e['type'] == 'blocks' for c in e['chunks']] == ['yok', None, 'yok']     # 1001 sonra istendi
    asks = ['3001']
    rows = go(*keys, '--restart', '2001')[1]
    plan = next(e for e in rows if e['type'] == 'audit_plan')['blocks']
    assert (plan[0]['state'], plan[0]['found']) == ('kayitli', 0)
    assert '3001' in {e['tests'][0] for e in rows if e['type'] == 'block' and not e['cached']}
