# -*- coding: utf-8 -*-
"""Model girdisini bilgi kaybetmeden kucultme.

Tekrar eden bolumler ve bos alanlar atilir, ayni satirlar birlestirilir. Bilgi cikaran
kisaltma yalniz AGENT_INPUT_TOKENS verilirse yapilir ve `kisaltildi` alaninda bildirilir.
condition_card'in kendisi degismez.
"""
import copy
import json
import re

CHARS_PER_TOKEN = 3.0      # temkinli tahmin; gercek deger kosu sonunda usage'dan yazilir
TOOL_TOKENS, LEDGER_TOKENS = 8000, 10000   # yalniz girdi siniri acikken


def dumps(o):
    return json.dumps(o, ensure_ascii=False)


def tokens(o):
    return int(len(o if isinstance(o, str) else dumps(o)) / CHARS_PER_TOKEN)


def compress_refs(refs):
    """['C1','C2','C3','U1'] -> ['C1-C3','U1']"""
    parsed, other = [], []
    for r in refs or []:
        m = re.match(r'^([A-Za-z]+)([1-9]\d*)$', str(r))
        if m:
            parsed.append((m.group(1), int(m.group(2))))
        else:
            other.append(str(r))
    out, run = [], []
    for p, n in sorted(set(parsed)) + [(None, None)]:
        if run and p == run[0] and n == run[2] + 1:
            run[2] = n
            continue
        if run:
            a = '%s%d' % (run[0], run[1])
            out.append(a if run[1] == run[2] else '%s-%s%d' % (a, run[0], run[2]))
        run = [p, n, n]
    return out + sorted(other)


def _slim(o):
    """Bos alanlari atar; false ve 0 gibi degerler kalir."""
    if isinstance(o, dict):
        rows = {k: _slim(v) for k, v in o.items()}
        return {k: v for k, v in rows.items() if v not in (None, '', [], {})}
    return [_slim(x) for x in o] if isinstance(o, list) else o


def _group(rows):
    """Ref disinda her alani ayni olan malzeme satirlarini tek satirda toplar."""
    groups = {}
    for r in rows or []:
        key = dumps({k: v for k, v in r.items() if k != 'ref'}) if 'ref' in r else dumps(r)
        groups.setdefault(key, []).append(r)
    out = []
    for g in groups.values():
        if len(g) < 3 or 'ref' not in g[0]:
            out += g
        else:
            out.append(dict({'refs': compress_refs([r['ref'] for r in g])},
                            **{k: v for k, v in g[0].items() if k != 'ref'}))
    return out


def _net(ctx, members=None):
    rows = ctx.get('members') or []
    out = dict(ctx, members=_group(rows[:members]))
    if set(ctx.get('cap_refs') or []) <= {r.get('ref') for r in rows}:
        out.pop('cap_refs', None)      # uyeler icinde zaten var
    if len(rows) > len(rows[:members]):
        out['gosterilmeyen_uye'] = len(rows) - members
    return out


def _power(p, members=None):
    return dict(p, context=_net(p.get('context') or {}, members),
                related=_group((p.get('related') or [])[:members]))


def _pack(pack, top):
    """Ust duzeyde aynen bulunan bolumleri context_pack'ten cikarir."""
    flow, occ = top.get('flow') or {}, top.get('occurrence') or {}
    same = dict(top, preconditions=flow.get('preconditions'),
                sequence_preconditions=flow.get('sequence_preconditions'))
    out = {}
    for k, v in (pack or {}).items():
        if k == 'occurrence' and all(occ.get(a, dumps) == b for a, b in v.items()):
            continue
        if k in ('prior_tests', 'state_actions', 'setup_cleanup', 'preconditions',
                 'sequence_preconditions') and same.get(k) == v:
            continue
        out[k] = v
    out['note'] = ('prior_tests, state_actions, setup_cleanup, occurrence ust duzeyde; '
                   'onkosullar flow alaninda')
    return out


