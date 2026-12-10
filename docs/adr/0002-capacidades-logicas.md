# 0002. Pedir capacidades lógicas por uma porta; o mapeamento para modelos físicos fica no gateway

- Status: aceita
- Data: 2026-12-10
- Nível: software

## Contexto

Na v1, cada módulo de feature importava `config` (com o nome do modelo físico) e `llm` (com os clientes dos SDKs) e escolhia o provider pela função chamada. A métrica da v1 (`metrics/results/v1-coupled.csv`) mostra o efeito: `llm` com Ca 4, I 0,20, A 0, D 0,80, na zona de dor; nenhum módulo com classe abstrata (A = 0 em todos).

## Problema

Como fazer a aplicação depender de "o que" precisa (classificar, sugerir, resumir, extrair) e não de "quem" atende (provider, modelo, SDK), de modo que:

- nenhum nome de modelo físico apareça em `app/`;
- o código que chama o gateway fique num único componente, importado só pelo ponto de composição;
- as features possam ser testadas e evoluídas sem conhecer o SDK?

## Opções consideradas

1. **Nome do modelo físico na aplicação, endereço trocado para o gateway.** Remove as chaves, mas mantém `gpt-fake-*`/`claude-fake-*` em `app/` e a troca de modelo exigindo rebuild.
2. **Capacidades lógicas, com as features importando o adaptador concreto (`llm`).** Remove os nomes físicos, mas mantém `llm` com Ca 4 e na zona de dor.
3. **Capacidades lógicas por uma porta (`typing.Protocol`), com o adaptador injetado pelo ponto de composição.**
4. **Uma interface por feature** (ex.: `Classifier`, `Suggester`). Recusada no plano como abstração artificial: as quatro interfaces teriam um único método equivalente e um único implementador.

## Decisão

Opção 3.

- **Capacidades lógicas**, uma por feature, constantes no próprio módulo da feature:

  | Capacidade | Feature | Módulo |
  |---|---|---|
  | `ticket-classification` | F1 | `classification.py` |
  | `reply-suggestion` | F2 | `suggestion.py` |
  | `topics-report` | F3 | `report.py` |
  | `order-extraction` | F4 | `extraction.py` |

- **Porta** `app/helpdesk/ports.py`: `LLMGateway(Protocol)` com `complete(capability, prompt) -> str` e `stream(capability, prompt) -> Iterator[str]` (este entrou com a F2 em streaming, quando passou a ter consumidor), mais a exceção `GatewayError`.
- **Adaptador** `app/helpdesk/llm.py`: `GatewayLLM`, o único componente que usa o SDK `openai`. Traduz erros do SDK em `GatewayError`.
- **Ponto de composição** `app/helpdesk/main.py`: único importador de `llm`; cria um adaptador por modo de execução (timeouts em [0003](0003-resiliencia-timeout-retry-backoff.md)) e o passa às features.
- **Mapeamento físico** em `gateway/config.yaml` (`model_list`): cada capacidade é um `model_name`, com o primário `large` de cada uma (F1/F4 `openai/gpt-fake-large`, F2/F3 `anthropic/claude-fake-large`) e os destinos de fallback como grupos `<capacidade>-fallback` e `<capacidade>-mini` ([0004](0004-politica-de-fallback.md)). Na tag `v2-decoupled` cada capacidade apontava só para o mesmo `large` da v1, para a suíte de caracterização passar sem alteração.

## Justificativa

- A feature conhece o nome da capacidade porque ele descreve uma necessidade de negócio estável; o modelo físico é detalhe volátil e fica na infraestrutura.
- A porta é usada de verdade: 4 features dependem dela, e `main.py` injeta o adaptador. Não é uma abstração criada para mexer na métrica: ela é o que permite tirar `llm` do caminho das features.
- O prompt (`TASK: ...`) continua sendo montado na feature, porque faz parte do que a feature pede.
- As exceções de domínio (`InvalidClassification`, `InvalidOrderNumber`, `InvalidPeriod`) ficam nas features e são traduzidas para HTTP em `main.py`, com os mesmos status e corpos da v1.

## Consequências

Positivas:

- Trocar o modelo, o provider ou até a ferramenta de gateway não toca nas features.
- `llm` saiu da zona de dor: (Ca 1, Ce 1, I 0,50, A 0, D 0,50) na `main`.
- O piloto (só a classificação) mostrou que o padrão funcionava antes de escalar ([docs/refactoring-plan.md](../refactoring-plan.md)).

Negativas:

- Mais um nível de indireção para ler o caminho de uma chamada (feature → porta → adaptador → gateway → provider).
- O nome lógico precisa ser igual na feature e em `gateway/config.yaml`; um erro de digitação só aparece em tempo de execução (a chave da app só aceita as 4 capacidades declaradas, e o gateway recusa as demais com `403`, como mostra o teste citado abaixo).

## Evidências observadas

- `grep -rE "gpt-fake|claude-fake" app/` sem resultado.
- `metrics/results/main.csv`: `ports` (Ca 6, Ce 0, A 0,50), `llm` (Ca 1, Ce 1), features `classification`/`extraction`/`suggestion` (Ca 1, Ce 2, I 0,67, D 0,33), `report` (Ca 1, Ce 4, I 0,80), `main` (Ce 8).
- Suíte de caracterização 30/30 na tag `v2-decoupled`, com `git diff v1-coupled v2-decoupled -- tests/characterization/` vazio.
- `tests/gateway/test_governance.py::test_chave_da_app_so_acessa_as_capacidades_logicas`: a chave da app recebe `403` ao pedir `ticket-classification-mini` diretamente, sem chamada ao provider.
