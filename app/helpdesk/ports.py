"""Portas: o que as features precisam do mundo externo, sem saber quem atende."""

from collections.abc import Iterator
from typing import Protocol


class LLMGateway(Protocol):
    """Capacidade de IA pedida por nome lógico.

    Quem decide o provider e o modelo físico por trás de cada capacidade é o AI Gateway,
    por configuração. As features não conhecem SDK, formato de API, modelo nem credencial.
    """

    def complete(self, capability: str, prompt: str) -> str:
        """Devolve o texto gerado pela capacidade `capability` para `prompt`.

        Levanta GatewayError quando o gateway não consegue atender (cadeia de fallback
        esgotada, timeout, orçamento ou limite de requisições).
        """
        ...

    def stream(self, capability: str, prompt: str) -> Iterator[str]:
        """Devolve os trechos do texto à medida que o modelo os gera.

        Levanta GatewayError ao pedir o primeiro trecho, se o gateway não conseguir
        começar, ou no meio da iteração, se a geração for interrompida.
        """
        ...


class GatewayError(Exception):
    """A capacidade pedida não pôde ser atendida pelo gateway."""
