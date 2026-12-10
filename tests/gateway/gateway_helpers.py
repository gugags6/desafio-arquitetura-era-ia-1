"""Apoio aos testes de resiliência e governança do AI Gateway (prova sempre pelo /admin/calls)."""

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "sk-gateway-master-0001")

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "characterization" / "golden"
KEYS = json.loads((REPO / "gateway" / "keys.json").read_text(encoding="utf-8"))["keys"]

# Número máximo de tentativas por destino, declarado no README (1 + 1 retry para 5xx/429; 1 para timeout).
MAX_ATTEMPTS_TRANSIENT = 2
MAX_ATTEMPTS_TIMEOUT = 1

TICKET = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
DAY = {"start": "2026-08-01", "end": "2026-08-01"}

# feature -> (rota, corpo, tarefa no provider, primário, fallback técnico, mini ou None)
FEATURES = {
    "F1": ("/tickets/classification", TICKET, "classify",
           ("openai", "gpt-fake-large"), ("anthropic", "claude-fake-large"), ("anthropic", "claude-fake-mini")),
    "F2": ("/tickets/reply-suggestion", TICKET, "suggest",
           ("anthropic", "claude-fake-large"), ("openai", "gpt-fake-large"), ("openai", "gpt-fake-mini")),
    "F3": ("/reports/topics", DAY, "topics",
           ("anthropic", "claude-fake-large"), ("openai", "gpt-fake-large"), ("openai", "gpt-fake-mini")),
    "F4": ("/tickets/extraction", TICKET, "extract",
           ("openai", "gpt-fake-large"), ("anthropic", "claude-fake-large"), None),
}


def reset_provider() -> None:
    httpx.post(f"{PROVIDER_URL}/admin/reset", timeout=10).raise_for_status()


def fail(provider: str, mode: str, model: str | None = None) -> None:
    body = {"provider": provider, "mode": mode} | ({"model": model} if model else {})
    httpx.post(f"{PROVIDER_URL}/admin/failures", json=body, timeout=10).raise_for_status()


def calls() -> list[dict]:
    """Chamadas recebidas pelo provider desde o último reset, da mais antiga para a mais recente."""
    return httpx.get(f"{PROVIDER_URL}/admin/calls", params={"last": 500}, timeout=10).json()[::-1]


def gaps(entries: list[dict]) -> list[float]:
    ts = [datetime.fromisoformat(c["ts"]) for c in entries]
    return [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]


def call_feature(feature: str) -> tuple[int | str, dict, float]:
    """Chama a feature pela borda no modo de execução dela e devolve (status, corpo final, segundos).

    F1 e F4: a resposta síncrona. F2: o stream SSE inteiro; com `event: end`, (200,
    {"suggestion": texto}); com `event: error`, ("error-event", dados). F3: pedido, status e
    303 até o relatório (200, relatório), ou ("failed", status). Um erro antes do stream ou
    do 202 volta como (status HTTP, corpo JSON).
    """
    path, body, *_ = FEATURES[feature]
    start = time.monotonic()
    if feature == "F2":
        status, result = _suggestion(path, body)
    elif feature == "F3":
        status, result = _report(path, body)
    else:
        response = httpx.post(f"{HELPDESK_URL}{path}", json=body, timeout=60)
        status, result = response.status_code, response.json()
    return status, result, time.monotonic() - start


def _suggestion(path: str, body: dict) -> tuple[int | str, dict]:
    with httpx.stream("POST", f"{HELPDESK_URL}{path}", json=body, timeout=60) as response:
        if response.headers["content-type"] != "text/event-stream":
            return response.status_code, json.loads(response.read())
        text, event = [], "message"
        for line in response.iter_lines():
            if line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                if event == "end":
                    return 200, {"suggestion": "".join(text)}
                if event == "error":
                    return "error-event", data
                text.append(data["chunk"])
    raise AssertionError("stream terminou sem evento end ou error")


def _report(path: str, body: dict) -> tuple[int | str, dict]:
    accepted = httpx.post(f"{HELPDESK_URL}{path}", json=body, timeout=10)
    if accepted.status_code != 202:
        return accepted.status_code, accepted.json()
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        status = httpx.get(f"{HELPDESK_URL}{accepted.headers['location']}", timeout=10)
        if status.status_code == 303:
            result = httpx.get(f"{HELPDESK_URL}{status.headers['location']}", timeout=10)
            return result.status_code, result.json()
        if status.json()["state"] == "failed":
            return "failed", status.json()
        time.sleep(0.25)
    raise AssertionError("relatório sem estado final em 90 s")


def golden(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------ chaves do gateway


def admin(method: str, path: str, **kwargs) -> httpx.Response:
    return httpx.request(method, f"{GATEWAY_URL}{path}", headers={"Authorization": f"Bearer {MASTER_KEY}"},
                         timeout=30, **kwargs)


def temporary_key(alias: str) -> str:
    """Cria uma chave com os mesmos limites da chave `alias` de gateway/keys.json (nova a cada teste)."""
    spec = next(k for k in KEYS if k["key_alias"] == alias)
    limits = {k: spec[k] for k in ("models", "max_budget", "budget_duration", "rpm_limit") if k in spec}
    value = f"sk-test-{uuid.uuid4().hex[:16]}"
    admin("POST", "/key/generate", json={"key": value, "key_alias": f"{alias}-test-{value[-6:]}", **limits}
          ).raise_for_status()
    return value


def delete_key(value: str) -> None:
    admin("POST", "/key/delete", json={"keys": [value]})


def gateway_completion(key: str, model: str = "ticket-classification") -> httpx.Response:
    return httpx.post(f"{GATEWAY_URL}/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                      json={"model": model, "messages": [{"role": "user", "content": "TASK: classify\n"
                                                          "Meu pedido #481516 não chegou"}]}, timeout=60)
