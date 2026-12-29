# -*- coding: utf-8 -*-
"""Katmanlar ve geri gonderme donguleri (sahte modelle; metin kalitesini olcmez)."""
import contextlib
import copy
import json
import threading
import time
import types

import pytest

import agent_decide
import agentic
import block_controller
import evidence
import final_control
import run_agentic
import runner
from conftest import DEMO, reply

FINDING = [{'test': '2003', 'severity': 'major', 'issue': 'kardeş testle çelişiyor',
            'correction': 'düzelt'}]


def run(test='2003', card=DEMO, cfg=None, **kw):
    return agentic.run_test(card, test, test, cfg or {}, result_key=test, **kw)


def test_clean_test_needs_one_round_without_thinking(model):
    r = run()
    assert model.order() == ['analist', 'verifier'] and r['repair_rounds'] == 0
    assert [c['thinking'] for c in model.calls] == [False, False]


def test_verifier_issue_returns_to_analyst_with_thinking(model):
    model.verifier_fails = 1
    r = run()
    assert model.order() == ['analist', 'verifier'] * 2
    assert [c['thinking'] for c in model.calls] == [False, False, True, True]
    assert all(c['thinking'] == c['same_key'] for c in model.calls)
    assert 'DUZELTME TALIMATI' in model.calls[2]['user'] and r['verifier']['pass']


@pytest.mark.parametrize('damage', [
    lambda a: a['facts'].update(value_text='9 V'), lambda a: a.update(q4=[]),
    lambda a: a.update(q5=[]), lambda a: a.update(q4=[{'ref': 'R999', 'reason': 'x'}])])
def test_rule_finding_alone_returns_to_analyst(model, damage):
    model.break_analysis = damage
    r = run()
    assert model.order() == ['analist', 'verifier'] * 2
    assert r['deterministic_issues'] == [] and r['verifier']['pass']


def test_repairs_stop_after_two_rounds(model):
    model.verifier_fails = 99
    r = run()
    assert model.count('analist') == 3 and not r['verifier']['pass']


def test_temperature_follows_thinking_and_the_round(model):
    model.verifier_fails = 99
    run()
    assert [c['temperature'] for c in model.calls] == [0.0, 0.0, 0.6, 0.6, 1.0, 1.0]
    model.calls.clear()
    agentic.escalate_test(DEMO, '2003', {}, feedback='düzelt', key='2003')       # 4. tur
    assert [c['temperature'] for c in model.calls] == [1.0, 1.0]


def test_temperature_setting_does_not_expire_saved_results(model):
    model.verifier_fails = 99
    cfg = {'thinking_temperature': 0.7, 'thinking_temperature_late': 0.9}
    run(cfg=cfg)
    assert [c['temperature'] for c in model.calls] == [0.0, 0.0, 0.7, 0.7, 0.9, 0.9]
    model.calls.clear()
    run(cfg={})
    assert not model.calls


@pytest.mark.parametrize('lines, want', [
    ('', (0.6, 1.0)), ('THINKING_TEMPERATURE=0,8\nTHINKING_TEMPERATURE_LATE=\n', (0.8, 1.0)),
    ('THINKING_TEMPERATURE=0\nTHINKING_TEMPERATURE_LATE=0.9\n', (0.0, 0.9))])
def test_temperatures_come_from_the_settings_file(tmp_path, monkeypatch, lines, want):
    for k in ('THINKING_TEMPERATURE', 'THINKING_TEMPERATURE_LATE'):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / '.env'
    env.write_text('WORKER_BASE_URL=http://x\nWORKER_API_KEY=k\nWORKER_MODEL=m\n' + lines, encoding='utf-8')
    cfg = agent_decide.load_env(str(env))
    assert (cfg['thinking_temperature'], cfg['thinking_temperature_late']) == want


