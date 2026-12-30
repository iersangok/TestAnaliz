# -*- coding: utf-8 -*-
"""Kosu surerken "Yeniden baslat": arayuz istegi dosya olarak birakir, motor alir.

Kosu klasorundeki `restart/<ic anahtar>` dosyasi bir istektir. Klasor yoksa kosu artik istek almaz:
motor bitmeden once bos klasoru siler, dolu klasor silinemedigi icin son anda gelen istek kaybolmaz.
Test o sirada isleniyorsa surmekte olan gecis kesilir (live.abort).
`blok@<ic anahtar>`: icinde bu test olan blogun denetimi, `son@`: son kontrol. Testler yeniden analiz edilmez.
`verifier@<ic anahtar>`: testin suren verifier cagrisi; analistin metni ve tur sayisi korunur (agentic.ai_verify).
"""
import os
import threading
import time

import live

POLL_S = 1
BLOCK, FINAL, VERIFIER = 'blok@', 'son@', 'verifier@'


class Restarts:
    def __init__(self, folder=None):
        self.folder, self.cond = folder, threading.Condition()
        self.waiting, self.unaudited = [], []       # unaudited: henuz hicbir blokta olmayan yeni sonuclar
        self.blocks = []                    # denetimi yeniden istenen bloklar (iclerindeki bir test)
        self.final, self.finals = False, 0  # bekleyen son kontrol istegi; simdiye kadarki istek sayisi
        self.hot = set()                    # yeniden istenen bloklarin denetimi daha yuksek sicaklikla sorulur
        self.hot_final = False              # son kontrol icin ayni
        self.run = None                     # run(key): testi bastan analiz eder; yeni sonuc yazildiysa True
        self.active = bool(folder and os.path.isdir(folder))
        live.interrupts = self.active
        if self.active:
            threading.Thread(target=self._watch, daemon=True, name='yeniden').start()

    def _watch(self):
        while self.active:
            with self.cond:
                self._scan()
            time.sleep(POLL_S)

    def _scan(self):
        try:
            names = sorted(os.listdir(self.folder))
        except OSError:
            return
        for key in names:
            try:
                os.remove(os.path.join(self.folder, key))
            except OSError:
                continue
            self.add(key)

    def add(self, key):
        """Istegi siraya koyar; test veya son kontrol isleniyorsa keser. Blogu, denetim dongusu keser."""
        with self.cond:
            if key.startswith(BLOCK):
                key = key[len(BLOCK):]
                if key not in self.blocks:
                    self.blocks.append(key)
                return live.emit('restart_block', key=key)
            if key == FINAL:
                self.final, self.finals, self.hot_final = True, self.finals + 1, True
                return live.emit('restart_final', running=live.abort('son'))
            if key.startswith(VERIFIER):        # ayni kanalda hemen yeniden sorulur; bittiyse istek dusurulur
                return live.emit('restart_verifier', key=key[len(VERIFIER):], late=not live.abort(key))
            if key not in self.waiting:
                self.waiting.append(key)
            live.emit('restart', key=key, running=live.abort(key))

    def poll(self):
        """Is beklerken istege bakma araligi; istek kabul edilmiyorsa None (is bitene kadar bekle)."""
        return POLL_S if self.active else None

    def take(self):
        with self.cond:
            out, self.waiting = self.waiting, []
            return out

    def take_blocks(self):
        with self.cond:
            out, self.blocks = self.blocks, []
            self.hot.update(out)
            return out

    def close(self):
        """Bekleyen istek yoksa kapiyi kapatir. False: once yeni istekler islenmeli."""
        for _ in range(20):
            with self.cond:
                if self.active:
                    self._scan()
                if self.waiting or self.blocks or self.final:
                    return False
                if not self.active:
                    return True
                try:
                    os.rmdir(self.folder)
                    self.active = False
                    return True
                except OSError:         # tam bu anda istek geldi
                    pass
            time.sleep(.1)
        self.active = False
        return True
