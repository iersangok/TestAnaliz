# -*- coding: utf-8 -*-
"""Kosu surerken "Yeniden baslat": arayuz istegi dosya olarak birakir, motor alir.

Kosu klasorundeki `restart/<ic anahtar>` dosyasi bir istektir. Klasor yoksa kosu artik istek almaz:
motor bitmeden once bos klasoru siler, dolu klasor silinemedigi icin son anda gelen istek kaybolmaz.
Test o sirada isleniyorsa surmekte olan gecis kesilir (live.abort).
"""
import os
import threading
import time

import live

POLL_S = 1


class Restarts:
    def __init__(self, folder=None):
        self.folder, self.cond = folder, threading.Condition()
        self.waiting, self.unaudited = [], []       # unaudited: henuz hicbir blokta olmayan yeni sonuclar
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
        """Istegi siraya koyar; test isleniyorsa keser."""
        with self.cond:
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

    def close(self):
        """Bekleyen istek yoksa kapiyi kapatir. False: once yeni istekler islenmeli."""
        for _ in range(20):
            with self.cond:
                if self.active:
                    self._scan()
                if self.waiting:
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
