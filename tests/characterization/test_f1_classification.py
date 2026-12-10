"""F1: POST /tickets/classification -> {ticket_id, category, priority}."""

import pytest

from helpers import INVALID_TICKET_INPUTS, assert_json, post, ticket

PATH = "/tickets/classification"


@pytest.mark.parametrize("ticket_id, category, priority", [
    ("TK-00042", "delivery", "high"),
    ("TK-00021", "payment", "medium"),
    ("TK-00142", "exchange_return", "low"),
    ("TK-00041", "product_defect", "high"),
    ("TK-00017", "other", "medium"),
])
def test_classifica_ticket(client, ticket_id, category, priority):
    response = post(client, PATH, ticket(ticket_id))
    assert_json(response, 200, {"ticket_id": ticket_id, "category": category, "priority": priority})


@pytest.mark.parametrize("body, expected", INVALID_TICKET_INPUTS)
def test_rejeita_entrada_invalida(client, body, expected):
    assert_json(post(client, PATH, body), 422, expected)
