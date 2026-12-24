"""Groq через OpenAI-совместимый API."""

from openai import AsyncOpenAI


class LLMUnavailable(Exception):
    pass


class GroqLLM:
    def __init__(self, api_key: str, base_url: str, model: str):
        self.model = model
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=20, max_retries=2) if api_key else None

    @property
    def configured(self) -> bool:
        return self.client is not None

    async def complete(self, system: str, history: list[dict], max_tokens: int) -> str:
        if not self.client:
            raise LLMUnavailable("не задан LLM_API_KEY")
        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, *history],
                temperature=0.3,
                max_completion_tokens=max_tokens,
                reasoning_effort="low",
                extra_body={"include_reasoning": False},
            )
            choice = response.choices[0]
            text = (choice.message.content or "").strip()
        except Exception as error:  # сеть, лимиты, неверный ответ: всё ведёт к передаче владельцу
            raise LLMUnavailable(type(error).__name__) from error
        if not text or choice.finish_reason == "length":
            raise LLMUnavailable("пустой или обрезанный ответ")
        return text
