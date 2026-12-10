"""Governança do gateway: orçamento, limite de requisições e escopo das chaves.

A prova de "recusado antes de chegar ao provider" é o número de chamadas no /admin/calls,
que não aumenta com as requisições recusadas. Os testes usam chaves temporárias com os
mesmos limites de gateway/keys.json, para poderem rodar repetidamente.
"""

import os

import pytest

from gateway_helpers import KEYS, admin, calls, delete_key, gateway_completion, temporary_key


@pytest.fixture
def key(request):
    value = temporary_key(request.param)
    yield value
    delete_key(value)


@pytest.mark.parametrize("key", ["governance-demo-budget"], indirect=True)
def test_orcamento_estourado_recusa_antes_do_provider(key):
    first = gateway_completion(key)
    assert first.status_code == 200
    assert len(calls()) == 1
    # a primeira chamada custa mais que o teto (preços declarados no gateway); as próximas são recusadas
    for _ in range(2):
        refused = gateway_completion(key)
        assert refused.status_code == 429
        assert "Budget has been exceeded" in refused.text
    assert len(calls()) == 1


@pytest.mark.parametrize("key", ["governance-demo-rpm"], indirect=True)
def test_limite_de_requisicoes_recusa_antes_do_provider(key):
    statuses = [gateway_completion(key).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    assert len(calls()) == 2


def test_chave_da_app_so_acessa_as_capacidades_logicas():
    app_key = os.environ.get("GATEWAY_APP_KEY", "sk-helpdesk-app-0001")
    response = gateway_completion(app_key, model="ticket-classification-mini")
    assert response.status_code == 403
    assert calls() == []


def test_chave_de_provider_nao_autentica_no_gateway():
    assert gateway_completion("sk-fake-openai-0001").status_code == 401
    assert calls() == []


@pytest.mark.parametrize("spec", KEYS, ids=[k["key_alias"] for k in KEYS])
def test_chaves_criadas_na_subida_com_os_limites_declarados(spec):
    value = os.environ.get(spec["key_env"], {"GATEWAY_APP_KEY": "sk-helpdesk-app-0001",
                                             "GOV_BUDGET_KEY": "sk-gov-budget-0001",
                                             "GOV_RPM_KEY": "sk-gov-rpm-limit-0001"}[spec["key_env"]])
    info = admin("GET", "/key/info", params={"key": value}).json()["info"]
    assert info["key_alias"] == spec["key_alias"]
    assert info["models"] == spec["models"]
    for limit in ("max_budget", "rpm_limit", "budget_duration"):
        assert info.get(limit) == spec.get(limit)
