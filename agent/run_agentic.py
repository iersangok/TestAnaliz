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
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import agent_decide  # noqa: E402
import agentic  # noqa: E402
import card_info  # noqa: E402
import evidence  # noqa: E402
import live  # noqa: E402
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
    order = evidence.execution_order_keys(card)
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


def _announce(card, tests, cfg, workers):
    """Arayuzun kosuyu cizebilmesi icin kart, test ve model bilgisi. Adres ve anahtar yazilmaz."""
    specs = {sp['key']: sp for sp in evidence.occurrence_specs(card, include_headers=True)}
    rows = []
    for t in tests:
        sp = specs.get(t) or {}
        cc = evidence.condition_card(card, t.split('__')[0], t)
        rows.append({'key': t, 'test': sp.get('test') or t, 'sequence': sp.get('sequence') or '',
                     'desc': sp.get('description') or '', 'group': bool(sp.get('is_container')),
                     'limit': (cc.get('facts') or {}).get('limit_text') or '',
                     'mode': cc.get('mode') or '', 'info': bool(card_info.text(card, t))})
    roles = {r: agent_decide.role_cfg(cfg, r) for r in ('main', 'block', 'final')}
    live.emit('run', card=str(card), tests=rows, workers=workers,
              block_workers=cfg.get('block_workers'),
              card_info=bool(card_info.text(card)),
              models={r: c.get('model') for r, c in roles.items()},
              timeouts={r: c.get('timeout') for r, c in roles.items()})


def main():
    live.start()
    try:
        code = _main()
        live.emit('run_end', code=code)
        return code
    except BaseException as e:
        live.emit('run_end', code=1, error=str(e)[:500] or type(e).__name__)
        raise
    finally:
        live.stop()


