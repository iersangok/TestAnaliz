import json
import os
import re
from dataclasses import dataclass, field


@dataclass
class WorkerOutput:
    worker: str
    group_id: int
    data: object
    raw: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str
    elapsed: float
    attempts: int
    extra: dict = field(default_factory=dict)


def render_template(text: str, variables: dict) -> str:
    for k, v in variables.items():
        if not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False, indent=1)
        text = text.replace("{" + k + "}", v)
    return text


def extract_json(text: str):
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", t, re.S)
    if m:
        t = m.group(1)
    else:
        start = t.find("{")
        end = t.rfind("}")
        if start != -1 and end > start:
            t = t[start:end + 1]
    return json.loads(t)


class BaseWorker:
    name = "base"
    json_output = True
    max_tokens = None
    extra = None

    SYSTEM_PROMPT = (
        "Sen deneyimli bir elektronik test standı ve arıza analizi mühendisisin. "
        "Sadece verilen verilere dayan, veride olmayan şeyi uydurma. "
        "Düşünce sürecini çok kısa tut ve cevabını istenen formatta ver."
    )

    def __init__(self, api, prompts_dir: str):
        self.api = api
        self.prompts_dir = prompts_dir

    def prompt_path(self) -> str:
        return os.path.join(self.prompts_dir, f"{self.name}.txt")

    def load_prompt(self) -> str:
        with open(self.prompt_path(), "r", encoding="utf-8") as f:
            return f.read()

    def build_variables(self, ctx: dict) -> dict:
        raise NotImplementedError

    def parse_output(self, content: str, ctx: dict):
        if not self.json_output:
            return content.strip()
        return extract_json(content)

    def run(self, ctx: dict, **kwargs) -> WorkerOutput:
        variables = self.build_variables(ctx, **kwargs)
        prompt = render_template(self.load_prompt(), variables)
        messages = [
            {"role": "system", "content": self.SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        data = None
        res = None
        total_attempts = 0
        last_err = None
        for _ in range(3):
            res = self.api.chat(messages, max_tokens=self.max_tokens, extra=self.extra)
            total_attempts += res.attempts
            try:
                data = self.parse_output(res.content, ctx)
                break
            except Exception as e:
                last_err = e
                messages[-1]["content"] = (
                    prompt
                    + "\n\n[PARS HATASI] Yukaridaki cevabin parse edilemedi: %s\n"
                    "Tekrar dene; SADECE gecersiz/ek metin ictermeyen, tek gecerli JSON nesnesi yaz." % str(e)[:150]
                )
        if data is None:
            raise last_err
        return WorkerOutput(
            worker=self.name,
            group_id=ctx.get("test_grubu"),
            data=data,
            raw=res.content,
            prompt_tokens=res.prompt_tokens,
            completion_tokens=res.completion_tokens,
            finish_reason=res.finish_reason,
            elapsed=res.elapsed,
            attempts=total_attempts,
            extra={"reasoning_len": len(res.reasoning)},
        )