def test_verifier_cannot_dismiss_wrong_limit(data):
    det = [{'severity': 'critical', 'area': 'limit', 'message': 'limit degeri uyusmuyor'}]
    ver = {'det_reviews': [{'area': 'limit', 'message': 'limit degeri uyusmuyor',
                            'verdict': 'false_positive'}]}
    assert agentic._confirm_det(det, ver) == (det, [])


@pytest.mark.parametrize('text,unit', [('2.49–2.51 V', 'V'), ('2,49 - 2,51 V', 'volt')])
def test_equivalent_limit_spelling_is_not_an_error(data, text, unit):
    cc = evidence.condition_card(DEMO, '2003')
    a = {'facts': {'value_text': text, 'unit': unit}}
    assert not [i for i in agentic.deterministic_issues(cc, a) if i['area'] in ('limit', 'unit')]


@pytest.mark.parametrize('spent', [0, 2])
def test_block_finding_returns_to_analyst_even_if_repairs_spent(model, spent):
    model.verifier_fails, model.findings = spent, FINDING
    run()
    before = model.count('analist')
    s = block_controller.audit_card(DEMO, {})
    assert model.count('analist') == before + 1 and s['status'] == 'complete'
    assert model.order()[-3:] == ['analist', 'verifier', 'kontrol'] and model.calls[-3]['thinking'] is True


def chunk():
    s = json.load(open(block_controller.OUT + '/block_controller_summary_%s.json' % DEMO, encoding='utf-8'))
    c = next(c for c in s['chunks'] if '2003' in c['occurrence_keys'])
    return json.load(open(block_controller.OUT + '/' + c['file'], encoding='utf-8'))


def test_fixed_text_is_read_once_with_its_finding(model):
    for t in ('2001', '2002', '2003'):
        run(t)
    model.findings = FINDING + [dict(FINDING[0], test='2001')]
    s = block_controller.audit_card(DEMO, {})
    user = [c['user'] for c in model.calls if c['kind'] == 'kontrol']
    assert len(user) == 1 and model.order()[-1] == 'kontrol'        # iki duzeltme de bitince, bir cagri
    fixed, others = user[0].split('DUZELTILENLER:')[1].split('DIGER_TESTLER:')
    rows = json.loads(fixed)
    assert {r['key'] for r in rows} == {'2001', '2003'} and [r['key'] for r in json.loads(others)] == ['2002']
    assert all(r['bulgular'][0]['issue'] == FINDING[0]['issue'] and r['eski'] and r['yeni'] for r in rows)
    assert s['complete'] and 'check' not in chunk()
    block_controller.audit_card(DEMO, {})
    assert model.count('kontrol') == 1 and model.count('blok') == 1


def test_finding_that_persists_returns_once_more_then_needs_review(model):
    run()
    before = model.count('analist')
    model.findings, model.after_fix = FINDING, [FINDING, FINDING, FINDING]
    s = block_controller.audit_card(DEMO, {})
    assert model.count('analist') == before + 2 and model.count('kontrol') == 2
    assert s['status'] == 'needs_review' and s['trigger_reconciliation']['match']
    doc = final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {}, ai=False)
    assert next(t for t in doc['tests'] if t['key'] == '2003')['status'] == 'incele'


def test_second_fix_can_resolve_the_finding(model):
    run()
    model.findings, model.after_fix = FINDING, [FINDING]
    s = block_controller.audit_card(DEMO, {})
    assert s['complete'] and model.count('kontrol') == 2


def test_verifier_and_next_round_see_what_the_block_asked(model):
    run()
    n = len(model.calls)
    model.verifier_fails, model.findings = 2, FINDING       # duzeltmenin ilk turuna itiraz eder
    s = block_controller.audit_card(DEMO, {})
    calls = [c for c in model.calls[n:] if c['kind'] in ('analist', 'verifier')]
    assert [c['kind'] for c in calls] == ['analist', 'verifier'] * 2 and s['complete']
    assert all(FINDING[0]['issue'] in c['user'] for c in calls)
    assert all(('geri aldirma' in c['user']) == (c['kind'] == 'verifier') for c in calls)
    assert 'BLOK KONTROLCUNUN' not in ''.join(c['user'] for c in model.calls[:n]) and 'bunu geri alma' in calls[2]['user']


