# -*- coding: utf-8 -*-
"""AI API worker runner: chat, tool-calling loop, JSON extraction, logging."""
import json
import os
import re
import sys
import threading
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import agent_decide as ad  # noqa: E402
import budget  # noqa: E402
import live  # noqa: E402

_USAGE, _USAGE_LOCK = {}, threading.Lock()


def _count(system, messages, data):
    """Ajan turune gore gercek (yoksa tahmini) token kullanimi."""
    m = re.match(r'#\s*(.+?)(?:\s+—|\n|$)', system or '')
    u = data.get('usage') or {}
    est = budget.tokens([x.get('content') for x in messages])
    with _USAGE_LOCK:
        r = _USAGE.setdefault(m.group(1) if m else 'diger', {
            'calls': 0, 'max_input': 0, 'input': 0, 'output': 0, 'estimated': False})
        n = u.get('prompt_tokens')
        r['estimated'] |= n is None
        r['calls'] += 1
        r['max_input'] = max(r['max_input'], n or est)
        r['input'] += n or est
        r['output'] += u.get('completion_tokens') or 0
    live.usage(n or est, u.get('completion_tokens'))


def usage_report(reset=False):
    with _USAGE_LOCK:
        out = {k: dict(v) for k, v in _USAGE.items()}
        if reset:
            _USAGE.clear()
    return out


def load_cfg():
    return ad.load_env()


def chat(cfg, messages, max_tokens=None, temperature=0.0, extra=None, timeout=None):
    return ad.chat(cfg, messages, max_tokens=max_tokens, temperature=temperature,
                   extra=extra, timeout=timeout)


