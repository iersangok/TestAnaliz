# -*- coding: utf-8 -*-
"""Bağlam / occurrence kontrol kapıları (KOŞUM-24 / 24D).

Kapılar:
- occurrence_collision: aynı step_id farklı açıklama/sekans ile geçiyorsa sessiz
  tek occurrence seçimi yok; her occurrence ayrı sonuç anahtarına sahip olmalı.
- context_completeness: aynı sekansın tüm önceki adımları, setup/cleanup ve
  durum değiştiren adımlar context_pack'te mi?
- prior_tests doğrulama: same_net satırları kesilmemiş, farklı occurrence'lar
  ayrı satır olarak korunmuş mu?
- state_sensitive: LED/yazılım/configure bağlam-duyarlı testte durum adımı
  context'te yoksa analiz open_questions alanında zorunlu not var mı?
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import evidence  # noqa: E402


def _load_result(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def occurrence_collision(card, results_dir=None):
    """Ayni step_id farkli aciklama/sekans -> ayri occurrence; eksik sonuc FAIL."""
    specs = evidence.occurrence_specs(card, include_headers=True, include_info=True)
    keys = [sp['key'] for sp in specs]
    dup_keys = sorted({k for k in keys if keys.count(k) > 1})
    by_sid = {}
    for sp in specs:
        by_sid.setdefault(sp['test'], []).append(sp)
    collisions = []
    for sid in sorted(by_sid):
        vs = by_sid[sid]
        if len({str(v.get('description') or '') for v in vs}) > 1:
            collisions.append({
                'step_id': sid,
                'occurrences': [{
                    'key': v['key'], 'sequence': v['sequence'],
                    'order': v['order'], 'description': v['description'],
                } for v in vs],
            })
    missing = []
    rdir = results_dir or os.path.join(ROOT, 'output', 'agent', 'results', str(card))
    if os.path.isdir(rdir):
        have = {os.path.splitext(os.path.basename(p))[0]
                for p in glob.glob(os.path.join(rdir, '*.json'))}
        missing = [sp['key'] for sp in specs if sp['key'] not in have]
    ok = (not dup_keys) and (not missing)
    return {
        'card': str(card), 'ok': bool(ok), 'specs': len(specs),
        'collisions': collisions, 'duplicate_keys': dup_keys,
        'missing_results': missing,
        'issues': ([] if not dup_keys else ['cakisan occurrence anahtari: %s' % dup_keys]) +
                  ([] if not missing else ['sonucu olmayan occurrence: %d adet' % len(missing)]),
    }


def _key_of_result(res):
    return str(res.get('occurrence_key') or res.get('test') or '')


def _ctx(res):
    cc = res.get('condition_card') or {}
    return cc, (cc.get('context_pack') or {})


def context_completeness(card, res):
    cc, cp = _ctx(res)
    key = _key_of_result(res)
    issues = []
    step = evidence.find_occurrence(card, key)
    if step is None:
        test_id = str(res.get('test') or '')
        step, _occ = evidence.pick_occurrence(card, test_id, key if key != test_id else None)
    if step is None:
        return {'ok': False, 'key': key, 'issues': ['adim bulunamadi: %s' % key]}
    if not cp:
        issues.append('context_pack yok')
    # ayni sekansin onceki adimlari (step_id tekillestirilmeden)
    exp_prior = evidence.sequence_prior(card, step)
    act_prior = cp.get('sequence_prior') or []
    act_pkeys = {(x.get('order'), str(x.get('test')), x.get('description'))
                 for x in act_prior if isinstance(x, dict)}
    miss_prior = [x for x in exp_prior
                  if (x.get('order'), str(x.get('test')), x.get('description'))
                  not in act_pkeys]
    if miss_prior:
        issues.append('sequence_prior eksik %d kayit (ornek: %s)' % (
            len(miss_prior), miss_prior[0].get('test')))
    # setup/cleanup
    exp_setup = evidence.setup_cleanup(card, step)
    act_setup = cp.get('setup_cleanup') or []
    act_skeys = {(x.get('order'), x.get('group'), x.get('description'))
                 for x in act_setup if isinstance(x, dict)}
    miss_setup = [x for x in exp_setup
                  if (x.get('order'), x.get('group'), x.get('description')) not in act_skeys]
    if miss_setup:
        issues.append('setup_cleanup eksik %d kayit' % len(miss_setup))
    # durum degistiren adimlar
    exp_state = evidence.state_actions(card, step)
    act_state = cp.get('state_actions')
    if act_state is None:
        act_state = cc.get('state_actions') or []
    act_tkeys = {(x.get('relation'), x.get('kind'), x.get('order'),
                  x.get('description'), x.get('step_id'))
                 for x in act_state if isinstance(x, dict)}
    miss_state = [x for x in exp_state
                  if (x.get('relation'), x.get('kind'), x.get('order'),
                      x.get('description'), x.get('step_id')) not in act_tkeys]
    if miss_state:
        issues.append('state_actions eksik %d kayit (ornek: %s %s)' % (
            len(miss_state), miss_state[0].get('kind'), miss_state[0].get('description')))
    # prior_tests: same_net asla kesilmez + farkli occurrence ayri satir
    exp_pt = evidence.prior_tests(card, str(step.get('step_id') or res.get('test')),
                                  step, cc.get('nets') or [], cc.get('mode'))
    act_pt = cp.get('prior_tests')
    if act_pt is None:
        act_pt = cc.get('prior_tests') or []
    act_pkeys = {(str(x.get('test')), x.get('description'), x.get('order'))
                 for x in act_pt if isinstance(x, dict)}
    miss_same_net = [x for x in exp_pt
                     if x.get('same_net') and
                     (str(x.get('test')), x.get('description'), x.get('order'))
                     not in act_pkeys]
    if miss_same_net:
        issues.append('prior_tests same_net kesilmis: %d kayit (ornek: %s)' % (
            len(miss_same_net), miss_same_net[0].get('test')))
    # ayni step_id farkli description prior_tests'te ayri satir olmali
    dup_expected = {}
    for x in exp_pt:
        if x.get('same_net'):
            dup_expected.setdefault(str(x.get('test')), set()).add(x.get('description'))
    for sid, descs in dup_expected.items():
        if len(descs) > 1:
            got = {x.get('description') for x in act_pt
                   if isinstance(x, dict) and str(x.get('test')) == sid}
            for d in descs - got:
                issues.append('prior_tests occurrence satiri eksik: %s %s' % (sid, (d or '')[:30]))
    return {'ok': not issues, 'key': key, 'issues': issues}


def state_sensitive_check(card, res):
    cc, cp = _ctx(res)
    key = _key_of_result(res)
    step = evidence.find_occurrence(card, key)
    if step is None:
        step, _occ = evidence.pick_occurrence(card, str(res.get('test') or ''),
                                              key if key != str(res.get('test')) else None)
    issues = []
    if step is None:
        return {'ok': False, 'key': key, 'issues': ['adim bulunamadi']}
    sens = cc.get('state_sensitive')
    if sens is None:
        sens = evidence.is_state_sensitive(step, cc.get('mode'))
    if not sens:
        return {'ok': True, 'key': key, 'issues': []}
    act_state = cp.get('state_actions')
    if act_state is None:
        act_state = cc.get('state_actions') or []
    relevant = [x for x in act_state if isinstance(x, dict) and
                x.get('kind') in ('firmware_load_delete', 'configure', 'led_control')]
    if not relevant:
        # durum adimi context'te hic yok -> analiz open_questions zorunlu not
        a = res.get('analysis') or {}
        blob = ' '.join(str(x) for x in (a.get('open_questions') or [])).lower()
        if not any(k in blob for k in ('yazılım', 'yazilim', 'durum', 'kod', 'fpga',
                                       'led', 'configure', 'konfig')):
            issues.append('durum adimi contextte yok ve open_questions notu yok')
    return {'ok': not issues, 'key': key, 'issues': issues}


def prior_tests_check(card, res):
    """context_completeness icindeki prior_tests kolunun ayri raporu."""
    r = context_completeness(card, res)
    return {'ok': r['ok'], 'key': r['key'],
            'issues': [x for x in r['issues'] if 'prior_tests' in x],
            'all_issues': r['issues']}


def check_card(card, results_dir=None):
    col = occurrence_collision(card, results_dir=results_dir)
    rdir = results_dir or os.path.join(ROOT, 'output', 'agent', 'results', str(card))
    ctx_issues = []
    state_issues = []
    checked = 0
    for p in sorted(glob.glob(os.path.join(rdir, '*.json'))):
        res = _load_result(p)
        if not isinstance(res, dict):
            continue
        checked += 1
        cc = context_completeness(card, res)
        if not cc['ok']:
            ctx_issues.append({'file': os.path.basename(p), 'key': cc['key'],
                               'issues': cc['issues']})
        ss = state_sensitive_check(card, res)
        if not ss['ok']:
            state_issues.append({'file': os.path.basename(p), 'key': ss['key'],
                                 'issues': ss['issues']})
    ok = col['ok'] and not ctx_issues and not state_issues
    return {
        'card': str(card), 'ok': bool(ok), 'checked_results': checked,
        'occurrence_collision': col,
        'context_completeness_fail': len(ctx_issues),
        'context_completeness_sample': ctx_issues[:10],
        'state_sensitive_fail': len(state_issues),
        'state_sensitive_sample': state_issues[:10],
    }


def _default_cards():
    d = os.path.join(ROOT, 'output', 'agent', 'results')
    if not os.path.isdir(d):
        return []
    return sorted(x for x in os.listdir(d) if os.path.isdir(os.path.join(d, x)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cards', default=None,
                    help='virgulle kart listesi (varsayilan: sonucu olan kartlar)')
    ap.add_argument('--results-dir', default=None,
                    help='sonuc dizini override (tek kart icin test)')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    cards = ([c.strip() for c in args.cards.split(',') if c.strip()]
             if args.cards else _default_cards())
    out = []
    bad = 0
    for card in cards:
        rd = args.results_dir if (args.results_dir and len(cards) == 1) else None
        try:
            r = check_card(card, results_dir=rd)
        except Exception as e:
            r = {'card': card, 'ok': False, 'error': str(e)[:200]}
        out.append(r)
        if not r.get('ok'):
            bad += 1
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        else:
            col = r.get('occurrence_collision') or {}
            print('%s %s: occurrence_collision=%s (collisions=%d missing=%d) '
                  'context_fail=%d state_fail=%d' % (
                      'PASS' if r.get('ok') else 'FAIL', card,
                      'PASS' if col.get('ok') else 'FAIL',
                      len(col.get('collisions') or []),
                      len(col.get('missing_results') or []),
                      r.get('context_completeness_fail', 0),
                      r.get('state_sensitive_fail', 0)))
            for it in (r.get('context_completeness_sample') or [])[:3]:
                print('   ctx:', it.get('file'), '; '.join(it.get('issues') or [])[:220])
            for it in (r.get('state_sensitive_sample') or [])[:3]:
                print('   state:', it.get('file'), '; '.join(it.get('issues') or [])[:220])
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
