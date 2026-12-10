import json

from anthropic import Anthropic
from openai import OpenAI

from . import config
from .ports import LLMGateway

openai_client = OpenAI(api_key=config.OPENAI_API_KEY, base_url=config.OPENAI_BASE_URL)
anthropic_client = Anthropic(api_key=config.ANTHROPIC_API_KEY, base_url=config.ANTHROPIC_BASE_URL)


def call_openai(model: str, task: str, content: str) -> str:
    response = openai_client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
    )
    return response.choices[0].message.content


def call_anthropic(model: str, task: str, content: str) -> str:
    response = anthropic_client.messages.create(
        model=model,
        max_tokens=config.MAX_OUTPUT_TOKENS,
        messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
    )
    return response.content[0].text


def parse_json(text: str) -> dict:
    return json.loads(text)


class GatewayLLM(LLMGateway):
    """Único ponto da aplicação que chama o AI Gateway (API compatível com OpenAI)."""

    def __init__(self, base_url: str, api_key: str, timeout: float, max_tokens: int):
        # Retry e fallback ficam no gateway; aqui não há retry, para as tentativas não se multiplicarem.
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=0)
        self._max_tokens = max_tokens

    def complete(self, capability: str, prompt: str) -> str:
        response = self._client.chat.completions.create(
            model=capability,
            max_tokens=self._max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.choices[0].message.content
