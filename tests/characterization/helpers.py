"""Dados e asserções compartilhados pela suíte de caracterização."""

import json
import time
from pathlib import Path

import httpx
import pytest

GOLDEN = Path(__file__).parent / "golden"

# Textos reais de data/tickets.jsonl (exceto TK-00042, exemplo do enunciado, e TK-90001, sem pedido).
TICKETS = {
    "TK-00042": "Meu pedido #481516 não chegou e já passou do prazo, urgente",
    "TK-00002": "Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. "
                "Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.",
    "TK-00017": "Queria elogiar o atendimento que recebi semana passada. Referente ao pedido 144316. "
                "Fico no aguardo de uma solução. Já tentei resolver pelo chat, sem sucesso.",
    "TK-00021": "Fiz o pix de o produto e o pagamento consta como pendente. Referente ao pedido nº 761286. "
                "Prefiro contato por e-mail. Sou cliente da loja há bastante tempo.",
    "TK-00036": "Tenho aqui a nota fiscal 927477. Recebi o tapete de yoga e o aparelho não liga, "
                "pedido nº 389511. É só uma dúvida. Prefiro contato por e-mail. Podem me ajudar, por favor?",
    "TK-00041": "O item do pedido nº 200932 veio com defeito de fabricação. É urgente. Sou cliente da loja "
                "há bastante tempo. Moro em Campinas, caso ajude. Aguardo retorno.",
    "TK-00142": "Me arrependi da compra e quero fazer a devolução do pedido #638828. É só uma dúvida. "
                "Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.",
    "TK-90001": "Gostaria de saber o horário de atendimento da loja.",
}


def ticket(ticket_id: str) -> dict:
    return {"ticket_id": ticket_id, "text": TICKETS[ticket_id]}


def golden(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def assert_json(response: httpx.Response, status: int, body) -> None:
    """Fixa status, tipo de conteúdo e o corpo inteiro (campos e valores)."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    assert response.json() == body


def post(client: httpx.Client, path: str, body) -> httpx.Response:
    """Envia `body` como JSON; uma str é enviada crua, para simular JSON malformado."""
    if isinstance(body, str):
        return client.post(path, content=body, headers={"Content-Type": "application/json"})
    return client.post(path, json=body)


def sse_events(response: httpx.Response) -> list[tuple[str, dict]]:
    """Eventos de um stream SSE, na ordem: ("message", data) para `data:` sem `event:`."""
    events, event = [], "message"
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line.removeprefix("event: ")
        elif line.startswith("data: "):
            events.append((event, json.loads(line.removeprefix("data: "))))
            event = "message"
    return events


def run_report(client: httpx.Client, path: str, body, wait_seconds: float = 120) -> httpx.Response:
    """Asynchronous Request-Reply: pede o relatório (202), acompanha o status e segue o 303 até o resultado."""
    accepted = post(client, path, body)
    assert accepted.status_code == 202, accepted.text
    status_url = accepted.headers["location"]
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        status = client.get(status_url)
        if status.status_code == 303:
            return client.get(status.headers["location"])
        assert status.status_code == 200, status.text
        assert status.json()["state"] in ("pending", "running"), status.text
        time.sleep(0.5)
    raise AssertionError(f"relatório não concluído em {wait_seconds} s")


# ---- entradas inválidas das features que recebem {ticket_id, text} (corpos 422 observados) ----

INVALID_TICKET_INPUTS = [
    pytest.param(
        {"ticket_id": "TK-00042"},
        {"detail": [{"type": "missing", "loc": ["body", "text"], "msg": "Field required",
                     "input": {"ticket_id": "TK-00042"}}]},
        id="sem-text"),
    pytest.param(
        {"ticket_id": "TK-00042", "text": ""},
        {"detail": [{"type": "string_too_short", "loc": ["body", "text"],
                     "msg": "String should have at least 1 character", "input": "",
                     "ctx": {"min_length": 1}}]},
        id="text-vazio"),
    pytest.param(
        {"ticket_id": "", "text": "Meu pedido não chegou"},
        {"detail": [{"type": "string_too_short", "loc": ["body", "ticket_id"],
                     "msg": "String should have at least 1 character", "input": "",
                     "ctx": {"min_length": 1}}]},
        id="ticket_id-vazio"),
    pytest.param(
        "isto não é json",
        {"detail": [{"type": "json_invalid", "loc": ["body", 0], "msg": "JSON decode error",
                     "input": {}, "ctx": {"error": "Expecting value"}}]},
        id="json-malformado"),
]
