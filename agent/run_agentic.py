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
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import agent_decide  # noqa: E402
import agentic  # noqa: E402
import card_info  # noqa: E402
import evidence  # noqa: E402
import live  # noqa: E402
import manual  # noqa: E402
import restarts as restarts_mod  # noqa: E402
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
    live.emit('run', card=str(card), tests=rows, workers=workers, verifier_restart=True,
              block_workers=cfg.get('block_workers'),
              card_info=bool(card_info.text(card)),
              models={r: c.get('model') for r, c in roles.items()},
              timeouts={r: c.get('timeout') for r, c in roles.items()})


def _announce_audits(card, tests, todo, redo, renew, force):
    """Blok ve son kontrol baslamadan, onceki denetimlerden hangilerinin kullanilacagini ekrana bildirir."""
    try:
        import block_controller
        import final_control
        coming, rewritten = {}, []
        for k in todo:
            old, cc = agentic._read_result(card, k) or {}, evidence.condition_card(card, k.split('__')[0], k)
            if k in redo or force:
                coming[k] = {'restarted_at': 'simdi'}       # hicbir kayitli denetimle eslesmez
            elif old.get('edit') or agentic.load_cached(card, k, cc):
                coming[k] = old                             # elle yazilan metin veya yarim kalan tur surer
            else:
                coming[k] = {'input_fingerprint': evidence.input_fingerprint(cc),
                             **{x: old.get(x) for x in ('restarted_at', 'forced_at')}}
            if k in redo or force or not old.get('edit'):
                rewritten.append(k)
        live.emit('audit_plan', blocks=block_controller.plan(card, tests, coming, renew),
                  finals=final_control.plan(card, load_results(card), rewritten))
    except Exception as e:          # yalniz bilgi: analizi durdurmaz
        print('  onceki denetim bilgisi okunamadi: %s' % str(e)[:200], flush=True)


def _process(card, key, cfg, failed, force=False, restart=False, retry=False):
    """Tek testin analizi. Donen: yeni sonuc yazildi mi, API hatasi aldiysa 'lost'. Hata, kosuyu durdurmaz."""
    t0 = time.time()
    try:
        res = (agentic.restart_test(card, key, cfg, retry=retry) if restart else
               agentic.run_test(card, key.split('__')[0], key, cfg, force=force, result_key=key))
    except live.Aborted:
        raise
    except Exception as e:
        old = agentic._read_result(card, key) or {}
        kept = None if not (restart or old.get('edit')) or not old or old.get('incomplete') else (
            'ok' if agentic.accepted(old) else 'review')
        if not kept:
            failed[key] = e
        live.emit('test_error', key=key, error=str(e)[:300], kept=kept)
        print('  %-7s HATA %s%s' % (key, str(e)[:180], ' (eski sonuc duruyor)' if kept else ''), flush=True)
        return 'lost' if isinstance(e, agent_decide.ApiError) else False
    failed.pop(key, None)
    print('  %-7s %5.1fs det=%d ver=%s %s' % (
        key, time.time() - t0, len(res.get('deterministic_issues') or []),
        'PASS' if (res.get('verifier') or {}).get('pass') else 'FAIL',
        ((res.get('analysis') or {}).get('facts') or {}).get('value_text') or ''), flush=True)
    return True


