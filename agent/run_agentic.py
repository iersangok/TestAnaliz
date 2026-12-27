# -*- coding: utf-8 -*-
"""Agentic CLI.

Kullanim:
  python -X utf8 agent/run_agentic.py --cards 90000001 --all-numbered
  python -X utf8 agent/run_agentic.py --cards 90000001 --tests 2001,2004,3001
  python -X utf8 agent/run_agentic.py --cards 90000001 --all-numbered --max-tests 25
  python -X utf8 agent/run_agentic.py --cards 90000001 --render-only
"""
import argparse
import glob
import io
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import agentic  # noqa: E402
import evidence  # noqa: E402
import runner  # noqa: E402
import validate  # noqa: E402

# Istege bagli kart basina secili test listesi. Bos ise tum numarali testler kullanilir.
SELECTED = {}


def numbered_tests(card, include_headers=True, include_info=True):
    """full.json'dan benzersiz occurrence anahtarlarini akis sirasinda dondurur.

    Ayni step_id + ayni ad tek occurrence; farkli ad/step_id ayri occurrence.
    """
    specs = evidence.occurrence_specs(card, include_headers=include_headers,
                                      include_info=include_info)
    by_key = {sp['key']: sp for sp in specs}
    order = _nested_order_keys(card)
    out = [k for k in order if k in by_key]
    for sp in specs:
        if sp['key'] not in out:
            out.append(sp['key'])
    return out


def _order_of(res):
    cc = res.get('condition_card') or {}
    step = cc.get('execution_step') or {}
    o = step.get('order')
    return o if isinstance(o, int) else 0


def _call_target(step):
    """Bir adim alt-sekans cagiriyorsa hedef seq adi; yoksa None."""
    m = step.get('module') or {}
    if m.get('sekans'):
        return m['sekans']
    a = step.get('aciklama_metni') or ''
    mm = re.search(r'\bCall\s+(.+?)\s+in\b', a)
    return mm.group(1).strip() if mm else None


def _nested_order_keys(card):
    """Teststand ic-ice sekans yapisini DFS ile gezip occurrence anahtarlarini dondurur."""
    steps = evidence.full_steps(card)
    by_seq = {}
    seqset = set()
    for s in steps:
        sq = s.get('sekans_adi')
        if not sq:
            continue
        seqset.add(sq)
        by_seq.setdefault(sq, []).append(s)
    edges = {}
    called = set()
    for s in steps:
        ch = _call_target(s)
        if ch and ch in seqset:
            edges.setdefault(s.get('sekans_adi'), []).append((s.get('order') or 0, ch))
            called.add(ch)
    roots = [q for q in seqset if q not in called]
    out = []
    seen_seq = set()
    seen_key = set()

    def dfs(q):
        if q in seen_seq:
            return
        seen_seq.add(q)
        items = [('step', s.get('order') or 0, s) for s in by_seq.get(q, [])]
        # Ayni hedef sekans birden fazla cagrilmissa her cagri noktasini koru.
        items += [('call', o, ch) for (o, ch) in edges.get(q, [])]
        items.sort(key=lambda x: x[1])
        for kind, _o, val in items:
            if kind == 'call':
                dfs(val)
            else:
                s = val
                if s.get('is_numbered') and s.get('step_id'):
                    key = evidence.occurrence_key(card, s)
                    if key and key not in seen_key:
                        seen_key.add(key)
                        out.append(key)

    def _minorder(q):
        return min([(x.get('order') or 0) for x in by_seq.get(q, [])] or [0])

    for r in sorted(roots, key=_minorder):
        dfs(r)
    for q in seqset:
        if q not in seen_seq:
            dfs(q)
    return out


def _canonical_order(card):
    """Defter sirasi = ic-ice sekans yapisi (DFS, occurrence-aware)."""
    keys = numbered_tests(card, include_headers=True)
    return {k: i for i, k in enumerate(keys)}


