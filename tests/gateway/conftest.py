import httpx
import pytest

from gateway_helpers import GATEWAY_URL, HELPDESK_URL, reset_provider


@pytest.fixture(autouse=True)
def clean_provider():
    """Cada teste começa e termina com o provider em modo normal e o registro de chamadas limpo."""
    assert httpx.get(f"{HELPDESK_URL}/health", timeout=10).status_code == 200
    assert httpx.get(f"{GATEWAY_URL}/health/liveliness", timeout=10).status_code == 200
    reset_provider()
    yield
    reset_provider()