def _analyze(todo, redo, run, workers, restarts):
    """Testleri paralel isler. redo: bastan analiz edilecekler. Kosu surerken yeniden baslatilan test
    siradaki bos kanala girer; o anda isleniyorsa gecisi kesilmistir ve hemen bastan baslar.
    API hatasi alan test, sirada bekleyen kalmayinca ilk bos kanalda bir kez daha denenir."""
    todo, redo, running = list(todo), set(redo), {}
    lost, retried, fresh = [], set(), set()     # fresh: bastan analiz edilirken islenenler
    with ThreadPoolExecutor(max_workers=workers) as ex:
        while todo or running or lost:
            while (todo or lost) and len(running) < workers:
                if not todo:
                    key = lost.pop(0)
                    retried.add(key)
                    live.emit('retry_failed', keys=[key])
                    print('  %-7s API hatasi almisti, bir kez daha deneniyor' % key, flush=True)
                    running[ex.submit(run, key, restart=key in fresh, retry=True)] = key
                    continue
                key = todo.pop(0)
                (fresh.add if key in redo else fresh.discard)(key)
                running[ex.submit(run, key, restart=key in redo)] = key
                redo.discard(key)
            done = wait(running, timeout=restarts.poll(), return_when=FIRST_COMPLETED).done
            for key in reversed(restarts.take()):       # her biri basa eklenir: toplu istek kart sirasiyla islensin
                redo.add(key)
                retried.discard(key)
                lost = [k for k in lost if k != key]
                if key not in running.values():
                    todo = [key] + [k for k in todo if k != key]
            for fut in done:
                key = running.pop(fut)
                if key in redo:
                    todo.insert(0, key)
                elif fut.result() == 'lost' and key not in retried:
                    lost.append(key)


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
    ap.add_argument('--restart', default=None,
                    help='virgulle ic anahtarlar: yalniz bunlari bastan analiz et; --tests icindeki '
                         'diger testlerin kayitli sonucu kullanilir')
    ap.add_argument('--restart-block', default=None,
                    help='virgulle ic anahtarlar: hicbir test analiz edilmez, yalniz bu testlerin blogu denetlenir')
    ap.add_argument('--restart-final', action='store_true',
                    help='hicbir test analiz edilmez; son kontrolun okuyamadigi bolumler yeniden okunur')
    ap.add_argument('--manual', default=None,
                    help='elle islem dosyasi {test, action, fields}: once uygulanir, sonra yalniz o testin '
                         'denetimi ve raporu yenilenir (manual.py)')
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
    opts = cfg
    if args.render_only and args.manual:
        try:
            opts = runner.load_cfg()        # baglam secenekleri kosudakiyle ayni olsun; yoksa kayitlar eski gorunur
        except (Exception, SystemExit):
            opts = {}
    evidence.set_options(opts)
    if args.no_card_context:
        cfg['card_context'] = 0
    all_val = []
    failures = 0
    only = redo = [k for k in (args.restart or '').split(',') if k]
    if args.manual:
        with open(args.manual, encoding='utf-8') as f:
            m = json.load(f)
        manual.apply(cards[0], m['test'], m['action'], m.get('fields'))
        only, redo = [m['test']], []
    blocks = [k for k in (args.restart_block or '').split(',') if k]
    narrow = bool(only or blocks or args.restart_final)     # digerlerinin kayitli hali kullanilir
    events = os.environ.get('TESTANALIZ_EVENTS')
    restarts = restarts_mod.Restarts(os.path.join(os.path.dirname(events), 'restart') if events else None)
    restarts.hot, restarts.hot_final = set(blocks), args.restart_final
    for card in cards:
        failed, renew, asked = {}, set(only + blocks) if narrow else None, None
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
            todo = [k for k in redo if k in tests]
            for t in tests:
                cc = evidence.condition_card(card, t.split('__')[0], t)
                if cc.get('error'):
                    failed[t] = cc['error']
                    live.emit('test_error', key=t, error=cc['error'])
                    print('  %-7s HATA %s' % (t, cc['error']))
                    continue
                old = None if args.force else agentic.load_cached(card, t, cc)
                mine = None if args.force else agentic._read_result(card, t)
                if mine and mine.get('edit'):       # girdi degisse de duzenleme durur; son kontrol isaretler
                    old = mine
                    if (mine.get('verifier') or {}).get('pending') and t not in todo:
                        todo.append(t)
                if old is not None and not old.get('incomplete'):
                    live.emit('test', key=t, rounds=old.get('repair_rounds') or 0, cached=True,
                              ok=agentic.accepted(old), **agentic.flags(old))
                elif not narrow:
                    todo.append(t)
                elif t not in only:
                    live.emit('skipped', key=t)
                if t in redo:
                    live.emit('restart', key=t, running=False)
            print('  %d test kayitli, %d test islenecek (paralel %d)' % (
                len(tests) - len(todo), len(todo), workers))
            if args.max_tests and len(todo) > args.max_tests:
                print('  (max-tests: ilk %d test islenecek)' % args.max_tests)
                todo = todo[:args.max_tests]

            before = {}

            def run(key, restart=True, retry=False):
                force = args.force
                if renew is not None:       # kosu surerken yeniden baslatilan testin blogu da denetlenir
                    renew.add(key)
                if force and not restart:
                    now = agentic.saved_at(card, key)
                    if not retry:
                        before[key] = now
                        agentic.drop_draft(card, key)
                    force = now == before.get(key)      # bu kosuda biten turlar yeniden denemede korunur
                return _process(card, key, cfg, failed, force=force, restart=restart, retry=retry)
            restarts.run = lambda key: run(key) is True
            first = restarts.take()
            _announce_audits(card, tests, list(dict.fromkeys(first + todo)), set(first + redo), renew, args.force)
            _analyze(first + [t for t in todo if t not in first], first + redo, run, workers, restarts)

        def audit_blocks(renew, asked):
            try:
                import block_controller as _bc
                while True:
                    _bc.audit_card(card, cfg, only_keys=tests, restarts=restarts, renew=renew, asked=asked)
                    if not restarts.unaudited:
                        break
                    # sonucu ilk kez olusan test icin bloklar yeniden kurulur; digerleri kayitli
                    asked = set(restarts.unaudited)
                    renew = renew if renew is None else renew | asked
                    restarts.unaudited = []
            except Exception as e:
                live.emit('error', where='blok', error=str(e)[:300])
                print('  BLOK-DENETLEYICI HATA %s' % str(e)[:200])

        def reread(keys):
            live.emit('stage', name='blok')
            audit_blocks(set(keys), set(keys))
            live.emit('stage', name='son')

        while True:
            if not args.render_only:
                # eksik kalan
                done = set(os.path.splitext(os.path.basename(p))[0]
                           for p in glob.glob(os.path.join(agentic.RESULTS, str(card), '*.json')))
                missing = [t for t in tests if t not in done]
                print('  ilerleme: %d/%d tamam' % (len(tests) - len(missing), len(tests)))
                if not args.no_block_controller:
                    if renew is not None:       # testler islenirken ekrandan istenen bloklar
                        renew.update(restarts.blocks)
                    live.emit('stage', name='blok')
                    audit_blocks(renew, asked)

            if not (args.render_only or args.no_render):
                live.emit('stage', name='son')
            results = load_results(card, order_index=idx)
            val = None
            golden_p = os.path.join(ROOT, 'agent', 'golden', '%s.json' % card)
            if not args.no_validate and os.path.exists(golden_p):
                try:
                    val = validate.validate_card(card, results)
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
                    workers=workers, ai=not (args.render_only or args.no_final_control),
                    restarts=restarts, blocks=None if args.no_block_controller else reread)
                fc = doc['final_control']
                live.emit('report', status=doc['status'], counts=doc['counts'],
                          edits=len(fc['applied_edits']), rejected=len(fc['rejected_edits']),
                          issues=len(fc['issues']), errors=fc['errors'], reviewed=fc['reviewed'], handoff=doc['handoff'], paths=doc['paths'],
                          review={t['key']: t['review_reasons'] for t in doc['tests']
                                  if t['status'] == 'incele'},
                          accuracy=round(val['accuracy'] * 100, 1) if val else None)
                print('  SON KONTROL: %s; %d test, %d incelenecek, %d eksik; %d duzeltme, %d ret%s' % (
                    doc['status'], doc['counts']['tests'], doc['counts']['needs_review'],
                    doc['counts']['missing'], len(fc['applied_edits']), len(fc['rejected_edits']),
                    '' if fc['reviewed'] else ' (AI son kontrolu yapilmadi)'))
                for e in fc['errors']:
                    print('    HATA %s' % e)
                print('  yazildi:', ', '.join(doc['paths']))
            if card != cards[-1] or restarts.close():
                break
            # rapor hazirlanirken yeniden baslatilan testler: analiz, blok ve son kontrol tekrar.
            # yalniz blok veya son kontrol istendiyse hicbir test analiz edilmez
            again = restarts.take()
            asked = set(again + restarts.take_blocks())
            renew = renew if renew is None else renew | asked
            if again:
                live.emit('stage', name='test')
                _analyze(again, again, run, workers, restarts)
        if val:
            all_val.append(val)
        failures += len(failed)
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
