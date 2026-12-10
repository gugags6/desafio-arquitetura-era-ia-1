"""Suíte de caracterização: fixa o comportamento observado da v1 (tag v1-coupled).

Exercita as quatro features só pela API HTTP, através da borda (HELPDESK_URL).
Os valores esperados foram capturados da aplicação original contra o provider-fake
em modo normal. O provider só é usado para garantir esse modo (POST /admin/reset).
"""

import os

import httpx
import pytest

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")

# A F2 com modelo large leva ~16 s e a F3 de um dia ~10 s; a borda corta em 30 s.
REQUEST_TIMEOUT = 60.0


@pytest.fixture(scope="session", autouse=True)
def provider_in_normal_mode():
    """Sem modos de falha ativos no provider simulado antes da suíte."""
    httpx.post(f"{PROVIDER_URL}/admin/reset", timeout=10).raise_for_status()
    health = httpx.get(f"{HELPDESK_URL}/health", timeout=10)
    assert health.status_code == 200, "helpdesk fora do ar: rode `docker compose up -d --build --wait`"


@pytest.fixture(scope="session")
def client():
    with httpx.Client(base_url=HELPDESK_URL, timeout=REQUEST_TIMEOUT) as c:
        yield c
