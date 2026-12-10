import json
import re

from .ports import LLMGateway
from .schemas import OrderData, TicketInput

CAPABILITY = "order-extraction"

ORDER_FORMAT = re.compile(r"^#\d{6}$")


class InvalidOrderNumber(Exception):
    """O modelo devolveu um número de pedido fora do formato #NNNNNN."""


def extract(ticket: TicketInput, gateway: LLMGateway) -> OrderData:
    text = gateway.complete(CAPABILITY, f"TASK: extract\n{ticket.text}")
    data = json.loads(text)
    order_number = data.get("order_number")
    if order_number is not None and not ORDER_FORMAT.match(order_number):
        raise InvalidOrderNumber("Número de pedido em formato inválido")
    return OrderData(ticket_id=ticket.ticket_id, order_number=order_number, product=data.get("product"))
