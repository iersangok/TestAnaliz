# -*- coding: utf-8 -*-
"""Kosunun paralel kanallari: ayni anda kac test ve kac blok islenir, siradaki test hangisi.

Iki sayi birbirinden bagimsizdir: analist/verifier isleri (duzeltmeler ve son kontrol dahil) `tests`, blok
denetimleri `blocks` sayisini asmaz. Ekran, kosu klasorundeki `paralel.json` dosyasini degistirince yeni sayi
hemen gecerli olur; suren isler kesilmez, sayi dusurulduyse bitenlerin yerine yenisi baslamaz.
"""
import json
import os
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import live

MOST = 10               # her sayinin ust siniri (app/server.py MAX_WORKERS ile ayni)
POLL_S = 1


class Lanes:
    def __init__(self, tests=6, blocks=6, path=None):
        self.tests, self.blocks, self.path = max(1, int(tests)), max(1, int(blocks)), path
        self.stamp, self.used, self.lock = None, set(), threading.Lock()

    def refresh(self):
        """Ekrandan gelen yeni sayilari okur. Dosya yoksa veya bozuksa eldeki sayilar surer."""
        if not self.path:
            return self
        try:
            stamp = os.stat(self.path).st_mtime_ns
            if stamp == self.stamp:
                return self
            with open(self.path, encoding='utf-8') as f:
                new = json.load(f)
            tests, blocks = (min(MOST, max(1, int(new[k]))) for k in ('tests', 'blocks'))
        except (OSError, ValueError, KeyError, TypeError):
            return self
        self.stamp = stamp
        if (tests, blocks) != (self.tests, self.blocks):
            self.tests, self.blocks = tests, blocks
            live.emit('lanes', workers=tests, block_workers=blocks)
        return self

    def pool(self):
        """Sayilar sonradan artabilir; ayni anda kac is verilecegine cagiran bakar."""
        return ThreadPoolExecutor(max_workers=max(self.tests, MOST) + max(self.blocks, MOST))

    def on(self, fn, *args, **kw):
        """fn'i en kucuk numarali bos kanalda calisir gosterir (ekrandaki satir)."""
        with self.lock:
            n = next(i for i in range(len(self.used) + 1) if i not in self.used)
            self.used.add(n)
        try:
            with live.lane(n):
                return fn(*args, **kw)
        finally:
            with self.lock:
                self.used.discard(n)

    def map(self, fn, items):
        """fn(oge) sonuclari, ogelerin sirasiyla; ayni anda en cok `tests` tanesi calisir."""
        items, out, running = list(items), {}, {}
        with self.pool() as ex:
            while len(out) < len(items):
                self.refresh()
                while len(out) + len(running) < len(items) and len(running) < self.tests:
                    i = len(out) + len(running)
                    running[ex.submit(self.on, fn, items[i])] = i
                for fut in wait(running, timeout=POLL_S if self.path else None, return_when=FIRST_COMPLETED).done:
                    out[running.pop(fut)] = fut.result()
        return [out[i] for i in range(len(items))]


class TestQueue:
    """Analiz edilecek testlerin sirasi. redo: bastan analiz edilecekler. Kosu surerken yeniden baslatilan test
    one gecer; o anda isleniyorsa gecisi kesilmistir ve hemen bastan baslar. API hatasi alan test, sirada bekleyen
    kalmayinca ilk bos kanalda bir kez daha denenir. on_empty: ilk kez hic test kalmayinca cagrilir."""
    __test__ = False        # pytest bunu bir test sinifi sanmasin

    def __init__(self, todo, redo, run, on_empty=None):
        self.todo, self.redo, self.run, self.on_empty = list(todo), set(redo), run, on_empty
        self.busy, self.lost, self.retried, self.fresh = set(), [], set(), set()   # fresh: bastan analiz edilirken islenenler

    @property
    def left(self):
        """Sonucu henuz kesinlesmemis testler: sirada, isleniyor veya yeniden denenecek."""
        return self.busy | set(self.todo) | set(self.lost)

    def check_empty(self):
        if self.on_empty and not self.left:
            told, self.on_empty = self.on_empty, None
            told()

    def restart(self, key):
        self.redo.add(key)
        self.retried.discard(key)
        self.lost = [k for k in self.lost if k != key]
        if key not in self.busy:
            self.todo = [key] + [k for k in self.todo if k != key]

    def take(self, blocked=()):
        """Siradaki test: (anahtar, calistirilacak is). blocked: su an dokunulmayacak testler."""
        for key in self.todo:
            if key not in blocked:
                self.todo.remove(key)
                again = key in self.redo
                (self.fresh.add if again else self.fresh.discard)(key)
                self.redo.discard(key)
                self.busy.add(key)
                return key, lambda: self.run(key, restart=again)
        for key in () if self.todo else self.lost:
            if key not in blocked:
                self.lost.remove(key)
                self.retried.add(key)
                self.busy.add(key)
                live.emit('retry_failed', keys=[key])
                print('  %-7s API hatasi almisti, bir kez daha deneniyor' % key, flush=True)
                return key, lambda: self.run(key, restart=key in self.fresh, retry=True)
        return None

    def done(self, key, fut):
        """Biten is. Donen: yeni sonuc yazildi mi?"""
        self.busy.discard(key)
        if key in self.redo:            # islenirken yeniden baslatildi
            self.todo.insert(0, key)
            return False
        result = fut.result()
        if result == 'lost' and key not in self.retried:
            self.lost.append(key)
        return result is True

    def requeue_busy(self):
        """Dongu yarida kaldiysa islenmekte olanlar siraya doner."""
        self.todo, self.busy = [k for k in self.busy if k not in self.todo] + self.todo, set()


def analyze(queue, lanes, restarts):
    """Yalniz testler: blok kontrolcu kapaliyken veya calisamadiginda."""
    running = {}
    with lanes.pool() as ex:
        while queue.left:
            lanes.refresh()
            while len(running) < lanes.tests:
                job = queue.take()
                if not job:
                    break
                running[ex.submit(lanes.on, job[1])] = job[0]
            finished = wait(running, timeout=restarts.poll(), return_when=FIRST_COMPLETED).done
            for key in reversed(restarts.take()):       # her biri basa eklenir: toplu istek kart sirasiyla islensin
                queue.restart(key)
            for fut in finished:
                queue.done(running.pop(fut), fut)
    queue.check_empty()
