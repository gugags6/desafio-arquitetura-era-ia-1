import httpx
import pytest

from flows_helpers import HELPDESK_URL, reset_provider


@pytest.fixture(autouse=True)
def clean_provider():
    """Cada teste começa e termina com o provider em modo normal e o registro de chamadas limpo."""
    assert httpx.get(f"{HELPDESK_URL}/health", timeout=10).status_code == 200, \
        "helpdesk fora do ar: rode `docker compose up -d --build --wait`"
    reset_provider()
    yield
    reset_provider()
