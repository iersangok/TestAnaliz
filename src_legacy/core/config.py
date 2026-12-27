import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass
class Config:
    api_base: str
    api_key: str
    model: str
    timeout: int
    max_retries: int
    batch_size: int
    max_tokens: int
    max_tokens_per_request: int
    max_workers: int
    start_workers: int
    success_threshold: float
    temperature: float
    context_budget: int
    pg_host: str
    pg_port: int
    pg_db: str
    pg_user: str
    pg_password: str


def load_config(project_root: str) -> Config:
    env_path = os.path.join(project_root, ".env")
    load_dotenv(env_path)

    def get(name, default=None, cast=str):
        v = os.getenv(name, default)
        if v is None:
            return default
        return cast(v)

    base = get("QWEN_API_BASE", "")
    max_workers = get("QWEN_MAX_WORKERS", 5, int)
    return Config(
        api_base=base,
        api_key=get("QWEN_API_KEY", ""),
        model=get("QWEN_MODEL", ""),
        timeout=get("QWEN_TIMEOUT", 900, int),
        max_retries=get("QWEN_MAX_RETRIES", 5, int),
        batch_size=get("QWEN_BATCH_SIZE", 10, int),
        max_tokens=get("QWEN_MAX_TOKENS", 100000, int),
        max_tokens_per_request=get("QWEN_MAX_TOKENS_PER_REQUEST", 256000, int),
        max_workers=max_workers,
        start_workers=get("QWEN_START_WORKERS", max(1, max_workers // 3), int),
        success_threshold=get("QWEN_SUCCESS_THRESHOLD", 0.8, float),
        temperature=0.1,
        context_budget=int(get("QWEN_MAX_TOKENS_PER_REQUEST", 256000, int) * 0.75),
        pg_host=get("PG_HOST", "") or "",
        pg_port=get("PG_PORT", 5432, int),
        pg_db=get("PG_DB", "") or "",
        pg_user=get("PG_USER", "") or "",
        pg_password=get("PG_PASSWORD", "") or "",
    )
