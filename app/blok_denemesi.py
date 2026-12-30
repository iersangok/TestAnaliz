# -*- coding: utf-8 -*-
"""Blok kontrolcu ozetle mi, tam metinle mi daha iyi? Token siniri uzun dusunmeden mi, tekrardan mi doluyor?

blok_denemesi.bat dosyasina cift tiklayin. En son denetlenen kartin 3 blogunu bugunku ozetle ve tam metinle denetletir.
- Uygulamada secili modeli kullanir. Kayitli sonuclari, blok denetimlerini ve ayarlari degistirmez; bulgular analiste gitmez.
- Biten denetim saklanir: pencere kapanirsa yeniden cift tiklayinca yalniz kalanlar calisir. --yeniden: hepsi bastan.
- blok_denemesi_ozeti.txt: paylasilabilir. Yalniz sayilar ve sabit sozler; test numarasi, ad ve model metni yazmaz.
- blok_denemesi_bulgulari.txt: dogru mu yanlis mi diye okunacak bulgular. KART BILGISI ICERIR, sizde kalsin."""
import glob
import hashlib
import json
import os
import shutil
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in ('app', 'agent', os.path.join('docs', 'analysis')):
    if os.path.join(HERE, _p) not in sys.path:
        sys.path.append(os.path.join(HERE, _p))
import agent_decide  # noqa: E402
import agentic  # noqa: E402
import block_controller  # noqa: E402
import live  # noqa: E402
import runner  # noqa: E402
import takilma_teshis as teshis  # noqa: E402

MODES = {'ozet': False, 'tam': True}
LABEL = {'ozet': 'özet', 'tam': 'tam metin'}
BLOCKS = 3
NAMES = ('blok_denemesi_ozeti.txt', 'blok_denemesi_bulgulari.txt')
FRESH = 40              # yeni 8 kelimelik dizilerin orani bunun altina inerse metin buyuk olcude tekrardir
BUSY_S = 20             # kosu olay dosyasi bu kadar yeniyse analiz suruyor


def folder():
    return os.path.join(agentic.OUTPUT, 'blok_denemesi')


def pick():
    """(kart, [(aile, testler, neden secildi)]). Son denetlenen kart: token sinirina takilan, en kalabalik ve orta boy blok."""
    rows = {}
    for path in glob.glob(os.path.join(block_controller.OUT, 'block_controller_*.json')):
        c = block_controller._load_json(path) or {}
        card = os.path.basename(path)[len('block_controller_'):].split('_')[0]
        keys = [k for k in c.get('tests') or [] if (block_controller._read_result(card, k) or {}).get('analysis')]
        if card != 'summary' and len(keys) > 1:
            rows.setdefault(card, []).append((os.path.getmtime(path), str(c.get('family') or ''), keys, str(c.get('error') or '')))
    if not rows:
        return None, []
    card = max(rows, key=lambda x: max(r[0] for r in rows[x]))
    left = sorted(rows[card], key=lambda r: (-len(r[2]), r[1], r[2]))
    out = []

    def take(r, why):
        left.remove(r)
        out.append((r[1], r[2], why))
    cut = [r for r in left if 'token sınırında' in r[3]]
    if cut:
        take(cut[0], 'daha önce sınıra takılmış')
    if left:
        take(left[0], 'en kalabalık')
    while left and len(out) < BLOCKS:
        mid = statistics.median(len(r[2]) for r in left)
        take(min(left, key=lambda r: abs(len(r[2]) - mid)), 'orta boy')
    return card, out


def job_id(card, keys, mode, cfg):
    """Metin, model veya sinir degisirse deneme yeniden calisir."""
    b = agent_decide.role_cfg(cfg, 'block')
    raw = [card, mode, block_controller._results_sig(card, keys), b.get('model'), agentic._out(cfg)]
    return hashlib.sha256(json.dumps(raw).encode('utf-8')).hexdigest()[:12]


def measure(path, source, tests):
    """Denemenin canli kaydindan sayilar: token, sinira carpma, tekrar."""
    ids, cuts, refused, end = set(), [], 0, {}
    for e in teshis.lines(path):
        if e.get('type') == 'task' and e.get('source') == source:
            ids, cuts, refused, end = {e.get('id')}, [], 0, {}
        elif e.get('id') in ids and e.get('type') == 'cut':
            cuts.append(e.get('limit'))
        elif e.get('id') in ids and e.get('type') == 'limit_refused':
            refused += 1
        elif e.get('id') in ids and e.get('type') == 'task_end':
            end = e
    calls = [c for c in teshis.from_events(path, None) if c.get('source') == source and c['task'][1] in ids]
    out = {'calls': len(calls), 'in': end.get('tokens_in') or 0, 'out': end.get('tokens_out') or 0,
           'biggest': max([c['tok'] for c in calls] or [0]), 'cuts': cuts, 'refused': refused, 'repeats': 0, 'long_cuts': 0,
           'visits': teshis.med([c.get('visits') for c in calls]), 'novelty': []}
    out['out'] = out['out'] or round(sum(c['tok'] for c in calls))      # sunucu saymadiysa harften kestirilir
    if calls:
        out['novelty'] = max(calls, key=lambda c: c['tok']).get('novelty') or []
    for c in calls:
        again = bool(c.get('loop')) or bool(c.get('novelty')) and min(c['novelty'][-2:]) < FRESH
        out['repeats'] += again
        if c['end'] == 'sınır':
            out['long_cuts'] += not again
    return out


