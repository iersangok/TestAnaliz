# -*- coding: utf-8 -*-
"""Altin/kor karsilastirma ve dogruluk skoru."""
import json
import math
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import evidence  # noqa: E402
import limits  # noqa: E402


def load_golden(card):
    p = os.path.join(ROOT, 'agent', 'golden', '%s.json' % card)
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def _norm(s):
    t = (s or '').lower().replace(',', '.')
    t = t.replace('–', '-').replace('—', '-').replace('≤', '<=').replace('≥', '>=')
    return re.sub(r'\s+', ' ', t).strip()


def _nums(s):
    return set(re.findall(r'-?\d+(?:\.\d+)?', _norm(s)))


def _refs(s):
    return set(re.findall(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])', s or ''))


# Projeye ozel terim esanlamlilari buraya eklenebilir: {'terim': ['esdeger', ...]}
_TERM_ALIASES = {}


def _term_hit(term, text):
    t = _norm(text)
    if _norm(term) in t:
        return True
    for alt in _TERM_ALIASES.get(str(term), []):
        if _norm(alt) in t:
            return True
    return False


def score(result, g):
    a = result.get('analysis') or {}
    cc = result.get('condition_card') or {}
    reasons = []
    if a.get('error'):
        return 0.0, ['analiz hatasi: %s' % a.get('error')]
    q5 = ' '.join(str(x) for x in (a.get('q5') or []))
    q5ctx = ' '.join([q5, str(a.get('q6_prev') or '')])
    facts = a.get('facts') or {}
    text = ' '.join([str(a.get(k) or '') for k in ('q1', 'q2', 'q3', 'q6', 'q4')] +
                    [q5, json.dumps(facts, ensure_ascii=False)])
    nt = _norm(text)
    checks = []

    if g.get('value'):
        exp = [float(str(x)) for x in g['value']]
        got = limits.numbers(nt)
        # beklenen A, analiz mA yazmis olabilir
        want, used = limits.unit_info(g.get('unit')), limits.unit_info(facts.get('unit'))
        if want and used and want['base'] == used['base'] and want['factor'] != used['factor']:
            got = got + [x * used['factor'] / want['factor'] for x in got]
        ok = all(any(limits.same_number(e, x) for x in got) for e in exp)
        checks.append(ok)
        if not ok:
            reasons.append('limit: beklenen %s, bulunan %s' % (exp, got))

    if g.get('unit'):
        u = _norm(g['unit'])
        ok = (u in _norm(facts.get('unit') or '')) or (u in nt)
        checks.append(ok)
        if not ok:
            reasons.append('birim: %s yok' % g['unit'])

    mode = g.get('mode')
    ok = (mode == facts.get('mode')) or (mode and mode in _norm(str(a.get('q2') or '') + ' ' + str(a.get('q3') or '')))
    checks.append(bool(ok))
    if not ok:
        reasons.append('mod: beklenen %s' % mode)

    src = g.get('source_must') or (g.get('source_refs') or [])[:1]
    src_ok = any(_norm(x) in nt for x in src) if src else True
    checks.append(src_ok)
    if not src_ok:
        reasons.append('kaynak: %s yok' % src)

    req = set(g.get('q4_refs') or [])
    got4 = set()
    for r in (a.get('q4') or []):
        if isinstance(r, dict) and r.get('ref'):
            got4.add(str(r['ref']))
        elif isinstance(r, str):
            got4 |= _refs(r)
    if req:
        need = int(math.ceil(0.6 * len(req)))
        ok = len(req & got4) >= need
        checks.append(ok)
        if not ok:
            reasons.append('Q4: beklenen %s, bulunan %s' % (sorted(req), sorted(got4)))

    terms = g.get('q5_terms') or []
    if terms:
        hit = sum(1 for t in terms if _term_hit(t, q5ctx))
        need = min(2, len(terms))
        ok = hit >= need
        checks.append(ok)
        if not ok:
            reasons.append('Q5 terim: %s/%s' % (hit, need))

    alien = set(g.get('yabanci') or [])
    if alien:
        ok = not alien & got4
        checks.append(ok)
        if not ok:
            reasons.append('komsu testin malzemesi: %s' % sorted(alien & got4))

    forb = evidence.forbidden_hits(q5, g.get('forbidden') or [])
    canned = ('oncelik: en ucuz' in _norm(q5)) or ('öncelik: en ucuz' in (q5 or '').lower())
    ok = (not forb) and (not canned)
    checks.append(ok)
    if forb:
        reasons.append('yasak: %s' % forb)
    if canned:
        reasons.append('ezber oncelik cumlesi')

    if g.get('prior'):
        cond = json.dumps(a.get('conditional') or [], ensure_ascii=False) + ' ' + str(a.get('q6') or '')
        ok = any(re.search(r'(?<!\d)%s(?!\d)' % re.escape(str(p)), cond) for p in g['prior'])
        checks.append(ok)
        if not ok:
            reasons.append('Q6 onceki: %s' % g['prior'])

    s = (sum(1 for c in checks if c) / float(len(checks))) if checks else 0.0
    return s, reasons


