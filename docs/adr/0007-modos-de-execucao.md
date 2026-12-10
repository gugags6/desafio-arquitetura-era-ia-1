# 0007. Modo de execução de cada feature: síncrono (F1, F4), streaming SSE (F2) e Asynchronous Request-Reply (F3)

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

Na v1, as quatro features eram síncronas: rotas `def` no threadpool que só respondiam depois da chamada completa ao modelo. Restrições que valem para todas:

- a borda (`edge/`, nginx, que não pode ser alterado) encerra com `504` uma requisição que passa 30 s sem receber nenhum byte do upstream, e não desliga o buffering das respostas;
- requisitos de experiência medidos pela borda: F1 completa em até 3 s; F2 com o primeiro trecho em até 1,5 s; F3 do mês aceita em até 1 s; nenhuma resposta `504` da borda; features síncronas respondem em até 15 s mesmo com o provider travado.

Diagnóstico da v1 (2026-12-10, pela borda): a F2 levou 15,98 s até o primeiro byte, que era também o último. O relatório do mês (F3) terminou em `504` aos 30,03 s, e as 34 chamadas `topics` continuaram no provider por mais ~5 minutos.

## Problema

Para cada feature, qual modo de execução atende o contrato e a experiência exigida, e a que custo? As perguntas da árvore de decisão, aplicadas em cada seção:

1. Alguém está esperando agora?
2. Cabe no orçamento de latência?
3. É consumível aos poucos?

## Opções consideradas

- **Síncrono:** a resposta completa no corpo da requisição.
- **Streaming (SSE):** `200` imediato e o texto em eventos, à medida que é gerado.
- **Asynchronous Request-Reply:** `202` com uma URL de status, consultada até o resultado ficar pronto.
- **WebSocket:** descartado para todas. Nenhuma feature precisa de comunicação bidirecional, e a borda limpa o header `Connection` (`proxy_set_header Connection ""`) sem repassar `Upgrade`, então o handshake não passaria por ela.

## Decisão

| Feature | Modo |
|---|---|
| F1, classificação | síncrono |
| F2, sugestão de resposta | streaming SSE |
| F3, relatório de tópicos | Asynchronous Request-Reply |
| F4, extração de dados do pedido | síncrono |

Os timeouts de cada modo estão em [0003](0003-resiliencia-timeout-retry-backoff.md), e o fallback em [0004](0004-politica-de-fallback.md).

### F1, classificação (`POST /tickets/classification`): síncrono

Características do contrato: entrada de um ticket e saída de dois campos (`category`, `priority`), ~12 tokens de saída.

1. **Alguém está esperando agora?** Sim: quem tria o ticket precisa da categoria e da prioridade para encaminhá-lo.
2. **Cabe no orçamento de latência?** Sim: 1,10 s em média com `large` (máximo 1,15 s) contra 3 s exigidos. Com fallback, o pior caso medido fica em 7,7 s (5xx em tudo) e 12,1 s (tudo travado), abaixo dos 15 s.
3. **É consumível aos poucos?** Não: um JSON de dois campos só é útil completo.

Implementação: rota síncrona, adaptador com timeout de 13 s na aplicação (4 s por tentativa no gateway). Sem resposta possível, `503 {"detail": "Capacidade de IA indisponível (...)"}`.

### F2, sugestão de resposta (`POST /tickets/reply-suggestion`): streaming SSE

Características do contrato: saída longa em texto livre (~608 tokens, ~2.400 caracteres com `large`), gerada a ~40 tokens/s. Leva ~16 s completa com `large`, mas o primeiro trecho sai em ~0,8 s.

1. **Alguém está esperando agora?** Sim: o atendente, com o ticket aberto.
2. **Cabe no orçamento de latência?** Como resposta completa, não: 16 s contra 1,5 s exigidos para o primeiro trecho. Nem o `mini` cabe (~2,1 s), e ele mudaria a resposta ([0004](0004-politica-de-fallback.md)).
3. **É consumível aos poucos?** Sim: o atendente lê o texto enquanto ele chega.

