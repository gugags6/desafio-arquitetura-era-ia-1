"""Portas: o que as features precisam do mundo externo, sem saber quem atende."""

from typing import Protocol


class LLMGateway(Protocol):
    """Capacidade de IA pedida por nome lógico.

    Quem decide o provider e o modelo físico por trás de cada capacidade é o AI Gateway,
    por configuração. As features não conhecem SDK, formato de API, modelo nem credencial.
    """

    def complete(self, capability: str, prompt: str) -> str:
        """Devolve o texto gerado pela capacidade `capability` para `prompt`."""
        ...
