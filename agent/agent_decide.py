"""Agent entrypoint. .env dosyasini okuyan TEK moduldur (plan.md S9-kural7).

Subkomutlar:
  --probe            WORKER_MODEL'de tool-calling desteğini dener, sonucu
                     output/agent/probe_result.json'a yazar.
  (Faz C'de eklenecek: --card, --tests, --discover)

Kullanım:
  python -X utf8 agent\\agent_decide.py --probe
"""
import argparse
import json
import os
import queue
import sys
import threading
import time

import requests

import live

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ENV_KEYS = {p + k for p in ("WORKER_", "BLOCK_", "FINAL_") for k in (
    "BASE_URL", "API_KEY", "MODEL", "TIMEOUT", "THINKING_STYLE", "SSL_VERIFY")} | {
    "TIMEOUT_GROWTH", "WORKER_MAX_TOKENS", "WORKER_MAX_RETRIES", "WORKER_STREAM", "TEST_WORKERS", "BLOCK_WORKERS",
    "ANALYST_CARD_CONTEXT_TOKENS", "AGENT_INPUT_TOKENS", "AGENT_OUTPUT_TOKENS",
    "SYNTHESIS_OUTPUT_TOKENS", "DEVICE_STATE", "NEIGHBOR_TESTS"}


# 1: sertifikayi dogrula, 0: dogrulama yapma (guvenilen ic ag), yol: sirket CA dosyasi
SSL_DEFAULT = "0"


def load_env(path=None):
    env_path = path or os.path.join(PROJECT_ROOT, ".env")
    cfg = {}
    if os.path.exists(env_path) or not os.environ.get("WORKER_BASE_URL"):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    # Arayuz ayarlari ortam degiskeniyle verir (anahtar diske yazilmaz); dosyadan onceliklidir.
    cfg.update({k: v for k, v in os.environ.items() if k in ENV_KEYS})
    out = {
        "base_url": cfg["WORKER_BASE_URL"].rstrip("/"),
        "api_key": cfg["WORKER_API_KEY"],
        "model": cfg["WORKER_MODEL"],
        "max_tokens": int(cfg.get("WORKER_MAX_TOKENS", 8192)),
        "timeout": float(cfg.get("WORKER_TIMEOUT", 900)),
        "max_retries": int(cfg.get("WORKER_MAX_RETRIES", 3)),
        # template: vLLM/SGLang chat_template_kwargs; api: DeepSeek bulut API'si
        "thinking_style": cfg.get("WORKER_THINKING_STYLE", "template"),
        "test_workers": int(cfg.get("TEST_WORKERS") or 6),
        # token; 0 = kart ozetini analiste verme
        "card_context": int(cfg.get("ANALYST_CARD_CONTEXT_TOKENS", 2000)),
        # 0 = sinir yok, bilgi cikarilmaz; >0 = girdi bu token sinirina kisaltilir
        "input_tokens": int(cfg.get("AGENT_INPUT_TOKENS", 0)),
        # cevap + dusunme ust siniri (token)
        "synthesis_tokens": int(cfg.get("SYNTHESIS_OUTPUT_TOKENS", 64000)),
        "output_tokens": int(cfg.get("AGENT_OUTPUT_TOKENS", 100000)),
        # cevabi parca parca al: canli durum icin gerekir, uzun cevap ara sunucuda kesilmez
        "stream": cfg.get("WORKER_STREAM", "1") != "0",
        "ssl": cfg.get("WORKER_SSL_VERIFY") or SSL_DEFAULT,
        # baglam bilgileri; 0 = ajanlara verme
        "device_state": cfg.get("DEVICE_STATE", "1") != "0",
        "neighbors": cfg.get("NEIGHBOR_TESTS", "1") != "0",
        "block_workers": int(cfg.get("BLOCK_WORKERS") or 6),
        # zaman asiminda bir sonraki deneme bu kat uzun bekler: 15, 30, 60, 120 dk
        "timeout_growth": float(cfg.get("TIMEOUT_GROWTH") or 2),
        "roles": {},
    }
    for role, prefix, timeout in (("block", "BLOCK_", 14400), ("final", "FINAL_", None)):
        r = {name: cfg[prefix + key] for name, key in (
            ("base_url", "BASE_URL"), ("model", "MODEL"), ("api_key", "API_KEY"),
            ("thinking_style", "THINKING_STYLE"), ("ssl", "SSL_VERIFY")) if cfg.get(prefix + key)}
        if "base_url" in r:
            r["base_url"] = r["base_url"].rstrip("/")
            if r["base_url"] != out["base_url"]:
                r.setdefault("api_key", "")     # ana anahtar baska sunucuya gonderilmez
        t = cfg.get(prefix + "TIMEOUT") or timeout
        if t:
            r["timeout"] = float(t)
        if role == "block":
            r["timeout_growth"] = 1     # sabit sure (4 saat)
        out["roles"][role] = r
    return out


