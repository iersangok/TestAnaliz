# -*- coding: utf-8 -*-
"""Verifier neden takiliyor, blok kontrolcu token'i neye harciyor?

Cift tiklayin veya: python -X utf8 app/takilma_teshis.py. Ozetler output/agent klasorune yazilir.
- Kayitlari yalniz okur; analizi, ayarlari ve sonuclari degistirmez, internete baglanmaz. Analiz surerken de calisir.
- takilma_teshis.txt: paylasilabilir ozet. Yalniz sayi ve genel kelimeler; tanimadigi her kelimeyi ve her sayiyi ▢ yapar.
- takilma_ornekleri.txt: modelin yazdigi metinden parcalar. KART BILGISI ICERIR, sizde kalsin.
- Ardindan son kontrol bulgularinin ozetini de cikarir (son_kontrol_teshis.py).
Yan klasorde v2 varsa (adi TestAnaliz ile baslayan klasorler) onu da kendisi bulur."""
import glob
import json
import os
import re
import statistics
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHARS = 3.5             # harf / token, kaba
LONG = 20000            # token; bundan uzun dusunme ayrintili incelenir
TOPICS = {
    'limit/birim': r'limit|birim|unit|\bband|bant|aralik|aralık|value_text',
    'ag/pin/malzeme': r'\bnet\b|\bnets\b|\bpin|\bağ\b|\bref\b|refdes|component|malzeme|test_point',
    'onceki/sonraki test': r'prior|previous|önceki|sonraki|q6|numbered_before|precondition',
    'cihaz durumu': r'device_state|cihaz durum|röle|relay|state_action|configure|setup',
    'baslik kaydi': r'aggregate|başlık|container|header',
    'onem derecesi': r'major|minor|severity|critical|kritik',
    'otomatik bulgu': r'det_review|deterministi|false_positive|true_positive|false positive|true positive',
    'cevabi yazma': r'json|output|write|format|schema|çıktı|yazayım|final answer',
    'arac kullanma': r'\btool|get_net|get_component|resolve_ref|get_block|araç',
}
TOPICS = {k: re.compile(v, re.I) for k, v in TOPICS.items()}
DOUBT = re.compile(r"\b(wait|actually|hmm|however|alternatively|re-?check|double.?check|let me (?:re|check|verify|think)"
                   r"|again|bekle|aslında|tekrar|yeniden|acaba|emin değil)\b", re.I)
SAFE = set('''a about above actually add again all already also alternatively am an analysis analyst and answer any are area as at
back be because been before below best but by call can card case check checking claim clear close complete condition confirm
consider consistent contradiction correct correction corrections could critical data decide decision description detail
deterministic device different do does done double each either empty enough error evidence exact expected fact facts
fail false family field final finding findings fine first for format forbidden from full generate get give given go good had has
have he here hmm how however i if in include incorrect information instead into is issue issues it its itself json just keep
know last let limit limits list look looks major make matches maybe me mean mention message might minor missing mode more
must my need net next no node not note notes now number of ok okay on once one only or other our out output over part pass
perhaps pin positive possible previous prior probably problem produce proceed provide question rather re read ready really
reason ref relevant repeat report required response result return review right rule rules same say schema second see seems
sentence severity should show since so some state step still such summary sure system tell test tests than that the their them
then there therefore these they thing think this those thought through thus to tool tools true trust try two type under unit
until up us use used user valid value verdict verify very wait was way we well were what when where whether which while why will
with within without word would write writing wrong yes yet you your
acaba ait alan ama amaç analiz ancak araç artık aslında aynı ayrı bağlı başka başlık bekle belki bence bilgi bir birim biraz biri
böyle bu bulgu bunu bunun burada bütün cevap çağır çelişki çıktı çok çünkü da daha dahil de değer değil denetle deneme devam
diğer diye doğru doğrula dur durum düzeltme eğer eksik emin en eski et evet farklı fazla gerçek gerek gerekir gibi göre hangi hata
hatalı hayır hem hepsi her hiç için içinde ile ilgili ilk ise istenen iyi kadar kanıt kararı karar kayıt kendi kesin ki kontrol
kural kullan küçük liste limit mi mı mu mü metin nasıl ne neden net not o olabilir olan olarak oldu olduğu olmalı olsun onun
önce önceki önem öyle sadece sebep sonra sonraki sonuç sonuçta soru şimdi şu tamam tek tekrar test testi testin tüm uygun üzere
var ve veri veya ver verdict ya yalnız yanlış yapalım yaz yazayım yazıyorum yeni yeniden yine yok yorum zaten'''.split())