def run_one(card, fam, keys, mode, n, cfg, path):
    source, t0 = '%d:%s' % (n, mode), time.time()
    try:
        with live.context(source=source):
            res = block_controller.audit_chunk(card, fam, keys, cfg, full=MODES[mode],
                                               logp=path[:-len('events.jsonl')] + '%d_%s.jsonl' % (n, mode)) or {}
    except Exception as e:      # digerleri surer; hata metni yalniz yerel dosyaya yazilir
        res = {'error': '%s: %s' % (type(e).__name__, agent_decide.redact(cfg, e)[:300]), 'failed': True}
    return dict(measure(path, source, keys), seconds=round(time.time() - t0), mode=mode, tests=len(keys), at=time.time(),
                error=res.get('error') or '', failed=bool(res.get('failed')),
                findings=[f for f in res.get('findings') or [] if isinstance(f, dict)], notes=res.get('family_notes') or [])


def majors(r):
    return [f for f in r['findings'] if block_controller._is_major(f.get('severity'))]


def verdict(r):
    if r['failed']:
        return 'model cevap vermedi'
    if r['error']:
        return 'sonuç çıkmadı' + (', sınırda kesildi' if r['cuts'] else '')
    return 'bitti, sınıra çarptı' if r['cuts'] else 'bitti'


def cause(r):
    """Sinir neden doldu?"""
    if not r['cuts']:
        return 'tekrar var' if r['repeats'] else '-'
    if not r['repeats']:
        return 'uzun düşünme'
    return 'tekrar ve uzun düşünme' if r['long_cuts'] else 'tekrar'


def report(blocks, done):
    """(paylasilabilir ozet, kart bilgisi iceren bulgular)"""
    say = ['BLOK KONTROLCÜ DENEMESİ: özet ve tam metin', 'Bu dosyada kart bilgisi yoktur.', '']
    tell = ['KART BİLGİSİ İÇERİR, PAYLAŞMAYIN', 'Her bulgunun yanına doğru veya yanlış yazın.', '']
    for n, (fam, keys, why) in enumerate(blocks, 1):
        say.append('%d. blok: %d test, %s' % (n, len(keys), why))
        tell.append('===== %d. blok: %s =====' % (n, fam))
        for mode in MODES:
            r = done.get((n, mode))
            if not r:
                say.append('  %-9s  henüz bitmedi' % LABEL[mode])
                continue
            say.append('  %-9s  %s | girdi %s, cevap+düşünme %s token, en uzun cevap %s | %d dk | istek %d' % (
                LABEL[mode], verdict(r), teshis.k(r['in']), teshis.k(r['out']), teshis.k(r['biggest']),
                round(r['seconds'] / 60), r['calls']))
            say.append('             sınıra çarpma %d%s, neden: %s | yeni bilgi %% %s | teste dönüş %s | önemli bulgu %d, küçük %d' % (
                len(r['cuts']), ' (%s)' % ', '.join(teshis.k(x) for x in r['cuts']) if r['cuts'] else '', cause(r),
                ' '.join(map(str, r['novelty'])) or '-', '-' if r['visits'] is None else '%.1f' % r['visits'],
                len(majors(r)), len(r['findings']) - len(majors(r))))
            tell.append('--- %s ---%s' % (LABEL[mode], ' ' + r['error'] if r['error'] else '' if r['findings'] else ' bulgu yok'))
            for f in sorted(r['findings'], key=lambda f: not block_controller._is_major(f.get('severity'))):
                tell.append('[%s] %s: %s\n    düzeltme: %s\n    doğru mu? ' % (
                    'önemli' if block_controller._is_major(f.get('severity')) else 'küçük', f.get('test'), f.get('issue'),
                    f.get('correction')))
        a, b = done.get((n, 'ozet')), done.get((n, 'tam'))
        if a and b and not a['error'] and not b['error']:
            x, y = ({str(f.get('key') or f.get('test')) for f in majors(r)} for r in (a, b))
            say.append('  önemli bulgu yazılan test: ikisinde de %d, yalnız özette %d, yalnız tam metinde %d' % (
                len(x & y), len(x - y), len(y - x)))
        say.append('')
        tell.append('')
    say += ['girdi ve cevap+düşünme: bloktaki bütün isteklerin toplamı.',
            'yeni bilgi: en uzun düşünme 5 parçaya bölünür; her parçada daha önce yazılmamış metnin yüzdesi. Düşerse model tekrarlıyor.',
            'teste dönüş: düşünürken bir teste ortalama kaç kez dönüldüğü.',
            'Her blok her hâliyle bir kez çalışır; küçük farklar rastlantı olabilir.']
    return '\n'.join(say) + '\n', '\n'.join(tell) + '\n'


