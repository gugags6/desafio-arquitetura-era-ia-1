"""F2: POST /tickets/reply-suggestion -> {ticket_id, suggestion} (síncrono na v1).

O texto da sugestão é longo e fica em golden/suggestion_<ticket>.json.
"""

import pytest

from helpers import INVALID_TICKET_INPUTS, assert_json, golden, post

PATH = "/tickets/reply-suggestion"


@pytest.mark.parametrize("ticket_id", ["TK-00042", "TK-00021"])
def test_sugere_resposta(client, ticket_id):
    case = golden(f"suggestion_{ticket_id}.json")
    response = post(client, PATH, case["request"])
    assert_json(response, case["status"], case["body"])


@pytest.mark.parametrize("body, expected", INVALID_TICKET_INPUTS)
def test_rejeita_entrada_invalida(client, body, expected):
    assert_json(post(client, PATH, body), 422, expected)