Implementação:

- A porta ganhou `stream()` ([0002](0002-capacidades-logicas.md)); a aplicação pede o stream ao gateway e repassa cada trecho como `data: {"chunk": "..."}`. O fim normal é `event: end` com `data: {"ticket_id": ...}`.
- A aplicação espera o primeiro trecho do gateway **antes** de responder. Se o gateway não consegue começar (cadeia esgotada), nada foi enviado ainda, e a resposta é `503` com JSON, como nas features síncronas.
- Depois do primeiro trecho, o status `200` já foi enviado: uma falha vira `event: error` com `data: {"ticket_id": ..., "message": "A geração foi interrompida"}`, e o stream termina.
- Resposta com `Content-Type: text/event-stream`, `Cache-Control: no-cache` e `X-Accel-Buffering: no`. O último header faz o nginx da borda repassar cada trecho sem acumular a resposta, sem alterar `edge/`.
- Timeout na aplicação de 14 s por espera de trecho; no gateway, `stream_timeout` de 4 s até o primeiro byte e entre bytes.

Alternativa recusada: Request-Reply também evitaria o `504`, mas o atendente só veria o texto depois de ~16 s, e é justamente a espera sem feedback que o requisito elimina.

### F3, relatório de tópicos (`POST /reports/topics`): Asynchronous Request-Reply

Características do contrato: o mês tem 5.000 tickets e não cabe numa chamada (contexto de 8.000 tokens; o lote de 150 tickets já chega a 6.729 tokens de entrada), então são 34 lotes, e o relatório é a agregação de todos eles. Em sequência, a geração leva ~331 s com `large` e ~91 s com `mini`.

1. **Alguém está esperando agora?** Não precisa: é um relatório gerencial, que pode ficar pronto depois para quem pediu.
2. **Cabe no orçamento de latência?** Não: a aceitação precisa sair em até 1 s, e mesmo com 12 lotes em paralelo a geração do mês levou ~30 s, no limite da borda.
3. **É consumível aos poucos?** Não: as contagens por tópico só valem depois de somar todos os lotes; um relatório parcial levaria a conclusões erradas.

Implementação, no próprio serviço `app`, sem fila, worker ou banco adicionais (`ReportJobs` em `app/helpdesk/report.py`):

- `POST /reports/topics` valida o período (inválido → `422`, sem criar tarefa) e responde `202` com `Location: /reports/topics/status/<id>`, `Retry-After: 5` e corpo `{"state": ...}`.
- `GET /reports/topics/status/<id>`:
  - `200 {"state": "pending"}`, ou `{"state": "running", "progress": "<tickets processados>/<total>"}`, com `Retry-After`;
  - `200 {"state": "failed", "reason": ...}` em caso de falha;
  - `303 See Other` com `Location: /reports/topics/<id>` quando a tarefa chega a `done`.
- `GET /reports/topics/<id>`:
  - `200` com o relatório quando a tarefa está em `done`;
  - `409` antes disso;
  - `404` para um id desconhecido.
- Até 2 relatórios em andamento e até 12 lotes por relatório ao mesmo tempo. A agregação segue a ordem dos lotes, então o resultado não depende da ordem de conclusão: o relatório de um dia é idêntico ao fixado na v1.
- O primeiro lote que falha leva a tarefa a `failed` com o motivo. Os lotes ainda não iniciados são descartados.
- Cada lote tem timeout (50 s na aplicação, acima dos 45 s do pior caso do gateway), então toda tarefa termina em `done` ou `failed`.

Opções recusadas para a infraestrutura assíncrona:

- **Fila e worker separados (com Redis ou banco):** sobreviveriam a um reinício da aplicação, o que o enunciado deixa fora de escopo, ao custo de dois serviços a mais e de seus ADRs.
- **Streaming do progresso (SSE):** manteria a conexão aberta durante toda a geração, e o resultado continuaria sendo útil só no fim.
- **Síncrono com timeout maior na borda:** proibido (`edge/` não pode ser alterado).

### F4, extração de dados do pedido (`POST /tickets/extraction`): síncrono

