"""Clientes dos modos de execução da main, medidos pela borda (localhost:8000), com tempos."""

import json
import os
import time
from dataclasses import dataclass, field

import httpx

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")

TICKET = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
# TK-00036: nota fiscal antes do pedido e produto citado (o caso que o mini erra na extração)
TICKET_NF = {"ticket_id": "TK-00036",
             "text": "Tenho aqui a nota fiscal 927477. Recebi o tapete de yoga e o aparelho não liga, "
                     "pedido nº 389511. É só uma dúvida. Prefiro contato por e-mail. Podem me ajudar, por favor?"}
MONTH = {"start": "2026-08-01", "end": "2026-08-31"}
DAY = {"start": "2026-08-01", "end": "2026-08-01"}


# ------------------------------------------------------------------ provider simulado


def reset_provider() -> None:
    httpx.post(f"{PROVIDER_URL}/admin/reset", timeout=10).raise_for_status()


def fail(provider: str, mode: str, model: str | None = None) -> None:
    body = {"provider": provider, "mode": mode} | ({"model": model} if model else {})
    httpx.post(f"{PROVIDER_URL}/admin/failures", json=body, timeout=10).raise_for_status()


def calls() -> list[dict]:
    """Chamadas recebidas pelo provider desde o último reset, da mais antiga para a mais recente."""
    return httpx.get(f"{PROVIDER_URL}/admin/calls", params={"last": 500}, timeout=10).json()[::-1]


def wait_provider_quiet(seconds: float = 3, limit: float = 90) -> None:
    """Espera o número de chamadas no provider parar de crescer (lotes de um relatório já encerrado)."""
    deadline = time.monotonic() + limit
    count = len(calls())
    while time.monotonic() < deadline:
        time.sleep(seconds)
        current = len(calls())
        if current == count:
            return
        count = current


# ------------------------------------------------------------------ síncrono


def post(path: str, body: dict) -> tuple[httpx.Response, float]:
    start = time.monotonic()
    response = httpx.post(f"{HELPDESK_URL}{path}", json=body, timeout=60)
    return response, time.monotonic() - start


# ------------------------------------------------------------------ streaming (SSE)


@dataclass
class Stream:
    status: int
    headers: httpx.Headers
    events: list[tuple[str, dict, float]] = field(default_factory=list)  # (evento, dados, segundos)
    body: dict | None = None  # corpo JSON, quando a resposta não é um stream
    total: float = 0.0

    @property
    def chunks(self) -> list[tuple[str, float]]:
        return [(data["chunk"], t) for event, data, t in self.events if event == "message"]

    @property
    def text(self) -> str:
        return "".join(chunk for chunk, _ in self.chunks)


def stream_suggestion(body: dict = TICKET) -> Stream:
    """POST /tickets/reply-suggestion lido linha a linha, com o instante de chegada de cada evento."""
    start = time.monotonic()
    with httpx.stream("POST", f"{HELPDESK_URL}/tickets/reply-suggestion", json=body, timeout=60) as response:
        result = Stream(status=response.status_code, headers=response.headers)
        if not response.headers.get("content-type", "").startswith("text/event-stream"):
            result.body = json.loads(response.read())
        else:
            event = "message"
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    result.events.append((event, json.loads(line.removeprefix("data: ")), time.monotonic() - start))
                    event = "message"
    result.total = time.monotonic() - start
    return result


# ------------------------------------------------------------------ Asynchronous Request-Reply


@dataclass
class Report:
    accepted: httpx.Response
    accepted_in: float
    states: list[dict] = field(default_factory=list)  # corpos de status distintos, na ordem
    final_status: httpx.Response | None = None  # 303 (done) ou 200 com state=failed
    final_in: float = 0.0


def submit_report(body: dict) -> tuple[httpx.Response, float]:
    return post("/reports/topics", body)


def follow_report(body: dict, wait_seconds: float = 120, poll_every: float = 0.5) -> Report:
    """Pede o relatório e consulta o status até `done` (303) ou `failed`."""
    accepted, accepted_in = submit_report(body)
    report = Report(accepted=accepted, accepted_in=accepted_in)
    assert accepted.status_code == 202, accepted.text
    start = time.monotonic() - accepted_in
    while time.monotonic() - start < wait_seconds:
        status = httpx.get(f"{HELPDESK_URL}{accepted.headers['location']}", timeout=10)
        if status.status_code == 303 or status.json().get("state") == "failed":
            report.final_status, report.final_in = status, time.monotonic() - start
            return report
        assert status.status_code == 200, status.text
        if not report.states or report.states[-1] != status.json():
            report.states.append(status.json())
        time.sleep(poll_every)
    raise AssertionError(f"relatório sem estado final em {wait_seconds} s; estados: {report.states}")


def get(path: str) -> httpx.Response:
    return httpx.get(f"{HELPDESK_URL}{path}", timeout=10)