def state_missing(result, g):
    """Analizde gecmeyen test ani durum bilgileri (golden `durum`: satir basina secenekler)."""
    a = result.get('analysis') or {}
    text = _norm(json.dumps({k: a.get(k) for k in (
        'q1', 'q2', 'q3', 'q5', 'q6_prev', 'open_questions')}, ensure_ascii=False))
    text = re.sub(r'(?<=\d)(?=[vV]\b)', ' ', text)       # 24V = 24 V
    return [row for row in g.get('durum') or [] if not any(_norm(x) in text for x in row)]


def validate_card(card, results, golden=None):
    golden = golden or load_golden(card)
    details = []
    for r in results:
        t = str(r.get('test'))
        if t not in golden:
            continue
        if r.get('occurrence_key') and str(r.get('occurrence_key')) != t:
            continue  # ilave occurrence'lar ayni golden'in ilk-occurrence kaydina uygulanmaz
        s, reasons = score(r, golden[t])
        details.append({'test': t, 'score': s, 'reasons': reasons,
                        'state': (None if not golden[t].get('durum') else
                                  state_missing(r, golden[t])),
                        'verifier_pass': bool((r.get('verifier') or {}).get('pass')),
                        'det_issues': len(r.get('deterministic_issues') or [])})
    passed = [d for d in details if d['score'] >= 0.95]
    acc = (sum(d['score'] for d in details) / len(details)) if details else 0.0
    # global ezber tespiti
    seen = {}
    for r in results:
        for line in (r.get('analysis') or {}).get('q5') or []:
            key = _norm(line)[:120]
            if key:
                seen[key] = seen.get(key, 0) + 1
    canned = [k for k, v in seen.items() if v > 3 and ('oncelik' in k or 'en ucuz' in k or 'tek eleman' in k)]
    states = [d for d in details if d['state'] is not None]
    return {'card': str(card), 'count': len(details), 'accuracy': acc,
            'state_count': len(states), 'state_passed': sum(not d['state'] for d in states),
            'passed': len(passed), 'details': details,
            'canned_lines': canned[:10]}


def report_md(validations):
    lines = ['# Agentic Doğrulama Raporu', '']
    total = 0
    ok = 0
    for v in validations:
        total += v['count']
        ok += v['passed']
        lines.append('## %s — doğruluk %.1f%% (%d/%d test ≥95%%)' % (
            v['card'], v['accuracy'] * 100, v['passed'], v['count']))
        for d in v['details']:
            lines.append('- %s: %.0f%% %s%s' % (
                d['test'], d['score'] * 100, 'PASS' if d['score'] >= 0.95 else 'FAIL',
                (' | ' + '; '.join(d['reasons'])) if d['reasons'] else ''))
        if v.get('canned_lines'):
            lines.append('- ezber tekrar: %s' % ', '.join(v['canned_lines']))
        lines.append('')
    lines.append('**Genel: %d/%d test ≥%%95; ortalama doğruluk %.1f%%.**' % (
        ok, total, (sum(v['accuracy'] * v['count'] for v in validations) / total * 100) if total else 0))
    return '\n'.join(lines)