def role_cfg(cfg, role):
    """Katmana ozel model/zaman asimi (block, final); verilmeyen alan ana modelden gelir."""
    return dict(cfg or {}, **((cfg or {}).get("roles") or {}).get(role, {}))


def thinking_params(cfg, on):
    """Dusunme modunu her cagride acikca gonderir; sunucu varsayilanina guvenilmez.

    Sablonlar farkli ad kullanir (DeepSeek-V3.1: thinking, Qwen3/DeepSeek-V4:
    enable_thinking); bilinmeyen sablon degiskeni etkisizdir.
    """
    if (cfg or {}).get("thinking_style") == "api":
        return {"thinking": {"type": "enabled" if on else "disabled"}}
    return {"chat_template_kwargs": {"thinking": bool(on), "enable_thinking": bool(on)}}


def reasoning_of(msg):
    return (msg or {}).get("reasoning") or (msg or {}).get("reasoning_content") or ""


def api_url(cfg, path):
    base = cfg["base_url"].rstrip("/")
    return (base if base.endswith("/v1") else base + "/v1") + path


def ssl_verify(cfg):
    mode = str(cfg.get("ssl") or SSL_DEFAULT)
    if mode == "0":
        requests.packages.urllib3.disable_warnings()      # her cagrida ayni uyari yazilmasin
        return False
    if mode != "1":
        return mode
    try:      # varsa Windows sertifika deposu: sirket ici sertifikalar genelde oradadir
        import truststore
        truststore.inject_into_ssl()
    except ImportError:
        pass
    return True


def redact(cfg, text):
    """Sunucu hata metninde anahtari geri yazabilir; loga ve ekrana gitmez."""
    key = (cfg or {}).get("api_key")
    return str(text).replace(key, "***") if key else str(text)


_NO_STREAM = {}      # (adres, model) -> akisin bozuk ciktigi istek sayisi; 3 olunca akis kapanir


def _is_timeout(e):
    return isinstance(e, requests.Timeout) or "timed out" in str(e).lower()


class _Request:
    """Istegi ayri is parcaciginda yurutur; bekleyen taraf sokete bagli kalmadan vazgecebilir.

    Soketin kendi zaman asimi yetmez: ara sunucunun gonderdigi her bayt onu sifirlar."""

    def __init__(self, work):
        self._items, self._resp, self._dropped = queue.Queue(), None, False
        threading.Thread(target=self._run, args=(work,), daemon=True, name="istek").start()

    def _run(self, work):
        try:
            for item in work(self):
                if self._dropped:
                    return
                self._items.put((item, None))
            self._items.put((None, None))
        except Exception as e:
            self._items.put((None, e))
        finally:
            if self._resp is not None:
                self._resp.close()

    def opened(self, resp):
        self._resp = resp

    def get(self, wait):
        """Siradaki parca; is bittiyse None. Sure dolarsa queue.Empty."""
        item, error = self._items.get(timeout=max(0, wait))
        if error is not None:
            raise error
        return item

    def drop(self):
        """Baglantiyi birakir. close() burada cagrilmaz: okuyan is parcacigini bekleyip kilitlenir."""
        self._dropped = True
        try:
            self._resp.raw.shutdown()
        except Exception:     # cevap gelmedi, bitti ya da eski urllib3: okuyan kendisi kapatir
            pass


def _lines(resp):
    """Akistan gelen satirlar, geldikleri anda."""
    if getattr(resp.raw, "chunked", False):
        yield from resp.iter_lines()
        return
    line = bytearray()      # chunked degilse buyuk okuma, tampon dolana kadar gelen satiri bekletir
    for c in resp.iter_content(1):
        if c == b"\n":
            yield bytes(line).rstrip(b"\r")
            line.clear()
        else:
            line += c
    if line:
        yield bytes(line)