class Room:
    """Bir isin cevap siniri (token). Cevap sinirda kesilirse ilk sinirin yarisi kadar, en cok iki kez
    artar ve isin sonraki cagrilarinda da oyle kalir. why: son cevap kesik kaldiysa nedeni."""

    def __init__(self, limit, grow=True):
        self.base = self.limit = limit
        self.why = ''
        self.closed = '' if grow and limit else 'bu istek için artırılmıyor'

    def larger(self, cfg, used):
        """(yeni sinir, ''), artirilamiyorsa (None, neden)"""
        if self.closed:
            return None, self.closed
        if self.limit >= 2 * self.base:
            return None, 'en yüksek sınıra ulaşıldı'
        new = min(self.limit + self.base // 2, 2 * self.base)
        window = ad.context_window(cfg)
        if window:
            new = min(new, window - used - WINDOW_SPARE)
        if new < self.limit + self.base // 10:
            return None, 'modelin penceresinde yer yok'
        return new, ''


WINDOW_SPARE = 2000


def _number(n):
    return format(n, ',').replace(',', '.')


def _complete(msg):
    """Sinirda bitmis olsa da cevap kullanilabilir mi?"""
    calls = msg.get('tool_calls') or []
    if not calls:
        return isinstance(extract_json(msg.get('content')), dict)
    try:
        return all(isinstance(json.loads(c['function']['arguments']), dict) for c in calls)
    except (KeyError, TypeError, ValueError):
        return False


def _repeats(msg):
    """Model ayni metni yazip durdu mu? Tekrar eden metin olaganustu iyi sikisir (normali 0,2-0,4)."""
    calls = msg.get('tool_calls') or []
    text = ((calls[-1].get('function') or {}).get('arguments') if calls else '') or \
        msg.get('content') or ad.reasoning_of(msg)
    raw = text[-20000:].encode('utf-8')
    return len(raw) > 2000 and len(zlib.compress(raw)) < 0.06 * len(raw)


def _ask(cfg, messages, room, log, rnd, **kw):
    """Model cagrisi; cevap token sinirinda kesildiyse daha yuksek sinirla yeniden sorar."""
    cut, room.why = None, ''
    while True:
        try:
            data = chat(cfg, messages, max_tokens=room.limit, **kw)
        except ValueError:      # istek reddedildi; neden artan sinir olabilir
            if room.limit == room.base:
                raise
            tried, room.limit = room.limit, cut[1] if cut else room.base
            room.closed = 'sunucu %s token sınırını kabul etmedi' % _number(tried)
            live.step('limit_refused', limit=tried, back=room.limit)
            if cut:
                room.why = 'cevap %s token sınırında kesildi, %s' % (_number(room.limit), room.closed)
                return cut[0]
            continue
        _count(messages[0]['content'], messages, data)
        ch = (data.get('choices') or [{}])[0]
        msg = ch.get('message') or {}
        if ch.get('finish_reason') != 'length' or not room.limit or _complete(msg):
            return data
        used = (data.get('usage') or {}).get('prompt_tokens') or budget.tokens(messages)
        new, why = (None, 'model aynı metni tekrarladı') if _repeats(msg) else room.larger(cfg, used)
        live.step('cut', limit=room.limit, next=new, why=why)
        if not new:
            room.why = 'cevap %s token sınırında kesildi, %s' % (_number(room.limit), why)
            return data
        log.append({'round': rnd, 'message': msg, 'usage': data.get('usage'), 'finish': 'length',
                    'max_tokens': room.limit})
        cut, room.limit = (data, room.limit), new


def extract_json(text):
    if not text:
        return None
    t = text.strip()
    t = re.sub(r'^```(?:json)?\s*', '', t, flags=re.I)
    t = re.sub(r'\s*```$', '', t)
    try:
        return json.loads(t)
    except Exception:
        pass
    i, j = t.find('{'), t.rfind('}')
    return _loads_lenient(t[i:j + 1]) if i >= 0 and j > i else None


def _loads_lenient(t):
    """Modelin fazladan yazdigi birkac kapatma parantezini atlayarak okur; baska duzeltme yapmaz."""
    for _ in range(4):
        try:
            return json.loads(t)
        except json.JSONDecodeError as e:
            # fazla parantez ya hatanin yerinde ya da bitmis nesnenin son karakterindedir
            k = e.pos if t[e.pos:e.pos + 1] in ('}', ']') else e.pos - 1
            if k < 1 or t[k:k + 1] not in ('}', ']') or not t[k + 1:].strip():
                return None
            t = t[:k] + t[k + 1:]
    return None


def list_problem(out, field):
    """Cevabin bulgu listesi okunamiyorsa nedeni, okunabiliyorsa ''. Eksik alan "bulgu yok" demek degildir."""
    rows = out.get(field) if isinstance(out, dict) else None
    if not isinstance(rows, list):
        return 'cevapta %s listesi yok' % field
    return '%s listesindeki kayitlar okunamadi' % field if rows and not any(isinstance(x, dict) for x in rows) else ''


def ask_again(why, field):
    return ('\nONCEKI CEVABIN KULLANILAMADI: %s. Istenen semadaki JSON\'u bastan yaz; %s alani mutlaka olsun, '
            'bulgu yoksa bos liste yaz.' % (why, field))


def json_error(text):
    """Okunamayan JSON'da hatanin yeri; model ayni hatayi tekrarlamasin."""
    t = (text or '').strip()
    try:
        json.loads(t)
    except json.JSONDecodeError as e:
        return '%s: ...%s...' % (e.msg, t[max(0, e.pos - 60):e.pos + 40])
    return ''


def _assistant_msg(msg):
    out = {'role': 'assistant', 'content': msg.get('content') or ''}
    if msg.get('tool_calls'):
        out['tool_calls'] = msg['tool_calls']
    # Dusunme modunda arac turlari arasinda muhakeme metni geri verilmelidir.
    for k in ('reasoning', 'reasoning_content'):
        if msg.get(k):
            out[k] = msg[k]
    return out


def _digest(results, limit=14000):
    """Tool sonuclarinin k final icin kompakt ozeti (context sismesini onler)."""
    rows = []
    used = 0
    for name, args, result in reversed(results):
        row = '%s(%s) -> %s' % (name, json.dumps(args, ensure_ascii=False),
                                json.dumps(result, ensure_ascii=False))
        row = row[:2000]
        if used + len(row) > limit:
            break
        rows.append(row)
        used += len(row) + 1
    return '\n'.join(reversed(rows))


def run_tool_loop(cfg, system, user, tools, impls, max_rounds=6, log_path=None,
                  max_tokens=None, thinking=False):
    """max_tokens: sayi veya Room. Room verilirse cagiran, artan siniri sonraki cagriya tasir ve
    cevabin neden kesik kaldigini (room.why) okur."""
    room = max_tokens if isinstance(max_tokens, Room) else Room(max_tokens)
    temperature = ad.temperature(cfg, thinking, live.current_round(), live.is_restarted())
    cap = int((cfg or {}).get('input_tokens') or 0)
    messages = [{'role': 'system', 'content': system},
                {'role': 'user', 'content': user}]
    log = []
    last_content = ''
    submitted = None
    results = []
    pending = False
    for rnd in range(max_rounds):
        extra = ad.thinking_params(cfg, thinking)
        if tools:
            extra['tools'] = tools
            extra['tool_choice'] = 'auto'
        live.step('call', n=rnd + 1, max=max_rounds, thinking=bool(thinking))
        data = _ask(cfg, messages, room, log, rnd, extra=(extra or None), temperature=temperature)
        ch = (data.get('choices') or [{}])[0]
        msg = ch.get('message') or {}
        last_content = msg.get('content') or last_content
        log.append({'round': rnd, 'message': msg,
                    'usage': data.get('usage'), 'finish': ch.get('finish_reason')})
        calls = msg.get('tool_calls') or []
        if not calls or room.why:       # yarim arac cagrisi calistirilmaz
            pending = False
            break
        pending = True
        messages.append(_assistant_msg(msg))
        for call in calls:
            fn = (call.get('function') or {})
            name = fn.get('name')
            bad_args = False
            try:
                args = json.loads(fn.get('arguments') or '{}')
            except Exception:
                args = {}
            if not isinstance(args, dict) or (not args and (fn.get('arguments') or '{}').strip()
                                              not in ('{}', '')):
                args, bad_args = {}, True
            if name == 'submit_analysis':
                submitted = args.get('analysis') or args
                if isinstance(submitted, str):
                    parsed = extract_json(submitted)
                    submitted = parsed
                if not isinstance(submitted, dict) or not submitted:
                    submitted, bad_args = None, True
            impl = impls.get(name)
            live.step('tool', name=name, args='' if name == 'submit_analysis' else ', '.join(
                map(str, args.values()))[:80])
            if bad_args:
                result = {'error': 'arguman gecerli JSON degil; cagriyi duzeltip tekrarla'}
            elif impl is None:
                result = {'error': 'bilinmeyen arac: %s' % name}
            else:
                try:
                    result = impl(**args)
                except Exception as e:
                    result = {'error': str(e)[:300]}
            messages.append({'role': 'tool', 'tool_call_id': call.get('id'),
                             'name': name,
                             'content': budget.tool_result(
                                 name, result, budget.TOOL_TOKENS if cap else None)})
            results.append((name, args, result))
        if submitted is not None:   # teslim edildi; fazladan model cagrisi yapma
            break
        # Girdi siniri acik ve dolmak uzereyse arac turlarini bitir.
        if cap and budget.tokens(messages) > 0.9 * cap:
            break
    # tur butcesi dolduysa: toolsuz son tur ile toplanan kaniti JSON'a cevir.
    if pending and submitted is None and results:
        digest = _digest(results)
        fin_user = (user + '\n\nTOPLANAN ARAC KANITI (ozet):\n' + digest +
                    '\n\nArac kullanma. Yukaridaki kanita dayanarak YALNIZ istenen '
                    'JSON semasini dondur; aciklama veya giris cumlesi yazma.')
        extra = ad.thinking_params(cfg, thinking)
        live.step('call', n=max_rounds + 1, max=max_rounds + 1, thinking=bool(thinking))
        try:
            data = _ask(cfg, [{'role': 'system', 'content': system},
                              {'role': 'user', 'content': fin_user}],
                        room, log, max_rounds, extra=(extra or None), temperature=temperature)
            fin = (((data.get('choices') or [{}])[0].get('message') or {}).get('content')
                   or '')
        except live.Aborted:
            raise
        except Exception as e:
            fin = ''
            log.append({'round': max_rounds, 'finalize': True,
                        'error': str(e)[:300]})
        if fin.strip():
            last_content = fin
            log.append({'round': max_rounds, 'finalize': True,
                        'message': {'role': 'assistant', 'content': fin},
                        'usage': data.get('usage'),
                        'finish': (((data.get('choices') or [{}])[0]).get('finish_reason'))})
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, 'a', encoding='utf-8') as f:
            for row in log:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
    if submitted is not None:
        return json.dumps(submitted, ensure_ascii=False)
    return last_content


def tool(name, desc, props, required):
    return {'type': 'function', 'function': {
        'name': name, 'description': desc,
        'parameters': {'type': 'object', 'properties': props, 'required': required}}}


def log_event(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