def test_fix_rejected_by_the_verifier_is_not_checked(model):
    run()
    model.verifier_fails, model.findings = 99, FINDING
    s = block_controller.audit_card(DEMO, {})
    assert s['failed'] == 1 and model.count('kontrol') == 0


@pytest.mark.parametrize('bad', [[None], ['bozuk']])
def test_failed_check_is_reported_and_only_it_is_repeated(model, bad):
    run()
    model.findings, model.after_fix = FINDING, bad
    s = block_controller.audit_card(DEMO, {})
    assert s['chunk_errors'] == 1 and not s['complete'] and chunk()['check']
    assert block_controller.audit_card(DEMO, {}, asked=set())['chunk_errors'] == 1      # baskasinin istegi
    n = model.count('analist'), model.count('blok'), model.count('kontrol')
    s = block_controller.audit_card(DEMO, {}, asked={'2003'}, renew={'2003'})
    assert s['complete'] and (model.count('analist'), model.count('blok')) == n[:2]
    assert model.count('kontrol') == n[2] + 1 and 'check' not in chunk()


@pytest.fixture
def slow_audit(model, monkeypatch):
    """Parcalar tek testlik; 2003 bulgulu, 3001 izin verilene kadar surer. Ayni anda kosan is sayilir."""
    log = types.SimpleNamespace(release=threading.Event(), active=0, peak=0, order=[])
    lock = threading.Lock()

    @contextlib.contextmanager
    def busy(name):
        with lock:
            log.active += 1
            log.peak = max(log.peak, log.active)
            log.order.append(name)
        try:
            time.sleep(.02)
            yield
        finally:
            with lock:
                log.active -= 1

    def audit_chunk(card, fam, keys, cfg, logp=None):
        with busy('denetim ' + keys[0]):
            if keys == ['3001']:
                log.freed = log.release.wait(5)
            return {'findings': [dict(FINDING[0])] if keys == ['2003'] else [],
                    'family_notes': [], 'escalated': []}
    real = agentic.escalate_test

    def escalate_test(card, test, cfg, **kw):
        with busy('duzeltme ' + kw['key']):
            r = real(card, test, cfg, **kw)
        log.release.set()
        return r
    monkeypatch.setattr(block_controller, 'audit_chunk', audit_chunk)
    monkeypatch.setattr(agentic, 'escalate_test', escalate_test)
    for t in ('2001', '2002', '2003', '3001'):
        run(t)
    return log


def test_fix_starts_without_waiting_for_other_chunks(slow_audit):
    s = block_controller.audit_card(DEMO, {}, chunk_size=1, workers=2)
    assert slow_audit.freed and s['status'] == 'complete'     # duzeltme, 3001 denetimi surerken bitti
    assert slow_audit.order.index('denetim 2003') < slow_audit.order.index('duzeltme 2003')
    assert slow_audit.order.count('duzeltme 2003') == 1


@pytest.mark.parametrize('workers', [1, 2])
def test_audits_and_fixes_share_the_call_limit(slow_audit, workers):
    slow_audit.release.set()
    block_controller.audit_card(DEMO, {}, chunk_size=1, workers=workers)
    assert slow_audit.peak == workers and 'duzeltme 2003' in slow_audit.order


def test_failed_chunk_does_not_stop_the_others(slow_audit, monkeypatch):
    slow_audit.release.set()
    ok = block_controller.audit_chunk
    monkeypatch.setattr(block_controller, 'audit_chunk', lambda c, f, keys, *a, **k:
                        1 / 0 if keys == ['2001'] else ok(c, f, keys, *a, **k))
    s = block_controller.audit_card(DEMO, {}, chunk_size=1, workers=2)
    assert s['chunk_errors'] == 1 and s['counts']['escalation_resolved'] == 1


