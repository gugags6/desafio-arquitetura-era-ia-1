"""Evidência para a política de fallback com modelo fraco: large × mini, direto no provider simulado.

Não passa pela aplicação: compara o que cada tamanho devolve em cada tarefa.
"""

import os

import httpx
import pytest

PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
OPENAI_KEY = os.environ.get("FAKE_OPENAI_KEY", "sk-fake-openai-0001")

# ticket real (TK-00036): a nota fiscal aparece antes do número do pedido
NF_FIRST = ("Tenho aqui a nota fiscal 927477. Recebi o tapete de yoga e o aparelho não liga, pedido nº 389511. "
            "É só uma dúvida. Prefiro contato por e-mail. Podem me ajudar, por favor?")


def generate(model: str, task: str, content: str) -> str:
    response = httpx.post(f"{PROVIDER_URL}/openai/v1/chat/completions",
                          headers={"Authorization": f"Bearer {OPENAI_KEY}"},
                          json={"model": model, "messages": [{"role": "user", "content": f"TASK: {task}\n{content}"}]},
                          timeout=60)
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


@pytest.mark.parametrize("task, content", [
    ("classify", NF_FIRST),
    ("topics", "[TK-1] Meu pedido não chegou\n[TK-2] Fui cobrado duas vezes\n[TK-3] O produto veio quebrado"),
], ids=["classify", "topics"])
def test_mini_igual_ao_large(task, content):
    """F1 e F3: o mini dá a mesma resposta; o fallback fraco não muda o resultado."""
    assert generate("gpt-fake-mini", task, content) == generate("gpt-fake-large", task, content)


def test_mini_na_sugestao_e_mais_curto():
    """F2: o mini responde, mas com texto mais curto. Degradação aceitável para um atendente que revisa."""
    large = generate("gpt-fake-large", "suggest", NF_FIRST)
    mini = generate("gpt-fake-mini", "suggest", NF_FIRST)
    assert mini != large
    assert len(mini) < 0.6 * len(large)


def test_mini_na_extracao_erra_o_pedido_sem_sinal_de_erro():
    """F4: o mini pega a nota fiscal como pedido (formato válido, valor errado) e perde o produto.

    Numa automação sem revisão humana, isso vira uma troca errada; por isso a F4 falha explicitamente.
    """
    assert generate("gpt-fake-large", "extract", NF_FIRST) == '{"order_number": "#389511", "product": "tapete de yoga"}'
    assert generate("gpt-fake-mini", "extract", NF_FIRST) == '{"order_number": "#927477", "product": null}'