def _expand_tests(card, raw_tests):
    """--tests girdisi: occurrence anahtari aynen; bare step_id ise TUM occurrence'lari."""
    specs = evidence.occurrence_specs(card, include_headers=True, include_info=True)
    keys = [sp['key'] for sp in specs]
    by_sid = {}
    for sp in specs:
        by_sid.setdefault(sp['test'], []).append(sp['key'])
    out = []
    for t in raw_tests:
        t = str(t).strip()
        if not t:
            continue
        if t in by_sid:
            # bare step_id: ayni id'nin TUM occurrence'lari (ayni ad tekildir)
            cand = by_sid[t]
        elif t in keys:
            cand = [t]
        else:
            cand = [t]
        for k in cand:
            if k not in out:
                out.append(k)
    return out


def load_results(card, order_index=None):
    d = os.path.join(agentic.RESULTS, str(card))
    files = glob.glob(os.path.join(d, '*.json'))
    res = []
    for p in files:
        try:
            res.append(json.load(open(p, encoding='utf-8')))
        except Exception:
            pass
    canon = _canonical_order(card)
    # Kanonik (full.json) siraya gore; kanonda olmayan sona, execution order ile.
    res.sort(key=lambda r: (
        canon.get(str(r.get('occurrence_key') or r.get('test')), 10 ** 9),
        _order_of(r)))
    return res


