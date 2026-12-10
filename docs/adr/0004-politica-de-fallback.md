# 0004. Fallback técnico em toda capacidade; fallback com modelo mini decidido por feature

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

O provider simulado oferece dois tamanhos de modelo em cada provider: `large` (`gpt-fake-large`, `claude-fake-large`) e `mini` (`gpt-fake-mini`, `claude-fake-mini`). Segundo o código dele (`provider-fake/app/tasks.py`), a saída depende só da tarefa, do **tamanho** do modelo e do conteúdo; o provider não entra na conta. Na v1, uma falha do provider da feature derrubava a feature: com a Anthropic em `error_500`, a F2 respondeu `500` após 3 tentativas no mesmo provider, enquanto a F1 (OpenAI) seguia normal.

As retentativas por destino estão em [0003](0003-resiliencia-timeout-retry-backoff.md); esta decisão trata de **para onde** ir quando um destino se esgota.

## Problema

1. Quando o provider primário de uma capacidade falha, existe um destino equivalente para onde ir sem mudar a resposta?
2. Quando nenhum `large` está disponível, vale responder com um `mini` (resposta possivelmente pior) ou falhar explicitamente? Esta é uma decisão de produto, e a resposta pode ser diferente em cada feature.

## Opções consideradas

Fallback técnico:

1. Sem fallback (só retry no primário).
2. Fallback para o `large` do outro provider.

Modelo fraco, para cada feature:

1. Sempre cair para o `mini` (disponibilidade máxima).
2. Nunca cair para o `mini` (qualidade máxima, falha explícita).
3. Decidir feature por feature, a partir do que o `mini` entrega em cada tarefa e de quem consome a saída.

Onde implementar: na aplicação (que conheceria os destinos) ou no gateway (cadeia por capacidade). Escolhido: no gateway, para a aplicação continuar sem conhecer modelos ([0002](0002-capacidades-logicas.md)).

## Decisão

**Fallback técnico** para o `large` do outro provider, em toda capacidade. **Modelo fraco** decidido por feature (opção 3). Cadeia configurada em `gateway/config.yaml` (`router_settings.fallbacks`), percorrida na ordem:

| Capacidade | Primário | Fallback técnico | Modelo fraco | Sem nenhum `large` |
|---|---|---|---|---|
| F1 `ticket-classification` | `gpt-fake-large` | `claude-fake-large` | `claude-fake-mini` | responde com o mini (`200`) |
| F2 `reply-suggestion` | `claude-fake-large` | `gpt-fake-large` | `gpt-fake-mini` | responde com o mini (`200`, texto mais curto) |
| F3 `topics-report` | `claude-fake-large` | `gpt-fake-large` | `gpt-fake-mini` | responde com o mini (`done`) |
| F4 `order-extraction` | `gpt-fake-large` | `claude-fake-large` | **nenhum** | falha explícita: `503 {"detail": "Capacidade de IA indisponível (...)"}` |

O mini fica no provider do fallback técnico, o último que ainda tinha chance de responder.

### F1, classificação: aceita o mini

O mini dá exatamente a mesma saída que o `large` na tarefa `classify` (5000/5000 tickets) e é mais rápido (0,38 s contra 1,10 s, em média). O fallback não muda o resultado; só o custo e a latência melhoram.

### F2, sugestão de resposta: aceita o mini

O mini responde com um texto diferente e mais curto (0/5000 iguais ao `large`; ~1.066 contra ~2.424 caracteres no ticket TK-00042), com a mesma abertura. A sugestão é lida e editada pelo atendente antes de ser enviada ao cliente: uma sugestão mais curta ainda poupa trabalho, e nenhuma sugestão deixa o atendente sem nada. A degradação é visível e revisada por uma pessoa.

Com streaming ([0007](0007-modos-de-execucao.md)), qualquer fallback só acontece **antes do primeiro trecho**. Depois que o texto começou a chegar, uma falha do provider vira `event: error` no stream, e o gateway não troca de destino. Emendar o texto de outro modelo no meio da resposta misturaria duas gerações diferentes.

### F3, relatório de tópicos: aceita o mini

O mini dá a mesma saída que o `large` em todos os 34 lotes do mês (tarefa `topics`). O relatório final é idêntico, e cada lote é mais rápido (lote máximo de 2,71 s contra 9,85 s).

### F4, extração de dados do pedido: falha explícita, sem mini