def mask(text, limit=170):
    """Yalniz genel kelimeler kalir; kart adi, malzeme, ag, sayi ve tanimadigi her sey ▢ olur."""
    out = []
    for w in re.findall(r"[^\W_]+(?:[_'][^\W_]+)*|[^\w\s]", text):
        if re.match(r'\w', w):
            w = w if w.lower().replace("'s", '') in SAFE else '▢'
            if w == '▢' and out and out[-1] == '▢':
                continue
        elif w not in '.,:;?!(){}"':
            continue
        out.append(w)
    s = ' '.join(out)
    return s[:limit] + ('…' if len(s) > limit else '')


def words_of(text):
    """Sayilari ayni sayar: 'Adim 12', 'Adim 13' diye ilerleyen dongu de yakalansin."""
    spans = [(m.group(), m.start()) for m in re.finditer(r'\S+', text)]
    return [re.sub(r'\d+', '#', w) for w, _ in spans], [p for _, p in spans]


def find_loop(text):
    """Metnin sonunda art arda yinelenen parca: (kelime sayisi, kac kez, basladigi harf) veya None"""
    ws, at = words_of(text)
    n = len(ws)
    for p in range(1, min(600, n // 4) + 1):
        need = max(4 * p, 40)
        if need > n or any(ws[-i] != ws[-i - p] for i in range(1, need - p + 1)):
            continue
        k = n - 1
        while k - p >= 0 and ws[k] == ws[k - p]:
            k -= 1
        start = max(0, k - p + 1)
        return p, (n - start) // p, at[start], text[at[start]:at[min(n - 1, start + p)]]
    return None


def novelty(text):
    """Bes esit parcada, daha once gecmemis 8 kelimelik dizilerin yuzdesi. 100: hep yeni sey yaziyor."""
    ws, _ = words_of(text.lower())
    n, seen, out = len(ws) - 7, set(), []
    if n < 500:
        return []
    for part in range(5):
        lo, hi, new = part * n // 5, (part + 1) * n // 5, 0
        for i in range(lo, hi):
            g = hash(tuple(ws[i:i + 8]))
            new += g not in seen
            seen.add(g)
        out.append(round(100 * new / max(1, hi - lo)))
    return out


def visits(text, tests):
    """Her teste ortalama kac kez geri donuldu? Art arda ayni testten soz etmek tek ziyarettir."""
    ids = sorted({str(t).split('__')[0] for t in tests or []}, key=len, reverse=True)
    if len(ids) < 2:
        return None
    seq, last = 0, None
    for m in re.finditer(r'(?<![\w.])(?:%s)(?![\w])' % '|'.join(map(re.escape, ids)), text):
        if m.group() != last:
            seq, last = seq + 1, m.group()
    return seq / len(ids)


def topics(text):
    c = Counter()
    for s in re.split(r'(?<=[.!?\n])\s+', text):
        for name, rx in TOPICS.items():
            if rx.search(s):
                c[name] += 1
    total = sum(c.values()) or 1
    return {k: 100 * v / total for k, v in c.items()}


def study(c):
    """Bir model cevabini olcer; metnin kendisini yalniz ornek dosyasi icin kisaca saklar."""
    think, answer = c.pop('think'), c.pop('answer')
    text = answer if len(answer) > 200 and c['end'] != 'bitti' else think or answer
    c.update(tok=(len(think) + len(answer)) / CHARS, thinking=bool(think) or c.get('thinking'), loop=None)
    if c['kind'] not in ('verifier', 'blok', 'analist', 'son') or not text:
        return c
    lp = find_loop(text)
    if lp:
        p, times, at, unit = lp
        c['loop'] = {'words': p, 'times': times, 'at': at / CHARS, 'unit': unit, 'before': text[max(0, at - 1500):at],
                     'where': 'cevap' if text is answer else 'düşünme',
                     'draft': bool(re.search(r'"(?:pass|findings|issues)"\s*:', text[:at]))}
    c['drafts'] = len(re.findall(r'"(?:pass|findings)"\s*:', think))
    if think and c['kind'] in ('verifier', 'blok'):
        body = think[:lp[2]] if lp and text is think else think
        c.update(topics=topics(body), doubt=1000 * len(DOUBT.findall(body)) / max(1, len(body.split())),
                 visits=visits(body, c.get('tests')), novelty=novelty(think) if c['tok'] > 3000 else [])
        if c['kind'] == 'blok' and c['tok'] > LONG:
            c['sample'] = [think[int(len(think) * q):][:900] for q in (.1, .5, .9)]
    return c


def lines(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        for raw in f:
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def call_heat(out):
    """Blok cagrilarinin kaydi: [(baslangic, bitis, sicaklik)]. Alani yazmayan surum hep 0 ile soruyordu."""
    rows = []
    try:
        for r in lines(os.path.join(out, 'call_times.jsonl')):
            if r.get('kind') == 'blok':
                try:
                    end = time.mktime(time.strptime(r['at'], '%Y-%m-%d %H:%M:%S'))
                    rows.append((end - float(r.get('seconds') or 0), end, float(r.get('temperature') or 0)))
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        pass
    return rows


def heat_of(rows, start, end):
    """Bu aralikta suren cagrinin sicakligi; ayni anda biten cagrilar farkli sicakliktaysa ve ayirt edilemiyorsa None."""
    near = sorted((abs(a - start), heat) for a, b, heat in rows if abs(b - end) <= 3)
    if not near or len({h for d, h in near if d <= near[0][0] + 2}) > 1:
        return None
    return near[0][1]


def audit_kind(e):
    """Blok isinin turu: butun blok bastan mi okundu, yalniz degisen testler mi, duzeltme mi kontrol edildi?"""
    return 'karar' if e.get('decide') else 'düzeltme' if e.get('recheck') else 'değişen' if e.get('changed') else 'tam'


def from_events(path, new_from, heats=()):
    """Kosunun canli olay dosyasi: elle kesilen cevaplarin metni de buradadir."""
    tasks = {}

    def begin(tk, n):
        tk['call'] = {'think': '', 'answer': '', 'n': n, 'seen': (0, 0), 't': tk['t']}

    def finish(tk, end):
        c = tk.pop('call', None)
        if not c or not c['think'] and not c['answer']:
            return None
        c.pop('seen')
        c.update(end=end, **{k: tk.get(k) for k in ('kind', 'key', 'round', 'source', 'tests', 'thinking', 'tools')})
        c.update(audit=tk['audit'], task=(path, tk['id']), heat=heat_of(heats, c['t'], tk['t']) if tk['kind'] == 'blok' else None)
        c['version'] = 'yeni' if new_from and c['t'] >= new_from else 'eski'
        return study(c)
    for e in lines(path):
        kind, tk = e.get('type'), tasks.get(e.get('id'))
        done = None
        if kind == 'task':
            tasks[e['id']] = dict({k: e.get(k) for k in ('kind', 'key', 'round', 'source', 'tests', 'thinking')},
                                  tools=0, t=e.get('t') or 0, id=e['id'], audit=audit_kind(e))
            continue
        if not tk:
            continue
        tk['t'] = e.get('t') or tk['t']
        if kind == 'call':
            done = finish(tk, 'bitti')
            begin(tk, e.get('n') or 1)
        elif kind == 'progress' and 'call' in tk:
            c, (th, ch) = tk['call'], tk['call']['seen']
            tail, nth, nch = e.get('tail') or '', e.get('think') or 0, e.get('chars') or 0
            if e.get('thinking'):
                c['think'] += tail[-(nth - th):] if nth > th else ''
            elif nch > ch:
                c['answer'] += tail[-(nch - ch):]
            c['seen'] = (nth, nch)
        elif kind in ('cut', 'retry', 'limit_refused'):
            n = (tk.get('call') or {}).get('n', 1)
            done = finish(tk, 'sınır' if kind == 'cut' else 'koptu')
            begin(tk, n)
        elif kind == 'tool':
            done = finish(tk, 'bitti')
            tk['tools'] += 1
        elif kind == 'task_end':
            done = finish(tk, 'elle kesildi' if e.get('aborted') else 'koptu' if e.get('error') else 'bitti')
            tasks.pop(e['id'], None)
        if done:
            yield done
    for tk in tasks.values():
        done = finish(tk, 'yarım kaldı')
        if done:
            yield done


def from_work(out):
    """Canli kaydi olmayan surum (v2): ajanlarin cevap kayitlari."""
    for path in glob.glob(os.path.join(out, 'work', '*', '**', '*.jsonl'), recursive=True):
        name, tests = os.path.basename(path), None
        kind = ('blok' if '_block_controller_chunks' in path else 'verifier' if name.endswith('_verify.jsonl') else
                'diger' if name.startswith('_') else 'analist')
        if kind == 'blok':
            try:
                with open(os.path.join(out, 'block_controller', name[:-1]), encoding='utf-8') as f:
                    tests = json.load(f).get('tests')
            except (OSError, ValueError, AttributeError):
                pass
        for r in lines(path):
            m = r.get('message')
            if not isinstance(m, dict):
                continue
            think = str(m.get('reasoning') or m.get('reasoning_content') or '')
            args = ''.join(str((c.get('function') or {}).get('arguments') or '') for c in m.get('tool_calls') or [])
            yield study({'think': think, 'answer': str(m.get('content') or '') + args, 'kind': kind, 'tests': tests,
                         'audit': 'tam', 'heat': None, 'task': (path, r.get('at')),
                         'key': name, 'round': None, 'source': None, 'tools': r.get('round') or 0, 'version': 'v2',
                         'n': (r.get('round') or 0) + 1, 'end': 'sınır' if r.get('finish') == 'length' else 'bitti'})


def first_new(out):
    """Sicaklik alanini yazan ilk cagri: yeni surumun basladigi an."""
    try:
        for r in lines(os.path.join(out, 'call_times.jsonl')):
            if r.get('temperature') is not None:
                return time.mktime(time.strptime(r['at'], '%Y-%m-%d %H:%M:%S')) - 60
    except (OSError, ValueError, KeyError):
        pass
    return None


def k(n):
    return '-' if n is None else '%.0fbin' % (n / 1000) if n >= 1000 else '%d' % n


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def pct(a, b):
    return '%d/%d' % (a, b)


def top_topics(cs, n=5):
    tot = Counter()
    for c in cs:
        for name, v in (c.get('topics') or {}).items():
            tot[name] += v / len(cs)
    return ', '.join('%s %%%d' % (name, v) for name, v in tot.most_common(n)) or '-'


def audits(calls, say):
    """Denetimler ture ve sicakliga gore. Sinirda biten: son cevabi da kesik kaldi, sonuc cikmadi."""
    say('tür       sıcaklık denetim | sınıra çarpan sınırda biten döngü elle/yarım | ort.token en uzun')
    groups, order = {}, ('tam', 'değişen', 'düzeltme', 'karar')
    for c in calls:
        groups.setdefault((c['audit'], c['heat']), {}).setdefault(c['task'], []).append(c)
    for (kind, heat), tasks in sorted(groups.items(), key=lambda g: (order.index(g[0][0]), g[0][1] is None, g[0][1] or 0)):
        ts = list(tasks.values())
        say('%-9s %-8s %7d | %13d %13d %5d %10d | %9s %7s' % (
            kind, '?' if heat is None else '%.1f' % heat, len(ts), sum(any(c['end'] == 'sınır' for c in t) for t in ts),
            sum(t[-1]['end'] == 'sınır' for t in ts), sum(any(c['loop'] for c in t) for t in ts),
            sum(t[-1]['end'] in ('elle kesildi', 'yarım kaldı') for t in ts),
            k(med([sum(c['tok'] for c in t) for t in ts])), k(max(c['tok'] for t in ts for c in t))))


def report(name, calls, say, tell):
    say('\n######## %s: %d cevap okundu ########' % (name, len(calls)))
    say('\niş         sürüm düşünme istek        cevap ort.token en uzun | döngü sınır elle/yarım')
    groups = {}
    for c in calls:
        if c['kind'] in ('analist', 'verifier', 'blok', 'son'):
            groups.setdefault(({'değişen': 'blok kısa', 'düzeltme': 'blok düz.', 'karar': 'blok kar.'}.get(c['audit'], c['kind']), c['version'], 'açık' if c['thinking'] else 'kapalı',
                               'araç sonrası' if c['tools'] else 'ilk'), []).append(c)
    for g, cs in sorted(groups.items()):
        say('%-10s %-5s %-7s %-12s %5d %9s %7s | %5d %5d %5d' % (g + (
            len(cs), k(med([c['tok'] for c in cs])), k(max(c['tok'] for c in cs)), sum(bool(c['loop']) for c in cs),
            sum(c['end'] == 'sınır' for c in cs), sum(c['end'] in ('elle kesildi', 'yarım kaldı') for c in cs))))

    ver = [c for c in calls if c['kind'] == 'verifier' and c['thinking']]
    bad, good = [c for c in ver if c['loop']], [c for c in ver if not c['loop'] and c['end'] == 'bitti']
    say('\n--- A. DÜŞÜNEN VERIFIER: %d döngü, %d normal biten ---' % (len(bad), len(good)))
    odd = [c for c in ver if not c['loop'] and c['end'] != 'bitti' and c['tok'] > LONG]
    if odd:
        say('uzayıp bitmeyen ama birebir döngüsü olmayan: %d' % len(odd))
        for c in sorted(odd, key=lambda c: -c['tok'])[:6]:
            say('  %s token, %s, yeni bilgi %% (5 parça): %s' % (
                k(c['tok']), c['end'], ' '.join('%3d' % x for x in c.get('novelty') or []) or '-'))
    if bad:
        keys = Counter(c['key'] for c in bad)
        say('araç kullandıktan sonra : döngü %s, normal %s' % (
            pct(sum(c['tools'] > 0 for c in bad), len(bad)), pct(sum(c['tools'] > 0 for c in good), len(good))))
        say('düşünürken / cevap yazarken takılan: %d / %d' % (
            sum(c['loop']['where'] == 'düşünme' for c in bad), sum(c['loop']['where'] == 'cevap' for c in bad)))
        say('cevabı düşünmede bir kez yazdıktan sonra takılan: %s' % pct(sum(c['loop']['draft'] for c in bad), len(bad)))
        say('kaç ayrı testte: %d; aynı testte birden çok döngü: %d test' % (len(keys), sum(v > 1 for v in keys.values())))
        say('geri gönderen: ' + ', '.join('%s %d' % (a or 'yok (testin kendi turu)', b) for a, b in
                                          Counter(c['source'] for c in bad).most_common()))
        say('test turu: ' + ', '.join('%s. tur %d' % (a, b) for a, b in sorted(Counter(str(c['round']) for c in bad).items())))
        say('döngüden önce yazılan (ortanca token): %s; normal cevabın tamamı: %s' % (
            k(med([c['loop']['at'] for c in bad])), k(med([c['tok'] for c in good]))))
        say('döngüden önceki konular: ' + top_topics(bad))
        say('normal cevapta konular : ' + top_topics(good))
        say('kararsızlık sözü (1000 kelimede): döngü öncesi %.0f, normal %.0f' % (
            med([c.get('doubt') for c in bad]) or 0, med([c.get('doubt') for c in good]) or 0))
        say('ne tekrarlanıyor (▢ = gizlenen kelime):')
        for c in sorted(bad, key=lambda c: -c['loop']['times'])[:8]:
            lp = c['loop']
            say('  %d kelimelik parça, %d kez, %s token sonra: %s' % (lp['words'], lp['times'], k(lp['at']), mask(lp['unit'])))
            tell('\n===== %s | verifier | %s | tur %s =====\n[döngüden hemen önce]\n%s\n[tekrarlanan]\n%s' % (
                name, c['key'], c['round'], lp['before'], lp['unit'][:1500]))

    every = [c for c in calls if c['kind'] == 'blok' and c['thinking']]
    blk = [c for c in every if c['audit'] == 'tam']
    big = [c for c in blk if c['end'] != 'bitti' or c['tok'] > LONG]
    small = [c for c in blk if c not in big]
    say('\n--- B. BLOK KONTROLCÜ: tam denetimde %d uzun/kesilen, %d kısa biten cevap ---' % (len(big), len(small)))
    if every:
        audits(every, say)
    if blk:
        say('yalnız tam denetimler:\ntest  token  sonuç         araç döngü taslak ziyaret kararsız  yeni bilgi %% (baştan sona 5 parça)'.replace('%%', '%'))
        for c in sorted(big, key=lambda c: -c['tok'])[:14]:
            say('%4s %6s  %-12s %5d %5s %6d %7s %8.0f  %s' % (
                len(c.get('tests') or []) or '-', k(c['tok']), c['end'], c['tools'], 'var' if c['loop'] else '-',
                c.get('drafts') or 0, '-' if c.get('visits') is None else '%.1f' % c['visits'], c.get('doubt') or 0,
                ' '.join('%3d' % x for x in c.get('novelty') or []) or '-'))
        say('kısa bitenler (ortanca): test %s, token %s, ziyaret %s, kararsız %.0f' % (
            med([len(c.get('tests') or []) or None for c in small]) or '-', k(med([c['tok'] for c in small])),
            '-' if med([c.get('visits') for c in small]) is None else '%.1f' % med([c.get('visits') for c in small]),
            med([c.get('doubt') for c in small]) or 0))
        if big:
            say('uzunlarda konular: ' + top_topics(big, 9))
        if small:
            say('kısalarda konular: ' + top_topics(small, 9))
        for c in [c for c in big if c['loop']][:4]:
            say('  döngü: %d kelimelik parça, %d kez, %s token sonra: %s' % (
                c['loop']['words'], c['loop']['times'], k(c['loop']['at']), mask(c['loop']['unit'])))
        for c in sorted(big, key=lambda c: -c['tok'])[:3]:
            tell('\n===== %s | blok | %s test | %s token | %s =====' % (name, len(c.get('tests') or []), k(c['tok']), c['end']))
            for q, s in zip(('başı', 'ortası', 'sonu'), c.get('sample') or []):
                tell('[%s]\n%s' % (q, s))


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else HERE
    folders = [root] + sorted(p for p in glob.glob(os.path.join(os.path.dirname(root), 'TestAnaliz*'))
                              if os.path.isdir(p) and os.path.abspath(p) != root)
    summary, samples = [], []

    def say(s):
        print(s, flush=True)
        summary.append(s)
    say('TAKILMA TEŞHİSİ (ziyaret: bir teste ortalama kaç kez dönüldüğü; taslak: cevabın düşünmede kaç kez yazıldığı)')
    for n, folder in enumerate(folders):
        out = os.path.join(folder, 'output', 'agent')
        runs = sorted(glob.glob(os.path.join(out, 'runs', '*', 'events.jsonl')))
        calls, new, heats = [], first_new(out), call_heat(out)
        for path in runs:
            print('okunuyor: %s' % os.path.basename(os.path.dirname(path)), flush=True)
            calls += list(from_events(path, new, heats))
        if not runs and os.path.isdir(os.path.join(out, 'work')):
            calls = list(from_work(out))
        if calls:
            report('%d. klasör (%s)' % (n + 1, 'v3' if runs else 'v2'), calls, say, samples.append)
    if len(summary) == 1:
        say('Kayıt bulunamadı. Bu dosya TestAnaliz içindeki app klasöründe olmalı.')
    os.makedirs(os.path.join(root, 'output', 'agent'), exist_ok=True)
    paths = [os.path.join(root, 'output', 'agent', x) for x in ('takilma_teshis.txt', 'takilma_ornekleri.txt')]
    with open(paths[0], 'w', encoding='utf-8-sig') as f:
        f.write('\n'.join(summary) + '\n')
    with open(paths[1], 'w', encoding='utf-8-sig') as f:
        f.write('KART BİLGİSİ İÇERİR, PAYLAŞMAYIN\n' + '\n'.join(samples) + '\n')
    print('\nYazıldı: %s' % paths[0])
    opened = paths[:1]
    try:        # ikinci ozet cikmazsa birincisi yine acilir
        if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
            sys.path.append(os.path.dirname(os.path.abspath(__file__)))
        import son_kontrol_teshis
        extra = son_kontrol_teshis.run(root)
        if extra:
            print('\nYazıldı: %s' % extra)
            opened.append(extra)
    except Exception as e:
        print('\nSon kontrol özeti çıkarılamadı: %s: %s' % (type(e).__name__, e))
    if hasattr(os, 'startfile') and len(sys.argv) < 2:
        for p in opened:
            os.startfile(p)


if __name__ == '__main__':
    main()
