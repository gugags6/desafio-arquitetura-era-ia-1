# 0005. Cada aplicação usa uma chave própria do gateway, com teto de gasto mensal e limite de requisições

- Status: aceita
- Data: 2026-12-10
- Nível: corporativa

## Contexto

Na v1, o serviço `app` recebia `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` pelo `env_file: .env`: quem tinha acesso ao container tinha acesso direto aos providers, sem limite de gasto nem de volume. Os providers cobram por token (preços do provider simulado, em US$ por 1M de tokens de entrada/saída: gpt-large 2,50/10,00 · gpt-mini 0,15/0,60 · claude-large 3,00/15,00 · claude-mini 0,80/4,00), e uma única requisição pode virar várias chamadas (lotes da F3, tentativas e fallbacks).

## Problema

Quem pode usar IA, em quais capacidades, quanto pode gastar e em que ritmo? Estas são regras da empresa, não de uma feature: valem para qualquer aplicação que use IA. O desafio exige pelo menos uma chave com orçamento e uma com limite de requisições, com recusa antes de chegar ao provider.

## Opções consideradas

1. **Chaves dos providers distribuídas às aplicações**, com controle de gasto pelo painel de cada provider. Sem limite por aplicação nem por capacidade, e as chaves vazam para cada serviço.
2. **Uma única chave do gateway (master key) para todos.** Centraliza as credenciais dos providers, mas não separa aplicações: o gasto e o ritmo de uma afetam todas, e a master key administra o próprio gateway.
3. **Uma chave virtual do gateway por aplicação**, restrita às capacidades da aplicação, com teto de gasto por período e limite de requisições por minuto, criadas sem passo manual.

## Decisão

Opção 3, como política:

- As chaves dos providers existem só no ambiente do gateway. Nenhum serviço de aplicação as recebe.
- Cada aplicação recebe uma chave virtual própria, que só acessa as capacidades lógicas dela.
- Toda chave de aplicação tem teto de gasto por período e limite de requisições por minuto. Uma requisição fora do limite é recusada pelo gateway antes de chegar ao provider.
- A master key fica restrita à administração do gateway.

Valores em vigor (`gateway/keys.json`):

| Alias | Uso | Capacidades | Teto de gasto | Limite |
|---|---|---|---|---|
| `helpdesk-app` | chave da aplicação (`GATEWAY_APP_KEY`, entregue à `app` como `GATEWAY_API_KEY`) | as 4 | US$ 50,00 a cada 30 dias | 600 req/min |
| `governance-demo-budget` | demonstração de orçamento | `ticket-classification` | US$ 0,0001 | — |
| `governance-demo-rpm` | demonstração de limite | `ticket-classification` | — | 2 req/min |

Implementação: os preços de cada destino estão declarados em `gateway/config.yaml` (`input_cost_per_token`/`output_cost_per_token`), iguais aos do provider simulado. As chaves são criadas ou atualizadas na subida por `gateway/bootstrap_keys.py`, chamado por `gateway/start.sh`. O healthcheck do gateway só fica verde quando a chave da aplicação existe, e a `app` depende desse healthcheck. O armazenamento das chaves está em [0006](0006-banco-do-gateway.md).

## Justificativa

- O teto de US$ 50 por 30 dias cobre o volume do conjunto de dados com todas as features no `large`. Usando os custos por chamada derivados do provider (`scripts/model_matrix.py`): 5.000 tickets × (classificação US$ 0,000235 + extração US$ 0,000226 + sugestão US$ 0,009254) = US$ 48,58, mais um relatório mensal (US$ 0,85) = **US$ 49,42**. Gastar acima disso no período indica uso fora do previsto (laço, abuso, ou retries e fallbacks em excesso), e a recusa limita o prejuízo.
- O limite de 600 req/min é um teto de proteção, não derivado de uma demanda medida: fica bem acima do que uma requisição normal gera (o relatório do mês faz 34 chamadas, até 12 ao mesmo tempo) e corta um laço descontrolado em 1 minuto.
- Sem os preços declarados, o gateway calcularia custo zero para os modelos simulados, e o orçamento nunca estouraria.
- Criar as chaves na subida, sem passo manual, faz a governança valer desde o primeiro `docker compose up`.

## Consequências

Positivas:

- Credenciais dos providers num único serviço; vazamento da chave de uma aplicação não expõe os providers e é limitado pelo teto e pelo ritmo dela.
- Gasto e ritmo separados por aplicação, e capacidades restritas por chave.
- A recusa acontece antes do provider: não há custo nem chamada para requisições fora do limite.

Negativas:

- O orçamento é verificado antes de cada chamada, com o gasto conhecido até ali: a chamada que cruza o teto é atendida, e chamadas em paralelo podem ultrapassá-lo juntas (a primeira chamada da chave de demonstração custou US$ 0,0001475, acima do teto de US$ 0,0001, e foi atendida).
- O gasto mostrado em `/key/info` atrasa em relação ao aplicado (a recusa vem do contador em memória antes de o banco ser atualizado).
- As execuções das suítes de teste consomem o orçamento da chave da aplicação (cada relatório do mês custa ~US$ 0,85 com `large`). Em uso intenso de testes, o gasto precisa ser zerado pela master key (`POST /key/update {"key": ..., "spend": 0}`, como faz o roteiro de demonstração para a chave de orçamento).
- Mudar um limite exige editar `gateway/keys.json` e reiniciar o gateway (o bootstrap atualiza a chave existente).

## Evidências observadas

`python scripts/demo_gateway.py governanca`, 2026-12-10 (contagem de `/admin/calls` depois de cada requisição):

```
- Orçamento: chave sk-gov-budget-0001 (max_budget US$ 0,0001)
  requisição 1: 200  ...                                       chamadas no provider até aqui: 1
  requisição 2: 429  {"error":{"message":"Budget has been exceeded! Key=governance-demo-budget (sk-...0001) Current cost: 0.00014749999999998...   chamadas: 1
  requisição 3: 429  {"error":{"message":"Budget has been exceeded! ...   chamadas: 1
- Limite de requisições: chave sk-gov-rpm-limit-0001 (rpm_limit 2)
  requisição 1: 200   chamadas: 1
  requisição 2: 200   chamadas: 2
  requisição 3: 429  {"error":{"message":"Rate limit exceeded for api_key: ...   chamadas: 2
```

- Roteiro manual do README (`curl` com `sk-gov-rpm-limit-0001`), depois da janela de 1 minuto: `200, 200, 429`, com 2 chamadas em `/admin/calls`.
- `tests/gateway/test_governance.py`:
  - orçamento e limite recusados com `429` sem aumentar `/admin/calls`;
  - a chave da app recebe `403` para `ticket-classification-mini`;
  - uma chave de provider (`sk-fake-openai-0001`) recebe `401` no gateway;
  - as 3 chaves existem com os limites de `gateway/keys.json`.
- Log do gateway na primeira subida, com o banco vazio (verificação em clone limpo de `079c0af`, 2026-12-10): `[bootstrap] chave criada: helpdesk-app`, `[bootstrap] chave criada: governance-demo-budget` e `[bootstrap] chave criada: governance-demo-rpm`, sem passo manual. Nos reinícios, com as chaves já no banco: `[bootstrap] chave atualizada: ...` para as mesmas três.