def integrity_report(card, results):
    """Q5/Q6'da gecen test id'leri defterde var mi? (yalniz kartin gercek id sozlugu)."""
    import re
    all_ids = set(sp['test'] for sp in evidence.occurrence_specs(
        card, include_headers=True, include_info=True))
    have = set(str(r.get('test')) for r in results)
    dangling = {}
    pat = re.compile(r'(?<!\d)(\d{3,6})(?!\d)')
    for r in results:
        a = r.get('analysis') or {}
        blob = ' '.join([str(a.get('q5') or []), str(a.get('q6') or ''),
                         str(a.get('q6_prev') or ''), str(a.get('q6_next') or '')])
        toks = set(pat.findall(blob))
        miss = (toks & all_ids) - have
        if miss:
            dangling.setdefault(str(r.get('test')), set()).update(miss)
    return dangling


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cards', default='90000001')
    ap.add_argument('--tests', default=None, help='virgulle test listesi')
    ap.add_argument('--exact-keys', action='store_true',
                    help='--tests icindeki occurrence anahtarlarini genisletme yapmadan aynen kullan')
    ap.add_argument('--all', action='store_true', help='kartin secili (SELECTED) test seti')
    ap.add_argument('--all-numbered', action='store_true', help='full.json tum numarali testler')
    ap.add_argument('--no-headers', action='store_true', help='grup basliklarini atla')
    ap.add_argument('--no-info', action='store_true', help='MessagePopup/CallExecutable atla')
    ap.add_argument('--max-tests', type=int, default=0, help='bu calismada kosulacak yeni test ust siniri')
    ap.add_argument('--render-only', action='store_true', help='cache/resultstan yeniden render et')
    ap.add_argument('--no-render', action='store_true', help='kosum sonunda md render etme (paralel kosum)')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--no-synth', action='store_true')
    ap.add_argument('--no-validate', action='store_true')
    ap.add_argument('--block-controller', '--layer-e', dest='block_controller',
                    action='store_true',
                    help='testler bitince Blok Denetleyici (eski ad: Katman E) denetimini calistir')
    args = ap.parse_args()

    cards = [c.strip() for c in args.cards.split(',') if c.strip()]
    cfg = runner.load_cfg()
    all_val = []
    failures = 0
    for card in cards:
        print('== CARD %s ==' % card)
        if args.tests:
            raw_tests = [t.strip() for t in args.tests.split(',') if t.strip()]
            tests = (raw_tests if args.exact_keys else _expand_tests(card, raw_tests))
        elif args.all:
            tests = _expand_tests(card, SELECTED.get(card, numbered_tests(card)))
        elif args.all_numbered or card not in SELECTED:
            tests = numbered_tests(card, include_headers=not args.no_headers,
                                   include_info=not args.no_info)
        else:
            tests = _expand_tests(card, SELECTED.get(card, numbered_tests(card)))
        idx = {t: i for i, t in enumerate(tests)}

        if not args.render_only:
            syn_force = args.force
            if not args.no_synth:
                agentic.synthesize(card, cfg, force=syn_force)
            ran = 0
            for t in tests:
                cachep = os.path.join(agentic.CACHE, str(card), '%s.json' % t)
                cached = False
                if os.path.exists(cachep) and not args.force:
                    try:
                        with open(cachep, encoding='utf-8') as f:
                            cached = not json.load(f).get('incomplete')
                    except Exception:
                        cached = False
                t0 = time.time()
                try:
                    step_id = t.split('__')[0]
                    res = agentic.run_test(card, step_id, t, cfg, force=args.force,
                                           result_key=t)
                except Exception as e:
                    failures += 1
                    print('  %-7s HATA %s' % (t, str(e)[:180]))
                    continue
                if not cached:
                    ran += 1
                    a = res.get('analysis') or {}
                    print('  %-7s %5.1fs det=%d ver=%s %s' % (
                        t, time.time() - t0, len(res.get('deterministic_issues') or []),
                        'PASS' if (res.get('verifier') or {}).get('pass') else 'FAIL',
                        (a.get('facts') or {}).get('value_text') or ''))
                if args.max_tests and ran >= args.max_tests:
                    print('  (max-tests %d ulasildi; durduruldu)' % args.max_tests)
                    break
            # eksik kalan
            done = set(os.path.splitext(os.path.basename(p))[0]
                       for p in glob.glob(os.path.join(agentic.RESULTS, str(card), '*.json')))
            missing = [t for t in tests if t not in done]
            print('  ilerleme: %d/%d tamam' % (len(tests) - len(missing), len(tests)))
            if args.block_controller:
                try:
                    import block_controller as _bc
                    _bc.audit_card(card, cfg)
                except Exception as e:
                    print('  BLOK-DENETLEYICI HATA %s' % str(e)[:200])

        results = load_results(card, order_index=idx)
        val = None
        golden_p = os.path.join(ROOT, 'agent', 'golden', '%s.json' % card)
        if not args.no_validate and os.path.exists(golden_p):
            try:
                val = validate.validate_card(card, results)
                all_val.append(val)
                print('  DOGRULUK %.1f%% (%d/%d golden test >=95%%)' % (
                    val['accuracy'] * 100, val['passed'], val['count']))
                for d in val['details']:
                    if d['score'] < 0.95:
                        print('    FAIL %s %.0f%% %s' % (d['test'], d['score'] * 100,
                                                         '; '.join(d['reasons'])))
            except Exception as e:
                print('  VALIDATE HATA %s' % str(e)[:200])
        elif not args.no_validate:
            print('  (golden yok; dogruluk skoru atlandi)')
        dang = integrity_report(card, results)
        if dang:
            n = sum(len(v) for v in dang.values())
            print('  BUTUNLUK: %d sarkan test-id (%d kayit). ornek: %s' % (
                n, len(dang), list(dang.items())[:3]))
        else:
            print('  BUTUNLUK: Q5/Q6 sarkan test-id yok')
        if not args.no_render:
            syn = agentic.synthesize(card, cfg, force=False) if not args.no_synth else {}
            path = agentic.render(card, syn, results, val)
            print('  yazildi:', path)
    if all_val:
        os.makedirs(os.path.join(ROOT, 'docs', 'reviews'), exist_ok=True)
        rp = os.path.join(ROOT, 'docs', 'reviews',
                          'agentic_validation_%s.md' % time.strftime('%Y-%m-%d'))
        with open(rp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(validate.report_md(all_val))
        print('rapor:', rp)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
