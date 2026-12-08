"""Единая точка вызова LLM для CRM.

Путь по умолчанию — напрямую a6api (Anthropic-совместимый провайдер, но у него
есть и OpenAI-совместимый /v1/chat/completions). Раньше CRM ходила только в
LiteLLM, а тот был в другой docker-сети и из контейнера был недостижим —
вся ИИ-функциональность (Мира, досье) падала с 502.

Приоритет:
  1. A6API_KEY + A6_BASE_URL заданы → идём напрямую в a6api
  2. иначе → LiteLLM по LITELLM_URL (как было раньше)

Модель: LLM_MODEL, по умолчанию deepseek-v4-flash (дёшево и быстро).
Для задач посложнее можно задать DOSSIER_MODEL / MIRA_MODEL.
"""
import logging
import os

import httpx

logger = logging.getLogger("crm.llm")

A6_API_KEY = os.environ.get("A6_API_KEY", "").strip()
A6_BASE_URL = os.environ.get("A6_BASE_URL", "https://api.a6api.com").rstrip("/")
LITELLM_URL = os.environ.get("LITELLM_URL", "http://127.0.0.1:8080/chat/completions")
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "deepseek-v4-flash")

# Модель по умолчанию для всех задач: если в LiteLLM путь, имена другие
LEGACY_MODEL = os.environ.get("LEGACY_LITELLM_MODEL", "deepseek/deepseek-chat")


def use_direct() -> bool:
    """Прямой путь в a6api доступен, если есть ключ."""
    return bool(A6_API_KEY)


def model_for(env_name: str = "MIRA_MODEL") -> str:
    """Модель для конкретной задачи. Для LiteLLM-пути нужен другой id."""
    m = os.environ.get(env_name, "").strip()
    if m:
        return m
    return DEFAULT_MODEL if use_direct() else LEGACY_MODEL


async def chat(messages: list, model: str = None, max_tokens: int = 2048,
               temperature: float = None, tools: list = None,
               tool_choice: str = None, timeout: int = 120,
               no_reasoning: bool = False) -> dict:
    """Единый вызов LLM. Возвращает ответ в OpenAI-формате (choices[0].message).

    При недоступности прямого пути (таймаут/сеть) — откатывается на LiteLLM.

    no_reasoning=True отключает размышление модели: для структурированных задач
    (JSON-досье) это важно — иначе модель съедает весь max_tokens на рассуждения
    и не доходит до ответа (finish_reason='length').
    """
    model = model or model_for()
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        payload["temperature"] = temperature
    if tools:
        payload["tools"] = tools
        if tool_choice:
            payload["tool_choice"] = tool_choice
    if no_reasoning:
        payload["reasoning_effort"] = "none"
        payload["enable_thinking"] = False

    if use_direct():
        try:
            return await _post(
                f"{A6_BASE_URL}/v1/chat/completions",
                payload,
                headers={"Authorization": f"Bearer {A6_API_KEY}"},
                timeout=timeout,
            )
        except Exception as ex:
            logger.warning("LLM direct (a6api) failed: %s — fallback to LiteLLM", ex)

    # Fallback: LiteLLM (имена моделей там другие)
    fb = dict(payload)
    if fb["model"] == DEFAULT_MODEL:
        fb["model"] = LEGACY_MODEL
    return await _post(LITELLM_URL, fb, headers={}, timeout=timeout)


async def _post(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as http:
        resp = await http.post(url, json=payload, headers=headers)
        body = resp.json()
    if isinstance(body, dict) and body.get("error"):
        raise RuntimeError(f"LLM error: {str(body['error'])[:200]}")
    return body


def message_text(body: dict) -> str:
    """Достаём текст из ответа в OpenAI-формате."""
    try:
        return body["choices"][0]["message"]["content"] or ""
    except Exception:
        return ""


if __name__ == "__main__":
    import asyncio

    async def _t():
        print("direct:", use_direct(), "| model:", model_for())
        b = await chat([{"role": "user", "content": "Ответь одним словом: ок"}], max_tokens=20)
        print("reply:", message_text(b))

    asyncio.run(_t())
