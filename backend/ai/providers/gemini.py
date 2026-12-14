"""Google Gemini provider adapter."""
from typing import AsyncIterator

import google.generativeai as genai

from backend.ai.base import BaseAIProvider, ChatMessage, ChatResponse
from backend.core.config.settings import settings

_EMBEDDING_TASK_TYPES = {"document": "retrieval_document", "query": "retrieval_query"}

# Used only when GEMINI_MODEL is blank. Google retires model versions (gemini-2.0-flash
# and the 1.5 family now return 404), so the configured name is always passed through
# unchanged rather than rewritten to a hardcoded older model. Before raising the default
# to a newer generation, check the reranker (max_tokens=256): gemini-3.5-flash spends that
# budget on thinking and returns truncated JSON.
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


class GeminiProvider(BaseAIProvider):
    provider_name = "gemini"

    def __init__(self):
        genai.configure(api_key=settings.gemini_api_key)
        self._model_name = self._resolve_model_name(settings.gemini_model)

    @staticmethod
    def _resolve_model_name(configured_name: str | None) -> str:
        normalized = (configured_name or "").strip().removeprefix("models/")
        return normalized or DEFAULT_GEMINI_MODEL

    def _prepare(self, messages: list[ChatMessage]) -> tuple[genai.GenerativeModel, list[dict]]:
        """Send system messages as Gemini's system instruction and the rest as turns."""
        system = "\n\n".join(m.content for m in messages if m.role == "system") or None
        turns = [
            {"role": "user" if m.role == "user" else "model", "parts": [m.content]}
            for m in messages
            if m.role != "system"
        ]
        if not turns:
            turns, system = [{"role": "user", "parts": [system or ""]}], None
        return genai.GenerativeModel(self._model_name, system_instruction=system), turns

    async def chat(
        self, messages: list[ChatMessage], temperature: float = 0.7, max_tokens: int = 2048, **kwargs
    ) -> ChatResponse:
        model, turns = self._prepare(messages)
        response = await model.generate_content_async(
            turns,
            generation_config=genai.GenerationConfig(
                temperature=temperature, max_output_tokens=max_tokens
            ),
        )
        return ChatResponse(
            content=response.text,
            model=self._model_name,
            provider=self.provider_name,
        )

    async def stream_chat(
        self, messages: list[ChatMessage], temperature: float = 0.7, max_tokens: int = 2048, **kwargs
    ) -> AsyncIterator[str]:
        model, turns = self._prepare(messages)
        response = await model.generate_content_async(
            turns,
            generation_config=genai.GenerationConfig(
                temperature=temperature, max_output_tokens=max_tokens
            ),
            stream=True,
        )
        async for chunk in response:
            if chunk.text:
                yield chunk.text

    async def embed(self, texts: list[str], input_type: str | None = None) -> list[list[float]]:
        if not texts:
            return []
        # The SDK sends a list as batched requests (up to 100 texts per call).
        result = await genai.embed_content_async(
            model=settings.gemini_embedding_model,
            content=list(texts),
            task_type=_EMBEDDING_TASK_TYPES.get(input_type or ""),
            output_dimensionality=settings.embedding_dimension,
        )
        return result["embedding"]