def save(blocks, done):
    paths = [os.path.join(agentic.OUTPUT, x) for x in NAMES]
    for path, text in zip(paths, report(blocks, done)):
        with open(path, 'w', encoding='utf-8-sig') as f:
            f.write(text)
    return paths


def busy():
    now = time.time()
    return any(now - os.path.getmtime(p) < BUSY_S for p in glob.glob(os.path.join(agentic.OUTPUT, 'runs', '*', 'events.jsonl')))


def trial(cfg, again=False):
    """Eksik denemeleri calistirir; (bloklar, {(blok no, hal): olcum}) veya blok yoksa (None, {})."""
    if again:
        shutil.rmtree(folder(), ignore_errors=True)
    card, blocks = pick()
    if not blocks:
        return None, {}
    os.makedirs(folder(), exist_ok=True)
    jobs, done, lock = [], {}, threading.Lock()
    for n, (fam, keys, _why) in enumerate(blocks, 1):
        for mode in MODES:
            path = os.path.join(folder(), job_id(card, keys, mode, cfg) + '.json')
            old = block_controller._load_json(path)
            if old and not old.get('failed'):
                done[n, mode] = old
            else:
                jobs.append((n, fam, keys, mode, path))
    print('%d blok, %d denetim: %d hazır, %d çalışacak (aynı anda en çok %d)' % (
        len(blocks), 2 * len(blocks), len(done), len(jobs), max(1, cfg.get('test_workers') or 1)), flush=True)
    save(blocks, done)
    if not jobs:
        return blocks, done
    events, times = os.path.join(folder(), time.strftime('%Y%m%d-%H%M%S_') + 'events.jsonl'), live._times_path
    live._times_path = lambda: os.path.join(folder(), 'call_times.jsonl')       # analizin sure kaydina karismasin
    live.start(events)
    t0, stop = time.time(), threading.Event()

    def tick():
        while not stop.wait(60):
            print('  %d dk: %d/%d denetim bitti, sürüyor' % ((time.time() - t0) / 60, len(done), 2 * len(blocks)), flush=True)

    def one(job):
        n, fam, keys, mode, path = job
        r = run_one(card, fam, keys, mode, n, cfg, events)
        with lock:
            done[n, mode] = r
            block_controller._save_json(path, r)
            save(blocks, done)
        print('  %d. blok, %s: %s (%d dk)' % (n, LABEL[mode], verdict(r), round(r['seconds'] / 60)), flush=True)
    threading.Thread(target=tick, daemon=True).start()
    try:
        with ThreadPoolExecutor(max_workers=max(1, cfg.get('test_workers') or 1)) as ex:
            list(ex.map(one, jobs))
    finally:
        stop.set()
        live.stop()
        live._times_path = times
    return blocks, done


def app_cfg():
    """Uygulamadaki baglanti, model ve paralel sayisi."""
    import server
    try:
        os.environ.update(server._run_env(server.settings(), False, 0))
    except server.Bad as e:
        raise SystemExit('Uygulamada model seçili değil: %s' % e) from None
    return runner.load_cfg()


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if busy():
        raise SystemExit('Analiz sürüyor. Süreler karışmasın diye bitince yeniden çift tıklayın.')
    cfg = app_cfg()
    block_controller.evidence.set_options(cfg)
    print('Blok kontrolcü denemesi. Uzun sürebilir; pencereyi kapatmayın, bilgisayar uykuya geçmesin.', flush=True)
    blocks, done = trial(cfg, '--yeniden' in sys.argv)
    if not blocks:
        raise SystemExit('Denetlenmiş blok bulunamadı. Önce bir kartı blok kontrolcüyle analiz edin.')
    paths = save(blocks, done)
    print('\n' + report(blocks, done)[0] + '\nPaylaşılabilir özet: %s\nSizde kalacak bulgular: %s' % tuple(paths))
    if hasattr(os, 'startfile'):
        for p in paths:
            os.startfile(p)


if __name__ == '__main__':
    main()
