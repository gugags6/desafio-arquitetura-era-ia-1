"""F4: POST /tickets/extraction -> {ticket_id, order_number, product}."""

import pytest

from helpers import INVALID_TICKET_INPUTS, assert_json, post, ticket

PATH = "/tickets/extraction"


@pytest.mark.parametrize("ticket_id, order_number, product", [
    ("TK-00042", "#481516", None),
    # nota fiscal citada antes do pedido: o número certo é o do pedido
    ("TK-00036", "#389511", "tapete de yoga"),
    ("TK-00002", "#605065", None),
    # pedido citado sem "#": a saída normaliza para "#NNNNNN"
    ("TK-00017", "#144316", None),
    # ticket sem pedido nem produto
    ("TK-90001", None, None),
])
def test_extrai_dados_do_pedido(client, ticket_id, order_number, product):
    response = post(client, PATH, ticket(ticket_id))
    assert_json(response, 200, {"ticket_id": ticket_id, "order_number": order_number, "product": product})


@pytest.mark.parametrize("body, expected", INVALID_TICKET_INPUTS)
def test_rejeita_entrada_invalida(client, body, expected):
    assert_json(post(client, PATH, body), 422, expected)
