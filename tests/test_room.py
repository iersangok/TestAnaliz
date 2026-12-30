# -*- coding: utf-8 -*-
"""Token sinirinda kesilen cevap: hangi durumda, hangi sinirla yeniden sorulur."""
import json

import pytest

import agent_decide
import agentic
import block_controller
import final_control
import live
import runner
from conftest import DEMO, reply

BROKEN = {'message': {'content': '{"q1": "yarım'}, 'finish_reason': 'length'}
GOOD = dict(reply({'q1': 'x'})['choices'][0], finish_reason='stop')
LOOP = {'message': {'content': '', 'reasoning': 'Bu hattı yeniden kontrol etmeliyim. ' * 400},
        'finish_reason': 'length'}
CUT_CALL = {'finish_reason': 'length', 'message': {'content': '', 'tool_calls': [
    {'id': '1', 'function': {'name': 'submit_analysis', 'arguments': '{"analysis": {"q1": "ya'}}]}}


@pytest.fixture
def ask(monkeypatch):
    """Verilen cevaplari sirayla dondurur; sinirlari ve olaylari kaydeder. Son cevap tekrarlanir."""
    def run(*answers, call=None, limit=1000, window=None):
        limits, steps, left = [], [], list(answers)

        def chat(cfg, messages, max_tokens=None, **kw):
            limits.append(max_tokens)
            a = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(a, Exception):
                raise a
            return {'choices': [a], 'usage': {'prompt_tokens': 100}}
        monkeypatch.setattr(runner, 'chat', chat)
        monkeypatch.setattr(agent_decide, 'context_window', lambda cfg: window)
        monkeypatch.setattr(live, 'step', lambda t, **d: steps.append(dict(d, type=t)))
        room = runner.Room(limit)
        run.out = call() if call else runner.run_tool_loop(
            {}, 's', 'u', [], {'submit_analysis': lambda analysis: {}}, max_tokens=room)
        run.why, run.steps = room.why, [s for s in steps if s['type'] in ('cut', 'limit_refused')]
        return limits
    return run


@pytest.mark.parametrize('cut', [BROKEN, CUT_CALL])
def test_cut_answer_gets_half_more_twice_then_stops(ask, cut):
    assert ask(cut, GOOD) == [1000, 1500] and json.loads(ask.out) == {'q1': 'x'} and not ask.why
    assert ask(cut, cut, GOOD) == [1000, 1500, 2000]
    assert ask(cut) == [1000, 1500, 2000] and '2.000 token sınırında kesildi' in ask.why
    assert [(s['limit'], s['next']) for s in ask.steps] == [(1000, 1500), (1500, 2000), (2000, None)]


def test_repeating_model_and_usable_answer_do_not_raise_the_limit(ask):
    assert ask(LOOP) == [1000] and 'tekrarladı' in ask.why
    assert ask(dict(GOOD, finish_reason='length')) == [1000] and not ask.why


def test_long_normal_text_is_not_a_repeat():
    text = open(agentic.__file__, encoding='utf-8').read()
    assert not runner._repeats({'content': text[:20000]}) and runner._repeats(LOOP['message'])
    assert runner._repeats({'content': text[:20000] + text[3000:4500] * 14})


@pytest.mark.parametrize('window,limits', [(3300, [1000, 1200]), (3000, [1000]), (9000, [1000, 1500, 2000])])
def test_limit_stays_inside_the_model_window(ask, window, limits):
    assert ask(BROKEN, window=window) == limits


def test_refused_limit_returns_to_the_last_accepted_one(ask):
    no = ValueError('HTTP 400')
    assert ask(BROKEN, no) == [1000, 1500] and '1.000 token' in ask.why and 'kabul etmedi' in ask.why
    assert ask(BROKEN, BROKEN, no) == [1000, 1500, 2000] and '1.500 token' in ask.why
    with pytest.raises(ValueError):      # ilk sinir da reddediliyorsa sorun sinir degildir
        ask(no)


def test_raised_limit_refused_in_a_later_round_falls_back(ask):
    tool = {'message': {'content': '', 'tool_calls': [
        {'id': '1', 'function': {'name': 'yok', 'arguments': '{}'}}]}, 'finish_reason': 'tool_calls'}
    assert ask(BROKEN, tool, ValueError('HTTP 400'), GOOD) == [1000, 1500, 1500, 1000]
    assert json.loads(ask.out) == {'q1': 'x'}


def test_silent_model_is_retried_with_the_same_limit(monkeypatch):
    seen = []

    def post(*a, json=None, **k):
        seen.append(json['max_tokens'])
        raise agent_decide.requests.ReadTimeout('timed out')
    monkeypatch.setattr(agent_decide.requests, 'post', post)
    monkeypatch.setattr(agent_decide.time, 'sleep', lambda s: None)
    cfg = {'base_url': 'http://x', 'api_key': 'k', 'model': 'm', 'max_tokens': 1, 'max_retries': 2,
           'timeout': 9, 'timeout_growth': 2}
    with pytest.raises(agent_decide.ApiError):
        runner.run_tool_loop(cfg, 's', 'u', [], {}, max_tokens=1000)
    assert seen == [1000] * 3


@pytest.mark.parametrize('row,size', [({'max_model_len': 131072}, 131072), ({}, None)])
def test_window_is_read_from_the_server_once(monkeypatch, row, size):
    n = []

    class R:
        def json(self):
            return {'data': [dict(row, id='m')]}
    monkeypatch.setattr(agent_decide, '_WINDOWS', {})
    monkeypatch.setattr(agent_decide.requests, 'get', lambda *a, **k: n.append(1) or R())
    cfg = {'base_url': 'http://x', 'api_key': 'k', 'model': 'm'}
    assert [agent_decide.context_window(cfg) for _ in range(2)] == [size] * 2 and len(n) == 1


# ---- bes katman ----

def test_every_layer_raises_its_own_limit(ask, data):
    cc = agentic.evidence.condition_card(DEMO, '2003')
    k100, k64 = [100000, 150000, 200000], [64000, 96000, 128000]
    # analist, verifier ve on analiz sonra bir kez daha "yalniz JSON" diye sorar; sinir artik artmaz
    assert ask(BROKEN, call=lambda: agentic.analyst(DEMO, '2003', None, {})[0]) == k100 + k100[-1:]
    assert '200.000 token sınırında kesildi' in ask.out['error']
    assert ask(BROKEN, call=lambda: agentic.ai_verify(DEMO, '2003', cc, {}, {})) == k100 + k100[-1:]
    assert 'token sınırında' in ask.out['issues'][0]['message']
    assert ask(BROKEN, call=lambda: agentic.synthesize(DEMO, {}, force=True)) == k64 + k64[-1:]


def test_block_and_final_control_ask_again(ask, model):
    r = agentic.run_test(DEMO, '2003', '2003', {}, result_key='2003')
    assert ask(BROKEN, call=lambda: block_controller.audit_chunk(DEMO, 'x', ['2003'], {})) == [
        100000, 150000, 200000]
    assert '200.000 token sınırında kesildi' in ask.out['error']
    ok = dict(reply({'issues': [], 'edits': []})['choices'][0], finish_reason='stop')
    assert ask(BROKEN, ok, call=lambda: final_control.review(DEMO, [r], {})) == [100000, 150000]
    assert ask.out['errors'] == []
    ask(BROKEN, call=lambda: final_control.review(DEMO, [r], {}))
    assert '200.000 token sınırında kesildi' in ask.out['errors'][0]
