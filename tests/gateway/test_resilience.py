"""Resiliência do gateway, medida pela borda e provada pelo /admin/calls.

- timeout explícito por tentativa; retry limitado com backoff para falhas transitórias;
- fallback técnico para o large equivalente do outro provider, em toda capacidade;
- fallback com mini só onde a decisão de produto aceita (F1, F2, F3), falha explícita na F4;
- nenhuma resposta 504 da borda e nenhum pedido pendurado.
"""

import pytest

from gateway_helpers import (FEATURES, MAX_ATTEMPTS_TIMEOUT, MAX_ATTEMPTS_TRANSIENT, call_feature, calls, fail,
                             gaps, golden)


def models(entries):
    return [(c["provider"], c["model"], c["status"]) for c in entries]


@pytest.mark.parametrize("feature", list(FEATURES))
def test_fallback_tecnico_quando_o_provider_primario_falha(feature):
    _, _, task, primary, technical, _ = FEATURES[feature]
    fail(primary[0], "error_500")

    status, body, elapsed = call_feature(feature)

    assert status == 200, body
    assert elapsed < 25
    log = calls()
    assert all(c["task"] == task for c in log)
    # tentativas no primário (no máximo o declarado) e, em seguida, sucesso no large do outro provider
    assert models(log) == [(*primary, 500)] * MAX_ATTEMPTS_TRANSIENT + [(*technical, 200)]
    if feature == "F3":  # os dois large são equivalentes: o relatório é o mesmo da v1
        assert body == golden("topics_2026-08-01_2026-08-01.json")["body"]


def test_retries_tem_backoff_exponencial():
    fail("openai", "error_500", "gpt-fake-large")
    status, _, _ = call_feature("F1")
    assert status == 200
    attempts = [c for c in calls() if c["model"] == "gpt-fake-large"]
    assert len(attempts) == MAX_ATTEMPTS_TRANSIENT
    (gap,) = gaps(attempts)
    # backoff do LiteLLM antes do retry: 0,5 s × 2^0 + jitter de até 0,75 s (não é retry imediato)
    assert 0.5 <= gap <= 1.5


def test_429_respeita_retry_after_do_provider():
    fail("openai", "error_429", "gpt-fake-large")
    status, _, _ = call_feature("F1")
    assert status == 200
    log = calls()
    attempts = [c for c in log if c["model"] == "gpt-fake-large"]
    assert [c["status"] for c in attempts] == [429] * MAX_ATTEMPTS_TRANSIENT
    assert all(g >= 2.0 for g in gaps(attempts))  # Retry-After: 2
    assert models(log)[-1] == ("anthropic", "claude-fake-large", 200)


def test_timeout_no_primario_da_f1_responde_em_ate_15s():
    fail("openai", "timeout", "gpt-fake-large")
    status, _, elapsed = call_feature("F1")
    assert status == 200
    assert elapsed <= 15
    log = calls()
    # timeout não ganha retry: 1 tentativa (o provider ainda a segura) e sucesso no fallback técnico
    assert [(c["model"], c["status"]) for c in log] == \
        [("gpt-fake-large", 504)] * MAX_ATTEMPTS_TIMEOUT + [("claude-fake-large", 200)]


@pytest.mark.parametrize("feature, expected_status", [("F1", 200), ("F2", 200), ("F3", 200), ("F4", 503)])
def test_sem_nenhum_large_cada_feature_segue_a_tabela_de_fallback(feature, expected_status):
    _, _, task, primary, technical, mini = FEATURES[feature]
    fail("openai", "error_500", "gpt-fake-large")
    fail("anthropic", "error_500", "claude-fake-large")

    status, body, elapsed = call_feature(feature)

    assert status == expected_status, body
    assert elapsed < 25
    log = calls()
    failures = [(*primary, 500)] * MAX_ATTEMPTS_TRANSIENT + [(*technical, 500)] * MAX_ATTEMPTS_TRANSIENT
    if mini:
        assert models(log) == failures + [(*mini, 200)]
    else:  # F4: sem modelo fraco; nenhum mini é chamado e o erro é explícito
        assert models(log) == failures
        assert body == {"detail": "Capacidade de IA indisponível (order-extraction: gateway respondeu 500)"}

    if feature == "F1":  # classify dá a mesma saída no mini
        assert body == {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}
    if feature == "F2":  # resposta degradada, porém útil: mais curta que a do large
        assert len(body["suggestion"]) < len(golden("suggestion_TK-00042.json")["body"]["suggestion"])
    if feature == "F3":  # topics dá a mesma saída no mini
        assert body == golden("topics_2026-08-01_2026-08-01.json")["body"]


def test_dois_providers_fora_falha_explicita_em_ate_15s():
    fail("openai", "error_500")
    fail("anthropic", "error_500")
    status, body, elapsed = call_feature("F1")
    assert status == 503
    assert body["detail"].startswith("Capacidade de IA indisponível")
    assert elapsed <= 15
    # 3 destinos × no máximo 2 tentativas cada
    assert len(calls()) == 3 * MAX_ATTEMPTS_TRANSIENT


def test_dois_providers_travados_falha_explicita_em_ate_15s():
    fail("openai", "timeout")
    fail("anthropic", "timeout")
    status, _, elapsed = call_feature("F1")
    assert status == 503
    assert elapsed <= 15
    # timeout não ganha retry: 1 tentativa em cada um dos 3 destinos
    assert [c["model"] for c in calls()] == ["gpt-fake-large", "claude-fake-large", "claude-fake-mini"]