O mini erra **em silêncio**: em 717 dos 5.000 tickets ele devolve um `order_number` diferente do `large` e **válido no formato** `#\d{6}` (ele pega o primeiro número de 6 dígitos, por exemplo o da nota fiscal), então passa na validação da aplicação (`InvalidOrderNumber` só pega formato inválido). Ele também nunca preenche `product` (o `large` encontra o produto em 953 tickets). A saída da F4 alimenta automação sem revisão humana: um número de pedido errado e plausível vira uma troca no pedido errado. Uma falha explícita é tratável (o ticket volta para a fila manual); um dado errado não é percebido.

## Justificativa

- Os dois `large` são equivalentes (5000/5000 iguais nas três tarefas por ticket, e todos os lotes iguais no relatório), então o fallback técnico preserva o comportamento da v1. A suíte de caracterização continua válida com o fallback ativo.
- A decisão do mini segue duas perguntas, nesta ordem: "o mini muda a resposta?" e, se muda, "quem consome a saída percebe e corrige?". F1 e F3: não muda. F2: muda, e uma pessoa revisa. F4: muda sem sinal, e ninguém revisa.

## Consequências

Positivas:

- Com um provider inteiro fora, as 4 features continuam respondendo com a mesma saída.
- Sem nenhum `large`, F1, F2 e F3 continuam atendendo; a F4 falha de forma explícita e rápida, sem chamar o mini.

Negativas:

- Na F2 com mini, o atendente recebe um texto mais curto sem nenhuma indicação de que veio de outro modelo (a resposta não informa o modelo usado).
- Uma requisição que percorre a cadeia inteira gasta até 6 chamadas (F1, F2, F3) ou 4 (F4) no provider, e o custo de cada uma entra no orçamento da chave.
- O fallback no meio do stream não existe: na F2, `midstream_error` no primário encerra a sugestão com `event: error`, mesmo com o outro provider saudável.
- A equivalência entre os `large` é um fato do provider simulado. Com providers reais, o fallback técnico precisaria ser revalidado.

## Evidências observadas

Qualidade, a partir do código do provider simulado: `python scripts/model_matrix.py` executa offline as funções de `provider-fake/app/tasks.py` sobre os 5.000 tickets (somente leitura). Executado em 2026-12-10:

```
== classify   large==large: 5000/5000   large==mini: 5000/5000
== suggest    large==large: 5000/5000   large==mini: 0/5000
== extract    large==large: 5000/5000   large==mini: 3467/5000
   {'order_diff': 717, 'order_wrong_mini_nonnull': 717, 'order_mini_null_large_not': 0,
    'large_has_product': 953, 'mini_has_product': 0, 'large_has_order': 2995}
== topics (mês inteiro, 34 lotes de 150)   large==mini (todos os lotes): True
   lat_lote_max: large 9.85s, mini 2.71s
== exemplo README   suggest claude-fake-large: chars=2424   suggest claude-fake-mini: chars=1066
```

Qualidade, no provider em execução (`tests/gateway/test_model_sizes.py`, chamadas diretas ao provider):

- `classify` e `topics`: mini igual ao large.
- `suggest`: mini diferente e com menos de 60% do tamanho do large.
- `extract` no ticket real TK-00036 ("nota fiscal 927477 ... tapete de yoga ... pedido nº 389511"): large `{"order_number": "#389511", "product": "tapete de yoga"}`; mini `{"order_number": "#927477", "product": null}`.

Comportamento da cadeia, pela borda (`scripts/demo_gateway.py`, 2026-12-10; `/admin/calls`):

- Fallback técnico (primário em `error_500`): nas 4 features, 2 tentativas `500` no primário e `200` no `large` do outro provider. F1 em 3,06 s; F3 de um dia igual ao golden da v1.
- Sem nenhum `large` (os dois em `error_500`): F1 `200` em 4,73 s via `claude-fake-mini`; F2 `200` via `gpt-fake-mini`; F3 `200` via `gpt-fake-mini`; F4 `503 {"detail":"Capacidade de IA indisponível (order-extraction: gateway respondeu 500)"}` em 4,60 s, com 4 chamadas (2 em cada `large`) e nenhuma ao mini.
- F2 com a Anthropic em `midstream_error`: `200`, parte do texto (prefixo do texto do large) e `event: error` com `{"ticket_id": "TK-00042", "message": "A geração foi interrompida"}`, em 4,7 s (`tests/flows/test_f2_streaming.py`).
- Testes automatizados: `tests/gateway/test_resilience.py::test_sem_nenhum_large_cada_feature_segue_a_tabela_de_fallback` e `::test_fallback_tecnico_quando_o_provider_primario_falha`.