def _has_news(part, tokens):
    """Parca modelin ilerledigini gosteriyor mu? Ici bos parca gostermez."""
    for ch in part.get("choices") or []:
        d = ch.get("delta") or {}
        if ch.get("finish_reason") or any(v for k, v in d.items() if k not in ("role", "tool_calls")):
            return True
        for tc in d.get("tool_calls") or []:
            if any((tc.get("function") or {}).values()):
                return True
    return ((part.get("usage") or {}).get("completion_tokens") or 0) > tokens


def _read_stream(req, limit):
    """SSE parcalarini tek bir chat.completion cevabinda birlestirir.

    Sure siniri modelin ilerlemedigi suredir: yazmaya devam eden cevap kesilmez; "bagli kal"
    satirlari ve ici bos parcalar sureyi uzatmaz. Ilk parca, istegin siradan ciktigini gosterir."""
    text, think, args, think_key, calls, finish, usage = "", "", "", "reasoning_content", {}, None, None
    done, started, tokens, idle, seen = False, False, 0, 0, time.monotonic()
    while True:
        try:
            raw = req.get(seen + limit - time.monotonic())
        except queue.Empty:
            raise requests.Timeout("model %d sn boyunca yeni metin gondermedi; bu surede %d bos "
                                   "satir veya parca geldi" % (limit, idle)) from None
        if raw is None:
            break
        if not raw.startswith(b"data:"):
            idle += 1
            continue
        raw = raw[5:].strip()
        if raw == b"[DONE]":
            done = True
            break
        part = json.loads(raw)
        if part.get("error"):
            raise RuntimeError("sunucu akista hata bildirdi: %s" % str(part["error"])[:300])
        if not started or _has_news(part, tokens):
            started, idle, seen = True, 0, time.monotonic()
        else:
            idle += 1
        usage = part.get("usage") or usage
        tokens = (usage or {}).get("completion_tokens") or tokens
        for ch in (part.get("choices") or [])[:1]:
            d = ch.get("delta") or {}
            finish = ch.get("finish_reason") or finish
            for k in ("reasoning", "reasoning_content"):
                if d.get(k):
                    think, think_key = think + d[k], k
                    break
            text += d.get("content") or ""
            for tc in d.get("tool_calls") or []:
                fn = tc.get("function") or {}
                c = calls.setdefault(tc.get("index", 0), {
                    "id": None, "type": "function", "function": {"name": "", "arguments": ""}})
                c["id"] = tc.get("id") or c["id"]
                c["function"]["name"] = fn.get("name") or c["function"]["name"]
                c["function"]["arguments"] += fn.get("arguments") or ""
            args = "".join(c["function"]["arguments"] for c in calls.values())
            live.progress(len(text) + len(args), len(think), args or text or think,
                          not (text or args))
    if text or args or think:
        live.progress(len(text) + len(args), len(think), args or text or think,
                      not (text or args), last=True)
    if not done and not finish:
        raise requests.ConnectionError("cevap yarida kesildi")
    msg = {"role": "assistant", "content": text}
    if think:
        msg[think_key] = think
    if calls:
        msg["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage}


def _tools_broken(data):
    """Bazi sunucular arac cagrisini akista bozar; o istek akissiz tekrarlanir."""
    ch = data["choices"][0]
    calls = ch["message"].get("tool_calls") or []
    if not calls:
        return ch.get("finish_reason") == "tool_calls" or "tool▁call" in ch["message"]["content"]
    for c in calls:
        try:
            json.loads(c["function"]["arguments"] or "{}")
        except ValueError:
            return ch.get("finish_reason") != "length"
        if not c["function"]["name"]:
            return True
    return False


def _post(cfg, payload, limit, stream):
    if stream:
        payload = dict(payload, stream=True, stream_options={"include_usage": True})
    kwargs = {"json": payload, "headers": {"Authorization": "Bearer " + cfg["api_key"]},
              "timeout": limit, "verify": ssl_verify(cfg), "stream": True}

    def work(req):
        """Once akis olup olmadigini, sonra satirlari (akis) ya da cevabin tamamini verir."""
        resp = requests.post(api_url(cfg, "/chat/completions"), **kwargs)
        req.opened(resp)
        if resp.status_code in (408, 429) or resp.status_code >= 500:
            raise RuntimeError("HTTP %s: %s" % (resp.status_code, resp.text[:300]))
        if resp.status_code >= 400:   # hatali istek yeniden denemekle duzelmez
            raise ValueError("API istegi reddetti, HTTP %s: %s" % (
                resp.status_code, resp.text[:300]))
        sse = stream and "event-stream" in resp.headers.get("Content-Type", "")
        if not sse:
            yield False, resp.json()
            return
        yield True, None
        yield from _lines(resp)

    req = _Request(work)
    try:
        sse, data = req.get(limit)
        return _read_stream(req, limit) if sse else data
    except queue.Empty:
        raise requests.Timeout("model %d sn icinde cevap vermedi" % limit) from None
    finally:
        req.drop()


def _timed_post(cfg, payload, limit, stream, attempt):
    """Istegi yapar ve suresini kaydeder (icerik yazilmaz); sinirlar bu veriyle ayarlanir."""
    t0, status, usage = time.time(), "hata", {}
    try:
        data = _post(cfg, payload, limit, stream)
        status, usage = "tamam", data.get("usage") or {}
        return data
    except Exception as e:
        status = "zaman_asimi" if _is_timeout(e) else "hata"
        raise
    finally:
        live.record_call(model=cfg["model"], attempt=attempt, limit_s=limit, status=status,
                         seconds=round(time.time() - t0, 1), stream=stream,
                         tokens_in=usage.get("prompt_tokens"),
                         tokens_out=usage.get("completion_tokens"))


def chat(cfg, messages, max_tokens=None, temperature=0.0, extra=None, timeout=None):
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "max_tokens": max_tokens or cfg["max_tokens"],
        "temperature": temperature,
    }
    if extra:
        payload.update(extra)
    limit, server = timeout or cfg["timeout"], (cfg["base_url"], cfg["model"])
    stream = bool(cfg.get("stream")) and _NO_STREAM.get(server, 0) < 3
    last, timeouts = None, 0
    for attempt in range(1, cfg["max_retries"] + 2):
        try:
            if stream:
                bad = 1
                try:
                    data = _timed_post(cfg, payload, limit, True, attempt)
                    if not _tools_broken(data):
                        return data
                except ValueError as e:
                    if isinstance(e, requests.RequestException):
                        raise
                    bad = 3      # akis reddedildi; akissiz da olmuyorsa asil hata yukselir
                stream = False
                live.step("no_stream")
                data = _timed_post(cfg, payload, limit, False, attempt)
                _NO_STREAM[server] = _NO_STREAM.get(server, 0) + bad
                return data
            return _timed_post(cfg, payload, limit, False, attempt)
        except ValueError as e:
            if not isinstance(e, requests.RequestException):
                raise ValueError(redact(cfg, e)) from None
            last = e
        except (requests.RequestException, RuntimeError) as e:
            last = e
        late = _is_timeout(last)
        if late:
            timeouts += 1
            growth = 1 if timeout else cfg.get("timeout_growth", 1)
            if growth <= 1 and timeouts > 1:    # sabit sureli uzun istek en cok bir kez yinelenir
                break
            limit *= growth
        if attempt <= cfg["max_retries"]:
            live.step("retry", attempt=attempt + 1, late=late, limit=limit,
                      error=redact(cfg, last)[:200])
            time.sleep(min(30, 2 * attempt))
    raise RuntimeError("API hatasi (tum denemeler): %s" % redact(cfg, last))