Características do contrato: saída de dois campos (`order_number`, `product`), ~11 tokens. Ela alimenta uma automação sem revisão humana.

1. **Alguém está esperando agora?** Sim: o fluxo que processa o ticket precisa dos dados para seguir.
2. **Cabe no orçamento de latência?** Sim: 1,08 s em média com `large` (máximo 1,23 s). Com o primário travado, o fallback técnico responde em ~5,2 s; sem nenhum `large`, o erro explícito sai em 8,1 s.
3. **É consumível aos poucos?** Não: um número de pedido parcial não tem uso.

Implementação: igual à F1 (timeout de 13 s na aplicação, 4 s por tentativa no gateway), mas sem modelo fraco na cadeia ([0004](0004-politica-de-fallback.md)): sem `large` disponível, `503` explícito.

## Justificativa

O modo segue a forma do contrato. Saídas curtas e consumidas inteiras, com latência bem abaixo do limite, ficam síncronas (F1, F4): é o modo mais simples e sem estado. Texto longo lido por uma pessoa enquanto chega vai em streaming (F2). Trabalho longo, agregado e sem alguém bloqueado vai para Request-Reply (F3). O estado da F3 ficou em memória porque o requisito não pede sobreviver a reinícios, e assim não surge nenhum serviço novo.

## Consequências

Positivas:

- Nenhuma feature depende de uma resposta longa sem bytes: a borda nunca chega aos 30 s sem dados.
- A F2 mostra texto em menos de 1 s; a F3 do mês, que na v1 nunca chegava, fica disponível em ~30 s.
- F1 e F4 seguem simples e sem estado.

Negativas:

- A F2 só faz fallback antes do primeiro trecho ([0004](0004-politica-de-fallback.md)). O cliente precisa tratar os eventos `end` e `error`, e o fechamento da conexão pelo cliente não cancela a geração no provider (fora de escopo).
- A F3 passa a ter estado:
  - as tarefas vivem na memória do processo e se perdem num reinício da `app`;
  - o registro de tarefas não expira;
  - não há deduplicação de pedidos iguais (fora de escopo).
- Lotes da F3 já em andamento quando a tarefa falha continuam até terminar no gateway, e as chamadas deles ainda aparecem em `/admin/calls` e no gasto da chave.
- O contrato da F2 e da F3 mudou em relação à v1. Os testes de caracterização dessas features foram atualizados na `main`; as tags `v1-coupled` e `v2-decoupled` guardam o contrato antigo.

## Evidências observadas

Medido em 2026-12-10, pela borda (`localhost:8000`), em `tests/flows/` (17 testes), `tests/characterization/` (30 testes, contrato novo na `main`) e com `curl`:

| Verificação | Resultado |
|---|---|
| F1 | `200` em 1,10 a 1,15 s |
| F2, normal | `Content-Type: text/event-stream`; primeiro trecho em 0,83 s; total 16,4 s; 606 trechos chegando ao longo da geração (o teste exige chegadas em pelo menos 10 segundos distintos); `event: end` |
| F2, Anthropic em `midstream_error` | `200`, parte do texto e `event: error` em 4,7 s |
| F2, os dois providers em `error_500` | `503` JSON antes do stream, em ~8 s |
| F3, mês inteiro | `202` em 0,006 s; `303` em ~30 s; `total_tickets` 5000; 34 chamadas `topics`, todas `200` |
| F3, os dois providers em `error_500` | `failed` com `"reason": "topics-report: gateway respondeu 500"` em 7,6 s |
| F3, os dois providers em `timeout` | `failed` em ~45 s (o teste exige até 60 s) |
| F4, normal | `200` em ~1,2 s |
| F1 e F4, primário em `timeout` | `200` via fallback técnico em ~5,1 a 5,2 s |
| F4, os dois `large` em `timeout` | `503` explícito em 8,1 s, sem chamada ao mini |

Nenhuma dessas verificações terminou em `504`. A suíte completa (caracterização, gateway, fluxos e métrica) passou com 105 testes e 1 ignorado.