NOTATION = ('yazilmayan alan bostur; "C1-C3" araligi C1, C2, C3 demektir; '
            '"refs" satirindaki alanlar o malzemelerin her biri icin gecerlidir')


def prompt_card(cc, limit=None):
    """Modele verilecek condition_card. Limitsiz halde bilgi kaybi yoktur."""
    c = copy.deepcopy(cc)
    pack = c['context_pack'] = _pack(c.get('context_pack'), c)
    c['card_known_refs'] = compress_refs(c.get('card_known_refs'))
    c['power'] = [_power(p) for p in cc.get('power') or []]
    c = _slim(c)
    if not limit or tokens(c) <= limit:
        return c
    for members, prior in ((25, 40), (12, 25), (6, 12), (3, 6)):
        c['power'] = _slim([_power(p, members) for p in cc.get('power') or []])
        rows = c.get('prior_tests') or []
        # liste zaten once ayni ag, sonra yakinlik sirasindadir
        c['prior_tests'] = ([r for r in rows if r.get('precondition')] +
                            [r for r in rows if not r.get('precondition')][:prior])
        c['context_pack']['sequence_prior'] = _slim((pack.get('sequence_prior') or [])[-prior:])
        c['kisaltildi'] = ['power: ag basina en cok %d uye (get_net ile tamami)' % members,
                           'prior_tests: en ilgili %d onceki test (get_prior ile devami)' % prior,
                           'sequence_prior: en yakin %d adim' % prior]
        if tokens(c) <= limit:
            break
    return c


def tool_result(name, result, limit=None):
    """Arac sonucu. Limit verilirse JSON'u ortadan kesmek yerine alan alan kisaltir."""
    r = result
    if isinstance(result, dict) and name == 'get_net' and result.get('context'):
        r = dict(result, context=_net(result['context']), related=_group(result.get('related')))
    elif isinstance(result, dict) and name == 'get_prior' and result.get('context_pack'):
        r = dict(result, context_pack=_pack(result['context_pack'], result))
    elif isinstance(result, list) and name == 'get_power':
        r = [_power(p) for p in result]
    r = _slim(r)
    if '"refs": [' in dumps(r):
        r = dict(r, gosterim=NOTATION) if isinstance(r, dict) else r + [{'gosterim': NOTATION}]
    n = 40
    while limit and tokens(r) > limit and n >= 5:
        r, n = _shorten(r, n), n // 2
    text = dumps(r)
    if limit and tokens(text) > limit:
        text = dumps({'kisaltildi': 'sonuc cok buyuk; daha dar bir sorgu yap',
                      'bas': text[:int(limit * CHARS_PER_TOKEN * 0.8)]})
    return text


def _shorten(o, n):
    if isinstance(o, dict):
        out = {k: _shorten(v, n) for k, v in o.items()}
        long = {k: len(v) for k, v in o.items() if isinstance(v, list) and len(v) > n}
        if long:
            out['kisaltildi'] = {k: '%d kayittan ilk %d' % (v, n) for k, v in long.items()}
        return out
    return [_shorten(x, n) for x in o[:n]] if isinstance(o, list) else o


def ledger(rows, limit=None):
    """Verifier'a giden arac defteri: ayni cagri bir kez; limit varsa sigmayanlar yalniz adla."""
    last = {}
    for r in rows or []:
        last.pop(k := dumps([r.get('tool'), r.get('args')]), None)
        last[k] = r
    keep, names, used = [], [], 0
    for r in reversed(list(last.values())):
        used += tokens(r)
        if not limit or used <= limit:
            keep.append(r)
        else:
            names.append('%s(%s)' % (r.get('tool'), ', '.join(map(str, (r.get('args') or {}).values()))))
    keep.reverse()
    if names:
        keep.append({'note': 'su cagrilar da yapildi, sonuclari yer nedeniyle verilmedi; '
                             'gerekirse araci cagir', 'calls': names[:80]})
    return keep
