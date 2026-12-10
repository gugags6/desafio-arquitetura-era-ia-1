"""F1 (classificação) e F4 (extração): síncronas, com timeout explícito.

- F1 entrega o resultado completo em até 3 s;
- com o provider travado, F1 e F4 respondem (via fallback ou com erro explícito) em até 15 s;
- a F4 não tem modelo fraco: sem large disponível, erro explícito e nenhuma chamada ao mini.
"""

from flows_helpers import TICKET, TICKET_NF, calls, fail, post

F1 = "/tickets/classification"
F4 = "/tickets/extraction"


def test_f1_resultado_completo_em_ate_3s():
    response, elapsed = post(F1, TICKET)
    assert response.status_code == 200
    assert response.json() == {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}
    assert elapsed <= 3


def test_f1_primario_travado_responde_via_fallback_em_ate_15s():
    fail("openai", "timeout")
    response, elapsed = post(F1, TICKET)
    assert response.status_code == 200
    assert response.json() == {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}
    assert elapsed <= 15
    assert [(c["model"], c["status"]) for c in calls()] == [("gpt-fake-large", 504), ("claude-fake-large", 200)]


def test_f1_tudo_travado_erro_explicito_em_ate_15s():
    fail("openai", "timeout")
    fail("anthropic", "timeout")
    response, elapsed = post(F1, TICKET)
    assert response.status_code == 503
    assert response.json()["detail"].startswith("Capacidade de IA indisponível (ticket-classification:")
    assert elapsed <= 15


def test_f4_resposta_sincrona():
    response, elapsed = post(F4, TICKET_NF)
    assert response.status_code == 200
    assert response.json() == {"ticket_id": "TK-00036", "order_number": "#389511", "product": "tapete de yoga"}
    assert elapsed <= 3


def test_f4_primario_travado_responde_via_fallback_em_ate_15s():
    fail("openai", "timeout")
    response, elapsed = post(F4, TICKET_NF)
    assert response.status_code == 200
    assert response.json()["order_number"] == "#389511"
    assert elapsed <= 15
    assert [(c["model"], c["status"]) for c in calls()] == [("gpt-fake-large", 504), ("claude-fake-large", 200)]


def test_f4_sem_modelo_adequado_erro_explicito_sem_mini():
    fail("openai", "timeout", "gpt-fake-large")
    fail("anthropic", "timeout", "claude-fake-large")
    response, elapsed = post(F4, TICKET_NF)
    assert response.status_code == 503
    # o gateway esgota a cadeia (1 tentativa por destino em timeout) e responde 408
    assert response.json() == {"detail": "Capacidade de IA indisponível (order-extraction: gateway respondeu 408)"}
    assert elapsed <= 15
    assert [c["model"] for c in calls()] == ["gpt-fake-large", "claude-fake-large"]  # nenhum mini