def test_block_escalation_limit_is_reported(model):
    model.findings = FINDING
    run()
    for _ in range(3):
        s = block_controller.audit_card(DEMO, {}, force=True)
        model.findings = [dict(FINDING[0], issue=FINDING[0]['issue'] + ' yine')]
        p = agentic.RESULTS + '/%s/2003.json' % DEMO
        r = json.load(open(p, encoding='utf-8'))
        r['triggers'] = [dict(t, eid='x', finding_ids=[], feedback='') for t in r['triggers']]
        json.dump(r, open(p, 'w', encoding='utf-8'))
    assert s['needs_review'] == 1 and not s['complete']


def change_limit(data):
    seq = copy.deepcopy(evidence.card_obj(DEMO).full)
    s = next(x for x in seq['steps'] if x['step_id'] == '2003')
    s['aciklama_metni'] = s['aciklama_metni'].replace('2.49', '2.45')
    s['limit'].update(alt_sinir=2.45, kosullar=[])
    data(DEMO, seq=seq)


def test_cache_reused_until_input_changes(model, data):
    run(), run()
    assert model.count('analist') == 1
    change_limit(data)
    assert run()['condition_card']['facts']['limit_text'] == '2.45 - 2.51 V'
    assert model.count('analist') == 2


def test_old_record_without_fingerprint(model, data):
    r = run()
    r.pop('input_fingerprint')
    agentic._save_result(DEMO, '2003', r)
    run()
    assert model.count('analist') == 1
    change_limit(data)
    run()
    assert model.count('analist') == 2


def test_block_audit_renewed_when_input_changes(model, data):
    run()
    block_controller.audit_card(DEMO, {}), block_controller.audit_card(DEMO, {})
    assert model.count('blok') == 1
    change_limit(data)
    run()
    block_controller.audit_card(DEMO, {})
    assert model.count('blok') == 2


def test_card_context_short_constant_and_optional(model):
    agentic.synthesize(DEMO, {})
    run('2001'), run('2003')
    a = [c['system'] for c in model.calls if c['kind'] == 'analist']
    assert 'KART OZETI' in a[0] and a[0] == a[1]
    base = len(agentic.system_prompt('analyst_system.md'))
    assert len(a[0]) - base < agentic.CARD_CONTEXT_TOKENS * 3 + 400
    run('2002', cfg={'card_context': 0})
    assert 'KART OZETI' not in [c['system'] for c in model.calls if c['kind'] == 'analist'][-1]
    assert not any('KART OZETI' in c['system'] for c in model.calls if c['kind'] == 'verifier')


def test_tests_run_in_parallel_and_block_audit_follows(model, monkeypatch):
    lock, live, peak = threading.Lock(), [0], [0]

    def slow(cfg, messages, **kw):
        if messages[0]['content'].startswith('# Blok'):
            return model(cfg, messages, **kw)
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(.05)
        try:
            return model(cfg, messages, **kw)
        finally:
            with lock:
                live[0] -= 1
    monkeypatch.setattr(runner, 'chat', slow)
    monkeypatch.setattr(runner, 'load_cfg', lambda: {'test_workers': 3})
    monkeypatch.setattr('sys.argv', ['x', '--cards', DEMO, '--all-numbered'])
    assert run_agentic.main() == 0
    assert peak[0] == 3
    # her analist cagrisi tek teste aittir
    heads = [c['user'].split('\n')[0] for c in model.calls if c['kind'] == 'analist']
    assert len(heads) == len(set(heads)) == 10
    order = model.order()
    assert order[0] == 'kart' and order.index('blok') > max(
        i for i, k in enumerate(order) if k == 'verifier')
    assert order[-1] == 'son'


