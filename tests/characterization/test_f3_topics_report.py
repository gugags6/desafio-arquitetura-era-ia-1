"""F3: POST /reports/topics -> {start, end, total_tickets, topics} (síncrono na v1).

Fixa um período de um dia (137 tickets, um lote). O mês inteiro não é fixado aqui:
na v1 ele termina em 504 da borda (ver "Diagnóstico da v1" no README).
"""

import pytest

from helpers import assert_json, golden, post

PATH = "/reports/topics"


def test_relatorio_de_um_dia(client):
    case = golden("topics_2026-08-01_2026-08-01.json")
    response = post(client, PATH, case["request"])
    assert_json(response, case["status"], case["body"])


def test_periodo_sem_tickets(client):
    response = post(client, PATH, {"start": "2026-09-01", "end": "2026-09-30"})
    assert_json(response, 200, {"start": "2026-09-01", "end": "2026-09-30", "total_tickets": 0, "topics": []})


@pytest.mark.parametrize("body, expected", [
    pytest.param(
        {"start": "2026-08-31", "end": "2026-08-01"},
        {"detail": "A data inicial é posterior à data final"},
        id="inicio-depois-do-fim"),
    pytest.param(
        {"start": "2026-13-01", "end": "2026-08-31"},
        {"detail": [{"type": "date_from_datetime_parsing", "loc": ["body", "start"],
                     "msg": "Input should be a valid date or datetime, month value is outside expected range of 1-12",
                     "input": "2026-13-01", "ctx": {"error": "month value is outside expected range of 1-12"}}]},
        id="data-invalida"),
    pytest.param(
        {"start": "2026-08-01"},
        {"detail": [{"type": "missing", "loc": ["body", "end"], "msg": "Field required",
                     "input": {"start": "2026-08-01"}}]},
        id="sem-end"),
    pytest.param(
        "isto não é json",
        {"detail": [{"type": "json_invalid", "loc": ["body", 0], "msg": "JSON decode error",
                     "input": {}, "ctx": {"error": "Expecting value"}}]},
        id="json-malformado"),
])
def test_rejeita_entrada_invalida(client, body, expected):
    assert_json(post(client, PATH, body), 422, expected)