def _main():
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
    ap.add_argument('--workers', type=int, default=0,
                    help='ayni anda islenen test sayisi (varsayilan: TEST_WORKERS veya 6)')
    ap.add_argument('--no-card-context', action='store_true',
                    help='kart ozetini analiste verme (karsilastirma icin)')
    ap.add_argument('--no-device-state', action='store_true',
                    help='olcum anindaki cihaz durumunu ajanlara verme (karsilastirma icin)')
    ap.add_argument('--no-neighbors', action='store_true',
                    help='komsu testlerin adini ajanlara verme (karsilastirma icin)')
    ap.add_argument('--no-block-controller', action='store_true',
                    help='Blok Denetleyici denetimini atla')
    ap.add_argument('--no-final-control', action='store_true',
                    help='son genel kontrolun AI adimini atla')
    ap.add_argument('--no-synth', action='store_true')
    ap.add_argument('--no-validate', action='store_true')
    ap.add_argument('--block-controller', '--layer-e', dest='block_controller',
                    action='store_true',
                    help='geriye uyumluluk; Blok Denetleyici artik varsayilan aciktir')
    args = ap.parse_args()

    cards = [c.strip() for c in args.cards.split(',') if c.strip()]
    cfg = {} if args.render_only else runner.load_cfg()   # rapor yenilemek API istemez
    workers = max(1, args.workers or int(cfg.get('test_workers', 6)))
    if args.no_device_state:
        cfg['device_state'] = False
    if args.no_neighbors:
        cfg['neighbors'] = False
    evidence.set_options(cfg)
    if args.no_card_context:
        cfg['card_context'] = 0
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
            live.emit('stage', name='hazirlik')
            _announce(card, tests, cfg, workers)
            live.emit('stage', name='on_analiz')
            syn_force = args.force
            if not args.no_synth:
                # testler baslamadan ikisi de hazir olur; birbirini beklemesinler
                with ThreadPoolExecutor(max_workers=2) as ex:
                    jobs = [ex.submit(agentic.synthesize, card, cfg, force=syn_force),
                            ex.submit(agentic.interpret_states, card, cfg, force=syn_force)]
                    for job in jobs:
                        job.result()
            live.emit('stage', name='test')
            todo = []
            for t in tests:
                cc = evidence.condition_card(card, t.split('__')[0], t)
                if cc.get('error'):
                    failures += 1
                    live.emit('test_error', key=t, error=cc['error'])
                    print('  %-7s HATA %s' % (t, cc['error']))
                    continue
                old = None if args.force else agentic.load_cached(card, t, cc)
                if old is None or old.get('incomplete'):
                    todo.append(t)
                else:
                    live.emit('test', key=t, rounds=old.get('repair_rounds') or 0, cached=True,
                              ok=not agentic.needs_repair(old.get('deterministic_issues'),
                                                          old.get('verifier')))
            print('  %d test kayitli, %d test islenecek (paralel %d)' % (
                len(tests) - len(todo), len(todo), workers))
            if args.max_tests and len(todo) > args.max_tests:
                print('  (max-tests: ilk %d test islenecek)' % args.max_tests)
                todo = todo[:args.max_tests]

            def _one(t):
                t0 = time.time()
                res = agentic.run_test(card, t.split('__')[0], t, cfg, force=args.force,
                                       result_key=t)
                return res, time.time() - t0

            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(_one, t): t for t in todo}
                for fut in as_completed(futs):
                    t = futs[fut]
                    try:
                        res, sec = fut.result()
                    except Exception as e:
                        failures += 1
                        live.emit('test_error', key=t, error=str(e)[:300])
                        print('  %-7s HATA %s' % (t, str(e)[:180]), flush=True)
                        continue
                    a = res.get('analysis') or {}
                    print('  %-7s %5.1fs det=%d ver=%s %s' % (
                        t, sec, len(res.get('deterministic_issues') or []),
                        'PASS' if (res.get('verifier') or {}).get('pass') else 'FAIL',
                        (a.get('facts') or {}).get('value_text') or ''), flush=True)
            # eksik kalan
            done = set(os.path.splitext(os.path.basename(p))[0]
                       for p in glob.glob(os.path.join(agentic.RESULTS, str(card), '*.json')))
            missing = [t for t in tests if t not in done]
            print('  ilerleme: %d/%d tamam' % (len(tests) - len(missing), len(tests)))
            if not args.no_block_controller:
                live.emit('stage', name='blok')
                try:
                    import block_controller as _bc
                    _bc.audit_card(card, cfg, only_keys=tests)
                except Exception as e:
                    live.emit('error', where='blok', error=str(e)[:300])
                    print('  BLOK-DENETLEYICI HATA %s' % str(e)[:200])

        if not (args.render_only or args.no_render):
            live.emit('stage', name='son')
        results = load_results(card, order_index=idx)
        val = None
        golden_p = os.path.join(ROOT, 'agent', 'golden', '%s.json' % card)
        if not args.no_validate and os.path.exists(golden_p):
            try:
                val = validate.validate_card(card, results)
                all_val.append(val)
                print('  DOGRULUK %.1f%% (%d/%d golden test >=95%%)' % (
                    val['accuracy'] * 100, val['passed'], val['count']))
                if val['state_count']:
                    print('  DURUM %d/%d testte beklenen kart durumu analizde geciyor' % (
                        val['state_passed'], val['state_count']))
                    for d in val['details']:
                        if d['state']:
                            print('    DURUM EKSIK %s: %s' % (d['test'], d['state']))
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
            import final_control
            doc = final_control.finalize(
                card, cfg, lambda: load_results(card), agentic.load_synthesis(card), val,
                workers=workers, ai=not (args.render_only or args.no_final_control))
            fc = doc['final_control']
            live.emit('report', status=doc['status'], counts=doc['counts'],
                      edits=len(fc['applied_edits']), rejected=len(fc['rejected_edits']),
                      errors=fc['errors'], reviewed=fc['reviewed'], handoff=doc['handoff'], paths=doc['paths'],
                      review={t['key']: t['review_reasons'] for t in doc['tests']
                              if t['review_reasons']},
                      accuracy=round(val['accuracy'] * 100, 1) if val else None)
            print('  SON KONTROL: %s; %d test, %d incelenecek, %d eksik; %d duzeltme, %d ret%s' % (
                doc['status'], doc['counts']['tests'], doc['counts']['needs_review'],
                doc['counts']['missing'], len(fc['applied_edits']), len(fc['rejected_edits']),
                '' if fc['reviewed'] else ' (AI son kontrolu yapilmadi)'))
            for e in fc['errors']:
                print('    HATA %s' % e)
            print('  yazildi:', ', '.join(doc['paths']))
        for name, u in runner.usage_report(reset=True).items():
            print('  TOKEN %-18s cagri=%d en buyuk girdi=%d toplam girdi=%d toplam cikti=%d%s' % (
                name, u['calls'], u['max_input'], u['input'], u['output'],
                ' (girdi tahmini; sunucu usage donmuyor)' if u['estimated'] else ''))
    times = {} if args.render_only else live.call_times()
    if times:
        live.emit('timing', kinds=times)
        for name, r in times.items():
            print('  SURE  %-18s cagri=%d ortanca=%ss en uzun=%ss zaman asimi=%d' % (
                name, r['calls'], r['median'], r['max'], r['timeouts']))
    if all_val:
        reviews = (os.path.join(agentic.OUTPUT, 'reviews') if os.environ.get('TESTANALIZ_OUTPUT')
                   else os.path.join(ROOT, 'docs', 'reviews'))
        os.makedirs(reviews, exist_ok=True)
        rp = os.path.join(reviews,
                          'agentic_validation_%s.md' % time.strftime('%Y-%m-%d'))
        with open(rp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(validate.report_md(all_val))
        print('rapor:', rp)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
