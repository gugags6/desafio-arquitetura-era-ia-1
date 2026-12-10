"""Demonstra a resiliência e a governança do AI Gateway, com a prova do /admin/calls.

Uso (com o compose no ar):
    python scripts/demo_gateway.py fallback      # provider primário de cada capacidade em error_500
    python scripts/demo_gateway.py sem-large     # os dois modelos large em error_500
    python scripts/demo_gateway.py timeout       # primário da F1 travado (timeout)
    python scripts/demo_gateway.py governanca    # recusa por orçamento e por limite de requisições
    python scripts/demo_gateway.py tudo

Só biblioteca padrão. Variáveis opcionais: HELPDESK_URL, PROVIDER_URL, GATEWAY_URL,
GOV_BUDGET_KEY, GOV_RPM_KEY, LITELLM_MASTER_KEY (usada só para zerar o gasto da chave de
demonstração de orçamento, para o roteiro poder ser repetido).
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

EDGE = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_URL", "http://localhost:8090")
GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:4000")
BUDGET_KEY = os.environ.get("GOV_BUDGET_KEY", "sk-gov-budget-0001")
RPM_KEY = os.environ.get("GOV_RPM_KEY", "sk-gov-rpm-limit-0001")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "sk-gateway-master-0001")

TICKET = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
FEATURES = [  # (nome, rota, corpo, provider primário)
    ("F1 classificação", "/tickets/classification", TICKET, "openai"),
    ("F2 sugestão", "/tickets/reply-suggestion", TICKET, "anthropic"),
    ("F3 relatório (1 dia)", "/reports/topics", {"start": "2026-08-01", "end": "2026-08-01"}, "anthropic"),
    ("F4 extração", "/tickets/extraction", TICKET, "openai"),
]


def http(method, url, body=None, key=None, timeout=60):
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode(), time.monotonic() - start
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode(), time.monotonic() - start


def reset():
    http("POST", f"{PROVIDER}/admin/reset", {})


def fail(provider, mode, model=None):
    body = {"provider": provider, "mode": mode} | ({"model": model} if model else {})
    http("POST", f"{PROVIDER}/admin/failures", body)
    print(f"  $ POST /admin/failures {json.dumps(body)}")


def admin_calls():
    return json.loads(http("GET", f"{PROVIDER}/admin/calls?last=200")[1])[::-1]


def show_calls(title="/admin/calls"):
    entries = admin_calls()
    print(f"  {title}: {len(entries)} chamada(s)")
    for c in entries:
        print(f"    {c['ts'][11:23]}  {c['provider']:9} {c['model']:18} {c['task'] or '-':8} status={c['status']}")


def feature(name, path, body):
    """Chama a feature pela borda no modo de execução dela (síncrono, SSE ou assíncrono)."""
    start = time.monotonic()
    if path == "/tickets/reply-suggestion":
        status, text = suggestion_stream(path, body, start)
    elif path == "/reports/topics":
        status, text = report_async(path, body)
    else:
        status, text, _ = http("POST", EDGE + path, body)
    print(f"  {name}: {status} em {time.monotonic() - start:.2f}s  {text[:110]}")


def suggestion_stream(path, body, start):
    req = urllib.request.Request(EDGE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:  # falha antes do primeiro trecho: erro HTTP explícito
        return err.code, err.read().decode()
    chunks, first_at, event, last = [], None, "message", ""
    with resp:
        for raw in resp:
            line = raw.decode().rstrip("\n")
            if line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                if event == "message":
                    chunks.append(json.loads(line.removeprefix("data: "))["chunk"])
                    first_at = first_at or time.monotonic() - start
                else:
                    last = f"event: {event} {line}"
                event = "message"
    first = f"{first_at:.2f}s" if first_at else "-"
    return resp.status, f"[SSE: {len(chunks)} trechos, 1º em {first}; {last}] {''.join(chunks)[:40]!r}"


def report_async(path, body):
    """Asynchronous Request-Reply: 202 + Location; o urllib segue o 303 do status até o resultado."""
    req = urllib.request.Request(EDGE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            location = resp.headers["Location"]
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()
    for _ in range(240):
        with urllib.request.urlopen(EDGE + location, timeout=10) as resp:
            payload = json.loads(resp.read())
            if resp.url.endswith(location):  # ainda na URL de status
                if payload["state"] == "failed":
                    return "failed", json.dumps(payload, ensure_ascii=False)
                time.sleep(0.5)
                continue
            return resp.status, f"[202 -> 303 -> {resp.url[len(EDGE):]}] " + json.dumps(payload, ensure_ascii=False)
    return "sem estado final", location


def demo_fallback():
    print("\n## Fallback técnico: provider primário de cada capacidade em error_500")
    for name, path, body, primary in FEATURES:
        reset()
        print(f"\n- {name} (primário: {primary})")
        fail(primary, "error_500")
        feature(name, path, body)
        show_calls()


def demo_sem_large():
    print("\n## Sem nenhum modelo large: gpt-fake-large e claude-fake-large em error_500")
    for name, path, body, _ in FEATURES:
        reset()
        print(f"\n- {name}")
        fail("openai", "error_500", "gpt-fake-large")
        fail("anthropic", "error_500", "claude-fake-large")
        feature(name, path, body)
        show_calls()


def demo_timeout():
    print("\n## Timeout: primário da F1 (gpt-fake-large) travado")
    reset()
    fail("openai", "timeout", "gpt-fake-large")
    feature(*FEATURES[0][:3])
    show_calls()


def demo_governanca():
    print("\n## Governança: as recusas não chegam ao provider")
    message = {"model": "ticket-classification",
               "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido #481516 não chegou"}]}

    print(f"\n- Orçamento: chave {BUDGET_KEY} (max_budget US$ 0,0001; uma classificação com large custa ~US$ 0,00015)")
    http("POST", f"{GATEWAY}/key/update", {"key": BUDGET_KEY, "spend": 0}, key=MASTER_KEY)
    print("  (gasto da chave zerado com a master key, para o roteiro poder ser repetido)")
    reset()
    for i in range(1, 4):
        status, text, _ = http("POST", f"{GATEWAY}/v1/chat/completions", message, key=BUDGET_KEY)
        print(f"  requisição {i}: {status}  {text[:120]}")
        print(f"    chamadas no provider até aqui: {len(admin_calls())}")

    print(f"\n- Limite de requisições: chave {RPM_KEY} (rpm_limit 2)")
    for attempt in range(2):
        reset()
        statuses = []
        for i in range(1, 4):
            status, text, _ = http("POST", f"{GATEWAY}/v1/chat/completions", message, key=RPM_KEY)
            statuses.append(status)
            print(f"  requisição {i}: {status}  {text[:120]}")
            print(f"    chamadas no provider até aqui: {len(admin_calls())}")
        if statuses[0] == 200 or attempt == 1:
            break
        print("  (a janela de 1 minuto ainda contava requisições de uma execução anterior; aguardando 60 s)")
        time.sleep(60)


DEMOS = {"fallback": demo_fallback, "sem-large": demo_sem_large, "timeout": demo_timeout,
         "governanca": demo_governanca}

if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else "tudo"
    try:
        for name in (DEMOS if choice == "tudo" else [choice]):
            DEMOS[name]()
    finally:
        reset()
