"""F2: POST /tickets/reply-suggestion.

Na v1 e na v2 (tags), resposta síncrona {ticket_id, suggestion}. Na main, o contrato evoluiu
para streaming SSE (requisito 6): o texto fixado é o mesmo, agora a concatenação dos trechos,
seguida do evento `end`. O texto é longo e fica em golden/suggestion_<ticket>.json.
"""

import pytest

from helpers import INVALID_TICKET_INPUTS, assert_json, golden, post, sse_events

PATH = "/tickets/reply-suggestion"


@pytest.mark.parametrize("ticket_id", ["TK-00042", "TK-00021"])
def test_sugere_resposta(client, ticket_id):
    case = golden(f"suggestion_{ticket_id}.json")
    with client.stream("POST", PATH, json=case["request"]) as response:
        assert response.status_code == case["status"]
        assert response.headers["content-type"] == "text/event-stream"
        *chunks, last = sse_events(response)
    assert all(event == "message" for event, _ in chunks)
    assert "".join(data["chunk"] for _, data in chunks) == case["body"]["suggestion"]
    assert last == ("end", {"ticket_id": case["body"]["ticket_id"]})


@pytest.mark.parametrize("body, expected", INVALID_TICKET_INPUTS)
def test_rejeita_entrada_invalida(client, body, expected):
    assert_json(post(client, PATH, body), 422, expected)