def list_models(cfg, timeout=15):
    """Sunucudaki model adlari (OpenAI uyumlu /v1/models)."""
    try:
        r = requests.get(api_url(cfg, "/models"), timeout=timeout, verify=ssl_verify(cfg),
                         headers={"Authorization": "Bearer " + cfg["api_key"]})
        if r.status_code >= 400:
            raise RuntimeError("HTTP %s: %s" % (r.status_code, r.text[:200]))
        return sorted(m["id"] for m in r.json().get("data") or [] if m.get("id"))
    except (requests.RequestException, RuntimeError, ValueError) as e:
        raise RuntimeError(redact(cfg, e)) from None


CALC_TOOL = {
    "type": "function",
    "function": {
        "name": "calculator",
        "description": "Evaluate a simple arithmetic expression and return the numeric result.",
        "parameters": {
            "type": "object",
            "properties": {"expression": {"type": "string", "description": "e.g. '2+2'"}},
            "required": ["expression"],
        },
    },
}


def probe(cfg):
    result = {"probe_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "model": cfg["model"], "base_url": cfg["base_url"],
              "auto": None, "forced": None, "conclusion": None, "notes": []}
    msgs = [{"role": "user", "content": "What is 27 plus 15? Answer via the calculator tool only."}]

    def run(mode):
        extra = {"tools": [CALC_TOOL]}
        if mode == "forced":
            extra["tool_choice"] = {"type": "function", "function": {"name": "calculator"}}
        t0 = time.time()
        data = chat(cfg, msgs, max_tokens=256, extra=extra, timeout=180)
        ch = data.get("choices", [{}])[0]
        msg = ch.get("message", {}) or {}
        tc = msg.get("tool_calls")
        return {
            "ok": True,
            "elapsed_s": round(time.time() - t0, 1),
            "finish_reason": ch.get("finish_reason"),
            "has_tool_calls": bool(tc),
            "tool_calls": tc or [],
            "content_head": (msg.get("content") or "")[:200],
            "message_fields": sorted(msg.keys()),
        }

    for mode in ("auto", "forced"):
        try:
            result[mode] = run(mode)
        except Exception as e:
            result[mode] = {"ok": False, "error": str(e)[:300]}

    result["thinking"] = {}
    for on in (True, False):
        try:
            data = chat(cfg, [{"role": "user", "content": "17*23 kac eder? Yalniz sayiyi yaz."}],
                        max_tokens=2048, extra=thinking_params(cfg, on), timeout=180)
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            result["thinking"]["acik" if on else "kapali"] = bool(
                reasoning_of(msg) or "<think>" in (msg.get("content") or ""))
        except Exception as e:
            result["thinking"]["hata"] = str(e)[:300]
    th = result["thinking"]
    result["thinking_ok"] = th.get("acik") is True and th.get("kapali") is False
    if not result["thinking_ok"]:
        result["notes"].append("dusunme ayari beklendigi gibi islemiyor (acik->%s, kapali->%s); "
                               "WORKER_THINKING_STYLE veya sunucunun reasoning parser ayarini "
                               "kontrol edin" % (th.get("acik"), th.get("kapali")))

    auto_ok = bool(result["auto"] and result["auto"].get("has_tool_calls"))
    forced_ok = bool(result["forced"] and result["forced"].get("has_tool_calls"))
    if forced_ok and auto_ok:
        result["conclusion"] = "TOOL_CALLING_FULL: hem auto hem forced calisiyor"
    elif forced_ok:
        result["conclusion"] = "TOOL_CALLING_FORCED_ONLY: runner tool_choice=required/belirli kullanmali"
    else:
        result["conclusion"] = "NO_TOOL_CALLING: JSON-karar-protokolu fallback devrede"
    if any(r and "reasoning" in (r.get("message_fields") or []) for r in (result["auto"], result["forced"])):
        result["notes"].append("reasoning alani donuyor; chat_template_kwargs enable_thinking=False denenmeli")
    return result


def main():
    ap = argparse.ArgumentParser(description="Agentic Test Analiz - runner girisi")
    ap.add_argument("--probe", action="store_true", help="tool-calling destegi testi")
    ap.add_argument("--env", default=None, help="alternatif .env yolu")
    args = ap.parse_args()
    cfg = load_env(args.env)

    if args.probe:
        out_dir = os.path.join(PROJECT_ROOT, "output", "agent")
        os.makedirs(out_dir, exist_ok=True)
        res = probe(cfg)
        path = os.path.join(out_dir, "probe_result.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print(json.dumps({"conclusion": res["conclusion"], "thinking_ok": res["thinking_ok"],
                          "notes": res["notes"],
                          "auto": bool(res["auto"] and res["auto"].get("ok")),
                          "forced": bool(res["forced"] and res["forced"].get("ok")),
                          "saved": path}, ensure_ascii=False))
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
