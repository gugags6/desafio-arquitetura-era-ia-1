"""Adaptador do AI Gateway: o único componente da aplicação que chama um modelo.

Fala com o gateway pela API compatível com OpenAI, pedindo capacidades lógicas com a
chave do próprio gateway. Provider, modelo físico e credenciais dos providers ficam na
configuração do gateway (gateway/config.yaml).
"""

from openai import OpenAI

from .ports import LLMGateway


class GatewayLLM(LLMGateway):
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
