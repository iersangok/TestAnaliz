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
import sys
import time

import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path=None):
    env_path = path or os.path.join(PROJECT_ROOT, ".env")
    cfg = {}
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return {
        "base_url": cfg["WORKER_BASE_URL"].rstrip("/"),
        "api_key": cfg["WORKER_API_KEY"],
        "model": cfg["WORKER_MODEL"],
        "max_tokens": int(cfg.get("WORKER_MAX_TOKENS", 8192)),
        "timeout": float(cfg.get("WORKER_TIMEOUT", 900)),
        "max_retries": int(cfg.get("WORKER_MAX_RETRIES", 3)),
        # template: vLLM/SGLang chat_template_kwargs; api: DeepSeek bulut API'si
        "thinking_style": cfg.get("WORKER_THINKING_STYLE", "template"),
        "test_workers": int(cfg.get("TEST_WORKERS", 4)),
        # token; 0 = kart ozetini analiste verme
        "card_context": int(cfg.get("ANALYST_CARD_CONTEXT_TOKENS", 2000)),
        # 0 = sinir yok, bilgi cikarilmaz; >0 = girdi bu token sinirina kisaltilir
        "input_tokens": int(cfg.get("AGENT_INPUT_TOKENS", 0)),
        # cevap + dusunme ust siniri (token)
        "synthesis_tokens": int(cfg.get("SYNTHESIS_OUTPUT_TOKENS", 32000)),
        "output_tokens": int(cfg.get("AGENT_OUTPUT_TOKENS", 100000)),
    }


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


def chat(cfg, messages, max_tokens=None, temperature=0.0, extra=None, timeout=None):
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "max_tokens": max_tokens or cfg["max_tokens"],
        "temperature": temperature,
    }
    if extra:
        payload.update(extra)
    base = cfg["base_url"]
    url = (base + "/chat/completions") if base.endswith("/v1") else (base + "/v1/chat/completions")
    headers = {"Authorization": "Bearer " + cfg["api_key"]}
    last = None
    for attempt in range(1, cfg["max_retries"] + 2):
        try:
            resp = requests.post(url, json=payload, headers=headers,
                                 timeout=timeout or cfg["timeout"])
            if resp.status_code in (408, 429) or resp.status_code >= 500:
                raise RuntimeError("HTTP %s: %s" % (resp.status_code, resp.text[:300]))
            if resp.status_code >= 400:   # hatali istek yeniden denemekle duzelmez
                raise ValueError("API istegi reddetti, HTTP %s: %s" % (
                    resp.status_code, resp.text[:300]))
            return resp.json()
        except (requests.RequestException, RuntimeError) as e:
            last = e
            if attempt <= cfg["max_retries"]:
                time.sleep(min(30, 2 * attempt))
    raise RuntimeError("API hatasi (tum denemeler): %s" % last)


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
