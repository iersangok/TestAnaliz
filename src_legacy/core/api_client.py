import time
from dataclasses import dataclass, field

import requests


class ApiError(Exception):
    pass


@dataclass
class ApiResponse:
    content: str
    reasoning: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str
    elapsed: float
    attempts: int
    raw: dict = field(default=None, repr=False)


class QwenAPIClient:
    def __init__(self, config):
        self.config = config
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        })
        self.url = config.api_base.rstrip("/") + "/v1/chat/completions"

    def chat(self, messages, max_tokens=None, temperature=None, extra=None) -> ApiResponse:
        payload = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": max_tokens or self.config.max_tokens,
            "temperature": self.config.temperature if temperature is None else temperature,
        }
        if extra:
            payload.update(extra)
        attempts = 0
        last_err = None
        while attempts <= self.config.max_retries:
            attempts += 1
            start = time.time()
            try:
                resp = self.session.post(self.url, json=payload, timeout=self.config.timeout)
                elapsed = time.time() - start
                if resp.status_code in (408, 429) or resp.status_code >= 500:
                    raise ApiError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                resp.raise_for_status()
                data = resp.json()
                msg = data.get("choices", [{}])[0].get("message", {})
                usage = data.get("usage", {})
                finish = data.get("choices", [{}])[0].get("finish_reason", "")
                return ApiResponse(
                    content=msg.get("content") or "",
                    reasoning=msg.get("reasoning") or "",
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    finish_reason=finish,
                    elapsed=elapsed,
                    attempts=attempts,
                    raw=data,
                )
            except (requests.RequestException, ApiError, ValueError) as e:
                last_err = e
                if attempts <= self.config.max_retries:
                    wait = min(60, 2 * (2 ** (attempts - 1)))
                    time.sleep(wait)
                    continue
                raise ApiError(f"API hatasi (deneme {attempts}): {last_err}")
        raise ApiError(f"API hatasi: {last_err}")