def test_render_only_needs_no_api(model, monkeypatch):
    run()
    monkeypatch.setattr(runner, 'load_cfg', lambda: pytest.fail('API ayari okunmamali'))
    monkeypatch.setattr('sys.argv', ['x', '--cards', DEMO, '--render-only'])
    n = len(model.calls)
    assert run_agentic.main() == 0 and len(model.calls) == n


def test_unknown_test_gives_clear_error(model):
    with pytest.raises(ValueError, match='9999'):
        run('9999')


def tool_call(args):
    return {'choices': [{'message': {'content': '', 'reasoning': 'düşünce', 'tool_calls': [
        {'id': '1', 'function': {'name': 'submit_analysis', 'arguments': args}}]}}]}


def test_submit_ends_loop_and_broken_arguments_are_retried(monkeypatch):
    seen, answers = [], [tool_call('{"analysis": {"q1": '), tool_call('{"analysis": {"q1": "x"}}')]

    def chat(cfg, messages, **kw):
        seen.append(copy.deepcopy(messages))
        return answers.pop(0)
    monkeypatch.setattr(runner, 'chat', chat)
    out = runner.run_tool_loop({}, 's', 'u', [{}], {'submit_analysis': lambda analysis: {}},
                               thinking=True)
    assert json.loads(out) == {'q1': 'x'} and len(seen) == 2
    assert seen[1][2]['reasoning'] == 'düşünce' and 'hatali' not in seen[1][3]['content']
    assert 'gecerli JSON degil' in seen[1][3]['content']


def test_probe_detects_ignored_thinking_setting(monkeypatch):
    monkeypatch.setattr(agent_decide, 'chat', lambda *a, **k: reply({'x': 1}))
    r = agent_decide.probe({'model': 'm', 'base_url': 'u'})
    assert r['thinking_ok'] is False and any('dusunme ayari' in n for n in r['notes'])


def test_bad_request_is_not_retried(monkeypatch):
    class R:
        status_code, text = 400, 'context length exceeded'
    n = []
    monkeypatch.setattr(agent_decide.requests, 'post', lambda *a, **k: n.append(1) or R())
    cfg = {'model': 'm', 'base_url': 'u', 'api_key': 'k', 'max_tokens': 1, 'timeout': 1,
           'max_retries': 3}
    with pytest.raises(ValueError, match='context length'):
        agent_decide.chat(cfg, [])
    assert len(n) == 1


def header_audit(model, **kw):
    for t in ('1000', '2000', '3000'):
        run(t)
    model.findings = [dict(FINDING[0], test='2000', **kw)]
    n = model.count('analist')
    return block_controller.audit_card(DEMO, {}), model.count('analist') - n


@pytest.mark.parametrize('area,sent', [('celiski', 1), ('metin', 1), ('', 1), ('eksik', 0)])
def test_group_header_returns_to_analyst_only_for_a_real_text_error(model, area, sent):
    s, n = header_audit(model, area=area)
    assert n == sent and s['status'] == 'complete' and s['counts']['findings'] == sent
    assert model.count('blok') == 1 and model.count('kontrol') == sent
    assert '"q3": "Amaç."' in next(c['user'] for c in model.calls if c['kind'] == 'blok')


def test_group_header_that_stays_wrong_needs_review(model):
    for t in ('1000', '2000', '3000'):
        run(t)
    model.verifier_fails = 99
    model.findings = [dict(FINDING[0], test='2000', area='celiski')]
    s = block_controller.audit_card(DEMO, {})
    doc = final_control.finalize(DEMO, {}, lambda: run_agentic.load_results(DEMO), {}, ai=False)
    t = next(t for t in doc['tests'] if t['key'] == '2000')
    assert s['status'] == 'incomplete' and t['is_group'] and t['status'] == 'incele'
    assert any(x.startswith('Blok Denetleyici') for x in t['review_reasons'])
