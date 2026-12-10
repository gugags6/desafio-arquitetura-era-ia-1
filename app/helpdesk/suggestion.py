from collections.abc import Iterator

from .ports import LLMGateway
from .schemas import TicketInput

CAPABILITY = "reply-suggestion"


def suggest(ticket: TicketInput, gateway: LLMGateway) -> Iterator[str]:
    """Trechos da sugestão de resposta, na ordem em que o modelo os gera."""
    return gateway.stream(CAPABILITY, f"TASK: suggest\n{ticket.text}")
