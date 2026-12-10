"""Adaptador do AI Gateway: o único componente da aplicação que chama um modelo.

Fala com o gateway pela API compatível com OpenAI, pedindo capacidades lógicas com a
chave do próprio gateway. Provider, modelo físico e credenciais dos providers ficam na
configuração do gateway (gateway/config.yaml).
"""

from collections.abc import Iterator
from contextlib import contextmanager

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI

from .ports import GatewayError, LLMGateway


class GatewayLLM(LLMGateway):
    def __init__(self, base_url: str, api_key: str, timeout: float, max_tokens: int):
        # Retry e fallback ficam no gateway; aqui não há retry, para as tentativas não se multiplicarem.
        # `timeout` limita cada espera por bytes do gateway (a resposta inteira, ou cada trecho no streaming).
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=0)
        self._timeout = timeout
        self._max_tokens = max_tokens

    def complete(self, capability: str, prompt: str) -> str:
        with self._translated_errors(capability):
            response = self._client.chat.completions.create(**self._request(capability, prompt))
        return response.choices[0].message.content

    def stream(self, capability: str, prompt: str) -> Iterator[str]:
        with self._translated_errors(capability):
            response = self._client.chat.completions.create(**self._request(capability, prompt), stream=True)
            try:
                for chunk in response:
                    if chunk.choices and chunk.choices[0].delta.content:
                        yield chunk.choices[0].delta.content
            finally:
                response.close()  # cliente desistiu ou erro: libera a conexão com o gateway

    def _request(self, capability: str, prompt: str) -> dict:
        return {"model": capability, "max_tokens": self._max_tokens,
                "messages": [{"role": "user", "content": prompt}]}

    @contextmanager
    def _translated_errors(self, capability: str):
        try:
            yield
        except APITimeoutError as exc:
            raise GatewayError(f"{capability}: sem resposta do gateway em {self._timeout:g} s") from exc
        except APIStatusError as exc:
            raise GatewayError(f"{capability}: gateway respondeu {exc.status_code}") from exc
        except APIConnectionError as exc:
            raise GatewayError(f"{capability}: gateway inacessível") from exc
        except APIError as exc:  # erro enviado pelo gateway no meio do stream
            raise GatewayError(f"{capability}: geração interrompida") from exc
