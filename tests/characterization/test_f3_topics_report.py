"""F3: relatório de tópicos {start, end, total_tickets, topics}.

Na v1 e na v2 (tags), POST /reports/topics responde o relatório de forma síncrona. Na main,
o contrato evoluiu para Asynchronous Request-Reply (requisito 6): 202 + Location, status e
303 para o resultado. O relatório fixado é o mesmo. Período de um dia (137 tickets, um lote);
o mês inteiro é verificado em tests/flows/.
"""

import pytest

from helpers import assert_json, golden, post, run_report

PATH = "/reports/topics"


def test_relatorio_de_um_dia(client):
    case = golden("topics_2026-08-01_2026-08-01.json")
    assert_json(run_report(client, PATH, case["request"]), case["status"], case["body"])


def test_periodo_sem_tickets(client):
    response = run_report(client, PATH, {"start": "2026-09-01", "end": "2026-09-30"})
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
