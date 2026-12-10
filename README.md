# Helpdesk com IA: da integração frágil à arquitetura resiliente

Solução do desafio "Da integração frágil à arquitetura resiliente: IA em produção num helpdesk". A aplicação recebida (tag `v1-coupled`) foi medida, caracterizada por testes, refatorada para trás de um AI Gateway (tag `v2-decoupled`) e evoluída na `main` com governança, resiliência e um modo de execução por feature. O enunciado original está no commit base: `git show a1aedd7:README.md`.

**Sumário:**

1. [Visão geral](#visão-geral)
2. [Diagnóstico da v1](#diagnóstico-da-v1)
3. [Como rodar](#como-rodar)
4. [Fluxos: modo de execução de cada feature](#fluxos-modo-de-execução-de-cada-feature)
5. [Capacidades lógicas](#capacidades-lógicas)
6. [Modelos primários e fallback técnico](#modelos-primários-e-fallback-técnico)
7. [Tentativas por destino](#número-máximo-de-tentativas-por-destino)
8. [Fallback com modelo mini](#fallback-com-modelo-mini-sem-nenhum-large)
9. [Cenários de falha](#cenários-de-falha)
10. [Troca de modelo](#troca-de-modelo-sem-reiniciar-a-app)
11. [Roteiro de governança](#roteiro-de-governança)
12. [Métrica](#métrica-de-acoplamento)
13. [Mapa de decisões](#mapa-de-decisões-adrs)
14. [Estrutura do repositório e marcos no git](#estrutura-do-repositório-e-marcos-no-git)

## Visão geral

O helpdesk tem quatro features de IA:

- F1: classificar um ticket;
- F2: sugerir uma resposta;
- F3: gerar o relatório de tópicos de um período;
- F4: extrair os dados do pedido.

A aplicação (`app`, FastAPI) não conhece provider, modelo nem credencial. Cada feature pede uma **capacidade lógica** (`ticket-classification`, `reply-suggestion`, `topics-report`, `order-extraction`) por uma porta (`LLMGateway`) com uma chave virtual do próprio gateway. O **AI Gateway** (`gateway`, LiteLLM Proxy) decide o modelo físico por configuração e concentra credenciais dos providers, preços, orçamento, limite de requisições, timeout, retry e fallback. Cada feature roda no modo que o contrato dela pede: F1 e F4 síncronas, F2 em streaming SSE, F3 em Asynchronous Request-Reply.

**Quando um provider cai** (5xx ou 429), o gateway tenta mais uma vez no mesmo modelo, com backoff, e então passa para o `large` equivalente do outro provider. A resposta é a mesma, porque os dois `large` são equivalentes. **Quando os dois `large` caem**, F1, F2 e F3 respondem com um modelo `mini`; a F4 falha explicitamente com `503`, porque o mini erra o número do pedido sem sinal de erro. **Quando um provider trava**, cada tentativa tem timeout, sem retry, e a cadeia segue para o próximo destino. As features síncronas respondem em até 15 s, a F2 cede ao fallback em ~4 s, e um relatório que não consegue terminar chega a `failed` em até 60 s. Nenhum desses casos termina em `504` da borda.

### Arquitetura

```mermaid
flowchart LR
  C[cliente] -->|localhost:8000| E[edge<br/>nginx]
  E --> A[app<br/>FastAPI :8080]
  A -->|capacidade lógica +<br/>chave virtual| G[gateway<br/>LiteLLM :4000]
  G --> DB[(gateway-db<br/>Postgres)]
  G -->|OpenAI / Anthropic| P[provider-fake<br/>:8090]
```

| Serviço | Imagem / build | Redes | Porta no host | Papel |
|---|---|---|---|---|
| `edge` | `nginx:1.27-alpine` (`edge/`, não alterado) | `frontend` | 8000 | borda; encerra com `504` após 30 s sem byte do upstream |
| `app` | `./app` (Python 3.12, FastAPI) | `frontend` | — | o helpdesk; só conhece `GATEWAY_URL` e `GATEWAY_API_KEY` |
| `gateway` | `ghcr.io/berriai/litellm:v1.102.1` + `gateway/` | `frontend`, `backend` | 4000 | capacidades, credenciais, resiliência, governança |
| `gateway-db` | `postgres:16-alpine` | `backend` | — | chaves virtuais, orçamento e gasto por chave ([ADR 0006](docs/adr/0006-banco-do-gateway.md)) |
| `provider-fake` | `./provider-fake` (não alterado) | `backend` | 8090 | providers simulados e `/admin` (falhas e registro de chamadas) |

A `app` está só na rede `frontend`: ela não resolve nem alcança o `provider-fake`. Toda chamada a modelo passa pelo gateway. As chaves dos providers (`FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY`) chegam só ao `gateway` (e ao próprio `provider-fake`, que as valida). O serviço `app` não tem `env_file`.

Dentro da `app` (`app/helpdesk/`):

```mermaid
flowchart TD
  main["main.py<br/>rotas HTTP + ponto de composição"] --> features["classification.py · suggestion.py<br/>extraction.py · report.py"]
  main --> llm["llm.py<br/>GatewayLLM (SDK openai)"]
  features --> ports["ports.py<br/>LLMGateway (Protocol), GatewayError"]
  llm --> ports
  features --> schemas["schemas.py<br/>contrato HTTP (pydantic)"]
  features -.report.-> tickets["tickets.py<br/>lê data/tickets.jsonl"]
```

- `llm.py` é o **único** componente que chama o gateway (SDK `openai` com `base_url=http://gateway:4000` e `max_retries=0`), e só `main.py` o importa.
- As features dependem da porta `ports.LLMGateway` (`complete` e `stream`) e recebem o adaptador por parâmetro.
- `main.py` cria um adaptador por modo de execução, cada um com o timeout do modo (`config.py`): 13 s para F1/F4, 14 s por trecho para F2 e 50 s por lote para F3.

## Diagnóstico da v1

> **Onde rodar estes comandos:** as quatro dores são da aplicação recebida. Para reproduzi-las, suba a tag `v1-coupled` (com a árvore de trabalho limpa):
>
> ```bash
> git checkout v1-coupled
> cp .env.example .env
> docker compose up -d --build --wait --remove-orphans
> ```
>
> Para voltar à versão final, recrie o `.env`: o da v1 não tem as chaves do gateway.
>
> ```bash
> git checkout main
> cp .env.example .env
> docker compose up -d --build --wait --remove-orphans
> ```
>
> Os números de linha citados em "Arquivo e trecho responsável" referem-se ao código da tag `v1-coupled`. Na `main`, o comportamento é o descrito nas outras seções deste README.

Diagnóstico da aplicação recebida (`app/` idêntico ao commit base `a1aedd7`), exercitada sempre pela borda (`localhost:8000`) e conferida no `/admin/calls` do provider simulado. Executado em 2026-12-10 (Docker Desktop no Windows, `curl` no WSL). Horários de `/admin/calls` em UTC.

Convenções dos comandos: `curl` em bash (WSL ou Git Bash); no PowerShell, use `curl.exe` e troque as aspas simples do corpo JSON por `\"`. Antes de cada cenário, `curl -s -X POST localhost:8090/admin/reset` limpa os modos de falha e o registro de chamadas.

Padrões dos SDKs na imagem da `app`, que valem porque `app/helpdesk/llm.py:8-9` não configura timeout nem retries:

```
$ docker compose exec app python -c "import openai, anthropic; print(openai.__version__, openai.DEFAULT_TIMEOUT, openai.DEFAULT_MAX_RETRIES); print(anthropic.__version__, anthropic.DEFAULT_TIMEOUT, anthropic.DEFAULT_MAX_RETRIES)"
3.19.0 Timeout(connect=5.0, read=600, write=600, pool=600) 2
1.8.0 Timeout(connect=5.0, read=600, write=600, pool=600) 2
```

Ou seja: até 600 s de espera por leitura e 2 retries (3 tentativas) por chamada, contra 30 s de paciência da borda.

### Dor 1: o relatório mensal de temas nunca termina

**Problema identificado.** A F3 processa os 5.000 tickets do mês em 34 lotes de 150, chamando o modelo **um lote depois do outro, dentro da requisição HTTP síncrona**. A borda encerra a requisição quando passa 30 s sem receber byte do upstream. A aplicação não percebe que o cliente desistiu e continua chamando o provider.

**Comando utilizado.**

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -w '\nF3 status=%{http_code} tempo=%{time_total}s\n' \
  -X POST localhost:8000/reports/topics -H 'Content-Type: application/json' \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}'
# logo após o 504 e, depois, a cada 30 s até a última chamada terminar:
curl -s 'localhost:8090/admin/calls?last=100'
```

**Resultado observado.** A borda devolveu a página HTML `504 Gateway Time-out` do nginx. O relatório não chegou ao cliente. A aplicação continuou processando os lotes por mais ~5 minutos depois do 504.

**Status HTTP.** `504` (borda).

**Tempo medido.** `30.03 s` até o 504. As chamadas `topics` ao provider foram de 18:05:09 (início da 1ª) a ~18:10:41 (fim da 34ª, iniciada às 18:10:32 e com `duration_ms` 8.677), ou seja, ~5 min 32 s de trabalho para uma requisição já encerrada aos 30 s.

**Evidências do `/admin/calls`.** Contagem de chamadas `task=topics` (todas `anthropic` / `claude-fake-large`, `stream: false`):

| Momento (UTC) | Chamadas `topics` | Em andamento (`duration_ms: null`) |
|---|---|---|
| 18:05:39 (logo após o 504) | 4 | 1 |
| 18:06:39 | 10 | 1 |
| 18:08:09 | 19 | 1 |
| 18:09:39 | 28 | 1 |
| 18:10:40 | 34 | 1 |
| 18:11:10 | 34 | 0 |

Primeira e última chamada registradas:

```json
{"ts": "2026-12-10T18:05:09.532+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "topics", "stream": false, "status": 200, "input_tokens": 6711, "output_tokens": 361, "duration_ms": 9827}
{"ts": "2026-12-10T18:10:32.276+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "topics", "stream": false, "status": 200, "input_tokens": 2225, "output_tokens": 315, "duration_ms": 8677}
```

Soma das 34 chamadas: 222.114 tokens de entrada e 12.162 de saída. Só 4 das 34 começaram antes do 504; as outras 30 foram pagas depois que o cliente já tinha recebido o erro.

**Arquivo e trecho responsável.**

- `app/helpdesk/report.py:15-18`: laço sequencial sobre os lotes, com uma chamada bloqueante `llm.call_anthropic(config.REPORT_MODEL, "topics", content)` por lote.
- `app/helpdesk/config.py:18`: `TICKETS_PER_CALL = 150` (o 1º lote do mês registrou 6.711 tokens de entrada, perto da janela de 8.000 do modelo; o lote não pode crescer).
- `app/helpdesk/main.py:30-32`: rota `def` síncrona, que devolve o relatório no corpo da resposta.
- `edge/nginx.conf:21`: `proxy_read_timeout 30s` (fora do nosso controle; não pode ser alterado).

**Consequência arquitetural.** O trabalho de minutos está preso ao ciclo de vida de uma requisição HTTP que a borda mata aos 30 s. O modo de execução síncrono é incompatível com a carga da F3, e não há estado nem identificador de tarefa para entregar o resultado depois. Desistir não é cancelar: os tokens continuam sendo gastos para uma resposta que ninguém vai receber.

### Dor 2: a sugestão de resposta deixa o atendente olhando uma tela parada

**Problema identificado.** A F2 gera uma saída longa e só devolve a resposta quando o texto está completo. O atendente não vê nenhum trecho até o fim da geração.

**Comando utilizado.**

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -N -w '\nstatus=%{http_code} primeiro_byte=%{time_starttransfer}s total=%{time_total}s\n' \
  -X POST localhost:8000/tickets/reply-suggestion -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s 'localhost:8090/admin/calls?last=5'
```

**Resultado observado.** O JSON `{"ticket_id": "TK-00042", "suggestion": "..."}` chegou inteiro, de uma vez. O primeiro byte e o fim da resposta chegaram praticamente no mesmo instante: nada é exibido durante ~16 s.

**Status HTTP.** `200`.

**Tempo medido.** `primeiro_byte=15.976916s total=15.976983s`.

**Evidências do `/admin/calls`.**

```json
{"ts": "2026-12-10T17:59:01.948+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest", "stream": false, "status": 200, "input_tokens": 19, "output_tokens": 606, "duration_ms": 15951}
```

`stream: false` e 606 tokens de saída a 40 tokens/s explicam os ~16 s. Para comparação, na mesma rodada, F1 e F4 levaram `1.12 s` e `1.08 s` pela borda.

**Arquivo e trecho responsável.**

- `app/helpdesk/llm.py:20-26`: `anthropic_client.messages.create(...)` sem streaming; devolve `response.content[0].text` só no fim.
- `app/helpdesk/suggestion.py:6`: a feature espera o texto inteiro.
- `app/helpdesk/main.py:20-22`: rota síncrona com o resultado no corpo JSON.

**Consequência arquitetural.** A espera percebida é igual ao tempo total de geração. A feature é consumível aos poucos (o atendente começa a ler assim que o texto aparece), mas o contrato síncrono impede isso. Os ~16 s também ficam acima do limite de 15 s para resposta síncrona, e a chamada não tem timeout próprio (vale o de 600 s do SDK).

### Dor 3: com um provider fora do ar ou travado, parte do helpdesk para

**Problema identificado.** Cada feature está amarrada a um único provider (F1 e F4 na OpenAI, F2 e F3 na Anthropic), sem fallback e sem timeout próprio. Quando um provider falha, as features dele falham, mesmo com o outro provider saudável. Quando ele trava, a requisição fica presa até a borda devolver `504`, e a aplicação continua esperando e repetindo a chamada por minutos.

**Comando utilizado.**

```bash
# (a) provider fora do ar
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' \
  -d '{"provider": "anthropic", "mode": "error_500"}'
curl -s -w '\nstatus=%{http_code} tempo=%{time_total}s\n' -X POST localhost:8000/tickets/reply-suggestion \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'
curl -s -w '\nstatus=%{http_code} tempo=%{time_total}s\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'
curl -s 'localhost:8090/admin/calls?last=10'

# (b) provider travado: F2 em segundo plano e, 3 s depois, F1
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' \
  -d '{"provider": "anthropic", "mode": "timeout"}'
curl -s -w '\nF2 status=%{http_code} tempo=%{time_total}s\n' -X POST localhost:8000/tickets/reply-suggestion \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}' &
sleep 3
curl -s -w '\nF1 status=%{http_code} tempo=%{time_total}s\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'
wait
curl -s 'localhost:8090/admin/calls?last=10'   # logo após o 504
sleep 290
curl -s 'localhost:8090/admin/calls?last=10'   # ~5 min depois
```

**Resultado observado.**

- (a) F2: corpo `Internal Server Error`, sem fallback. O log da `app` mostra `anthropic.InternalServerError: Error code: 500`. F1, no mesmo instante: `{"ticket_id":"TK-00042","category":"delivery","priority":"medium"}`. A metade do helpdesk que depende da Anthropic parou; a outra seguiu.
- (b) F2: página HTML `504 Gateway Time-out` do nginx. F1, durante a trava: `200` normal. Depois do 504, a aplicação continuou esperando o provider e, ao fim dos 300 s da primeira tentativa, **disparou um retry** da mesma chamada.

**Status HTTP.** (a) F2 `500`, F1 `200`. (b) F2 `504` (borda), F1 `200`.

**Tempo medido.** (a) F2 `1.39 s`, F1 `1.11 s`. (b) F2 `30.03 s`, F1 `1.12 s`.

**Evidências do `/admin/calls`.**

(a) Três tentativas da F2 na Anthropic (1 chamada + 2 retries do SDK) e nenhuma chamada a outro provider:

```json
{"ts": "2026-12-10T17:59:25.269+00:00", "provider": "openai",    "model": "gpt-fake-large",    "task": "classify", "status": 200, "duration_ms": 1102}
{"ts": "2026-12-10T17:59:25.256+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest",  "status": 500, "duration_ms": 0}
{"ts": "2026-12-10T17:59:24.313+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest",  "status": 500, "duration_ms": 0}
{"ts": "2026-12-10T17:59:23.877+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest",  "status": 500, "duration_ms": 0}
```

(b) Logo após o 504 (18:00:19), a chamada da F2 seguia aberta no provider:

```json
{"ts": "2026-12-10T17:59:49.266+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest", "stream": false, "status": 504, "duration_ms": null}
```

~5 min depois (18:05:09), a primeira tentativa tinha terminado após 300 s e o SDK já tinha aberto uma **segunda**, de novo presa:

```json
{"ts": "2026-12-10T18:04:49.725+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest", "stream": false, "status": 504, "duration_ms": null}
{"ts": "2026-12-10T17:59:49.266+00:00", "provider": "anthropic", "model": "claude-fake-large", "task": "suggest", "stream": false, "status": 504, "duration_ms": 300001}
```

Com 2 retries do SDK, uma única requisição da F2 pode prender uma thread da aplicação por até ~15 min (3 × 300 s), embora o cliente tenha desistido aos 30 s.

**Arquivo e trecho responsável.**

- `app/helpdesk/config.py:9-13`: provider e modelo fixos por feature.
- `app/helpdesk/classification.py:11`, `extraction.py:12`: `llm.call_openai(...)`; `suggestion.py:6`, `report.py:18`: `llm.call_anthropic(...)`. A feature escolhe o provider pelo nome da função, sem destino alternativo.
- `app/helpdesk/llm.py:8-9`: clientes dos SDKs criados sem `timeout` e sem `max_retries`, portanto com 600 s de leitura e 2 retries.
- `app/helpdesk/main.py:15-32`: rotas `def` executadas no threadpool do FastAPI; cada requisição presa ocupa uma thread enquanto o SDK espera.

**Consequência arquitetural.** A disponibilidade de cada feature é exatamente a disponibilidade de um provider. Não existe destino alternativo nem limite de tempo menor que o da borda. Uma falha imediata vira 3 chamadas cobradas pelo provider, e uma trava segura threads e conexões por muito mais tempo do que alguém ainda espera a resposta.

### Dor 4: trocar o modelo de uma feature exige mudar código e reconstruir a aplicação

**Problema identificado.** O nome do modelo físico de cada feature é uma constante no código-fonte, copiada para dentro da imagem no build. Não há variável de ambiente nem configuração externa que o altere.

**Comando utilizado.**

```bash
# 1. onde o modelo está definido, no repositório e dentro da imagem em execução
grep -n "_MODEL" app/helpdesk/config.py
docker compose exec app grep -n "_MODEL =" /srv/helpdesk/config.py
# 2. o que a configuração lê do ambiente, e o que o container recebe
grep -n "environ" app/helpdesk/config.py
docker compose exec app env | grep -iE "model|FAKE_"
# 3. troca temporária (requisito 1 permite; desfeita antes da tag v1-coupled)
sed -i 's/^CLASSIFICATION_MODEL = "gpt-fake-large"/CLASSIFICATION_MODEL = "gpt-fake-mini"/' app/helpdesk/config.py
curl -s -X POST localhost:8090/admin/reset
time docker compose up -d --build app
docker compose up -d --wait app
curl -s -w ' status=%{http_code} tempo=%{time_total}s\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'
curl -s 'localhost:8090/admin/calls?last=1'
# reversão
git checkout -- app/ && git diff --quiet a1aedd7 -- app/
docker compose build app && docker compose up -d --wait app
docker compose exec app grep -n CLASSIFICATION_MODEL /srv/helpdesk/config.py
```

**Resultado observado.**

- Passo 1: os quatro modelos são literais, iguais no repositório e na imagem:
  ```
  10:CLASSIFICATION_MODEL = "gpt-fake-large"
  11:EXTRACTION_MODEL = "gpt-fake-large"
  12:SUGGESTION_MODEL = "claude-fake-large"
  13:REPORT_MODEL = "claude-fake-large"
  ```
- Passo 2: a configuração só lê do ambiente as chaves dos providers (`3:OPENAI_API_KEY = os.environ["FAKE_OPENAI_KEY"]`, `4:ANTHROPIC_API_KEY = os.environ["FAKE_ANTHROPIC_KEY"]`). O container `app` não tem nenhuma variável com `MODEL`, mas recebe as duas chaves: `FAKE_ANTHROPIC_KEY=sk-ant-fake-0001` e `FAKE_OPENAI_KEY=sk-fake-openai-0001`.
- Passo 3: só depois de editar o código **e** reconstruir a imagem, a F1 passou a usar o modelo novo. O corpo da resposta foi o mesmo (`{"ticket_id":"TK-00042","category":"delivery","priority":"medium"}`, já que a tarefa `classify` dá a mesma saída nos dois tamanhos), mas o tempo caiu para 0,46 s. Depois do `git checkout -- app/`, a imagem precisou ser reconstruída de novo para voltar ao `gpt-fake-large`. Ou seja, são dois builds e dois reinícios da `app` para testar e desfazer a troca de um modelo.

**Status HTTP.** F1 `200` antes e depois da troca.

**Tempo medido.** `docker compose up -d --build app`: 15,2 s (com cache das dependências); até a `app` ficar saudável de novo: 27,5 s desde o início do build. F1 com o `mini`, pela borda: `0.46 s` (contra `1.12 s` com o `large`).

**Evidências do `/admin/calls`.** Todas as chamadas da F1 neste diagnóstico (e as 5 da suíte de caracterização) foram para o modelo fixado no código:

```json
{"ts": "2026-12-10T17:58:59.763+00:00", "provider": "openai", "model": "gpt-fake-large", "task": "classify", "stream": false, "status": 200, "input_tokens": 19, "output_tokens": 11, "duration_ms": 1076}
```

Passo 3: depois do rebuild, a mesma chamada foi para o modelo novo:

```json
{"ts": "2026-12-10T18:45:42.714+00:00", "provider": "openai", "model": "gpt-fake-mini", "task": "classify", "stream": false, "status": 200, "input_tokens": 11, "output_tokens": 12, "duration_ms": 381}
```

Depois da reversão e do novo build, a suíte de caracterização voltou a passar (30/30) e as chamadas da F1 voltaram para `gpt-fake-large`.

**Arquivo e trecho responsável.**

- `app/helpdesk/config.py:10-13`: `CLASSIFICATION_MODEL`, `EXTRACTION_MODEL`, `SUGGESTION_MODEL`, `REPORT_MODEL` como literais.
- `app/Dockerfile:6`: `COPY helpdesk ./helpdesk`, o código (e o nome do modelo) fica dentro da imagem.
- `compose.yaml:20`: `env_file: .env` entrega as chaves dos providers ao serviço `app`.

**Consequência arquitetural.** A aplicação depende de um detalhe concreto e volátil, o modelo físico, em vez de uma capacidade lógica. Uma decisão de custo ou qualidade, que é de configuração, vira mudança de código, build e deploy. Junto com as chaves e o formato da API de cada provider também dentro de `app/`, é o acoplamento que o gateway deve inverter.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.10+ (para testes e scripts).

Os comandos são para bash (Linux, macOS, WSL ou Git Bash). No PowerShell, use `curl.exe` no lugar de `curl` e escape as aspas do corpo JSON (`\"`).

### Subida

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -s localhost:8000/health          # {"status":"ok"}
```

A subida não exige nenhum passo manual. O `gateway` espera o `gateway-db`, aplica as migrações do LiteLLM e cria as chaves virtuais de `gateway/keys.json` (`gateway/start.sh` → `gateway/bootstrap_keys.py`). Ele só fica saudável quando a chave da aplicação existe, e a `app` só sobe depois disso.

Variáveis do `.env.example`:

| Variável | Quem recebe | Uso |
|---|---|---|
| `FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY` | `gateway`, `provider-fake` | chaves dos providers simulados |
| `LITELLM_MASTER_KEY` | `gateway` | administração do gateway (nunca chega à `app`) |
| `GATEWAY_APP_KEY` | `gateway` (bootstrap) e `app` (como `GATEWAY_API_KEY`) | chave virtual da aplicação |
| `GOV_BUDGET_KEY`, `GOV_RPM_KEY` | `gateway` (bootstrap) | chaves do roteiro de governança |

### Testes

As suítes usam a pilha no ar e chamam tudo pela borda (`localhost:8000`). A dependência é a mesma nas três suítes (pytest e httpx):

```bash
pip install -r tests/characterization/requirements.txt
```

| Suíte | Comando | O que verifica | Duração medida |
|---|---|---|---|
| Caracterização | `python -m pytest tests/characterization` | corpo inteiro das respostas das 4 features e as entradas inválidas (30 testes) | ~55 s |
| Gateway | `python -m pytest tests/gateway` | fallback, backoff, `Retry-After`, timeout, tabela de mini, orçamento, limite, chaves, large × mini, tudo provado por `/admin/calls` (24 testes) | ~2 min |
| Fluxos | `python -m pytest tests/flows` | contratos e tempos de cada modo de execução pela borda (17 testes) | ~3,5 min |
| Métrica | `python -m pytest metrics/tests` | a régua do script em pacotes sintéticos (35 testes) | < 1 s |

Tudo de uma vez (2026-12-10: `105 passed, 1 skipped` em 6 min 34 s):

```bash
python -m pytest tests/characterization tests/gateway tests/flows metrics/tests
```

Observações:

- **Teste ignorado:** é o que confere a v1 com o cálculo manual. Ele só roda apontando para um checkout da tag:

  ```bash
  git worktree add ../v1 v1-coupled
  V1_PATH=../v1/app/helpdesk python -m pytest metrics/tests     # 35 passed
  git worktree remove ../v1
  ```

- **Modos de falha:** `tests/gateway` e `tests/flows` ligam modos de falha no provider simulado e chamam `POST /admin/reset` antes e depois de cada teste. Não rode outra coisa contra o provider ao mesmo tempo.
- **Caracterização na `main`:** os testes da F2 e da F3 seguem o contrato novo (SSE e Request-Reply), com o mesmo conteúdo fixado em `tests/characterization/golden/`. Nas tags `v1-coupled` e `v2-decoupled` fica a versão síncrona original, igual nas duas (`git diff v1-coupled v2-decoupled -- tests/characterization/` vazio).
- **URLs:** podem ser trocadas com `HELPDESK_URL`, `PROVIDER_URL` e `GATEWAY_URL`.

### Métrica

`metrics/measure.py` (só biblioteca padrão, análise estática com `ast`) mede Ca, Ce, I, A e D de cada módulo de uma pasta `app/helpdesk/`. Ele grava `metrics/results/<nome>.csv` (cabeçalho `component,ca,ce,i,a,d`) e `metrics/results/<nome>.svg` (gráfico A × I com a Main Sequence e as zonas):

```bash
python metrics/measure.py app/helpdesk --name main
```

Para medir as tags, rode o script da `main` sobre um checkout de cada uma (o resultado é gravado em `metrics/results/` da `main`):

```bash
git worktree add ../v1 v1-coupled
python metrics/measure.py ../v1/app/helpdesk --name v1-coupled
git worktree remove ../v1

git worktree add ../v2 v2-decoupled
python metrics/measure.py ../v2/app/helpdesk --name v2-decoupled
git worktree remove ../v2
```

Conferido em 2026-12-10: as três medições reproduzem, byte a byte, os CSV e SVG versionados. As interpretações da régua estão no topo de `metrics/measure.py`; a leitura dos resultados, em [Métrica de acoplamento](#métrica-de-acoplamento).

### Scripts de demonstração

| Comando | O que mostra |
|---|---|
| `python scripts/demo_gateway.py tudo` | provoca cada falha no provider e imprime as chamadas de `/admin/calls`. Subcomandos: `fallback` (primário de cada feature em `error_500`), `sem-large` (os dois `large` em `error_500`), `timeout` (primário da F1 travado), `governanca` (recusa por orçamento e por limite). ~2 min. |
| `python scripts/model_matrix.py` | matriz large × mini derivada do código do `provider-fake` (somente leitura, offline), sobre os 5.000 tickets: igualdade das saídas, tokens, latência e custo por tarefa. É a evidência do [ADR 0004](docs/adr/0004-politica-de-fallback.md). ~1 min. |

## Fluxos: modo de execução de cada feature

Decisões e árvore de decisão no [ADR 0007](docs/adr/0007-modos-de-execucao.md). Entradas inválidas continuam recebendo os mesmos `422` da v1 nas 4 features, inclusive o período invertido da F3, que é recusado já no pedido, sem criar tarefa.

| Feature | Rota | Modo | Como consumir |
|---|---|---|---|
| F1 | `POST /tickets/classification` | síncrono | `200` com o resultado no corpo |
| F2 | `POST /tickets/reply-suggestion` | streaming SSE | ler os eventos até `end` (sucesso) ou `error` (falha no meio) |
| F3 | `POST /reports/topics` | Asynchronous Request-Reply | `202` + `Location`; consultar o status até o `303`; seguir para o resultado |
| F4 | `POST /tickets/extraction` | síncrono | `200` com o resultado no corpo |

### F1: classificação (síncrona)

```bash
curl -s -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
# {"ticket_id":"TK-00042","category":"delivery","priority":"high"}
```

Timeout de 13 s na `app` e de 4 s por tentativa no gateway. Se a cadeia se esgota: `503 {"detail": "Capacidade de IA indisponível (ticket-classification: ...)"}`.

### F2: sugestão de resposta (streaming SSE)

```bash
curl -N -X POST localhost:8000/tickets/reply-suggestion -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
```

```
data: {"chunk": "Olá!"}

data: {"chunk": " Sin"}

...
event: end
data: {"ticket_id": "TK-00042"}
```

- `200` com `Content-Type: text/event-stream` e `Cache-Control: no-cache`. A `app` também envia `X-Accel-Buffering: no`, que faz o nginx da borda repassar cada trecho sem acumular. O nginx consome esse header, e ele não chega ao cliente.
- **Falha no meio do stream:** depois do primeiro trecho, o status já foi enviado. A falha chega como `event: error` com `data: {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}`, e o stream termina.
- **Falha antes do primeiro trecho** (campo adicional ao contrato sugerido): a `app` espera o primeiro trecho do gateway antes de responder. Se a cadeia se esgota antes disso, nada foi enviado, e a resposta é `503 {"detail": "Capacidade de IA indisponível (reply-suggestion: ...)"}` em JSON.
- **Timeouts:** 14 s por espera de trecho na `app`; no gateway, `stream_timeout` de 4 s até o primeiro byte e entre bytes.

### F3: relatório de tópicos (Asynchronous Request-Reply)

```bash
LOC=$(curl -s -D - -o /dev/null -X POST localhost:8000/reports/topics -H 'Content-Type: application/json' \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}' | tr -d '\r' | awk 'tolower($1) == "location:" {print $2}')
echo "$LOC"                        # /reports/topics/status/<id>
curl -si "localhost:8000$LOC"      # 200 {"state":"running","progress":"1800/5000"} + Retry-After: 5
curl -si "localhost:8000$LOC"      # quando concluído: 303 See Other + Location: /reports/topics/<id>
curl -sL "localhost:8000$LOC"      # segue o 303: {"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[...]}
```

| Requisição | Resposta |
|---|---|
| `POST /reports/topics` | `202 Accepted`, `Location: /reports/topics/status/<id>`, `Retry-After: 5`, corpo `{"state": "pending"}` (ou `"running"` se a tarefa já começou) |
| `GET /reports/topics/status/<id>` | `200 {"state": "pending"}` ou `200 {"state": "running", "progress": "<tickets processados>/<total>"}` (`progress` aparece quando o total do período já é conhecido), com `Retry-After: 5` |
| | `200 {"state": "failed", "reason": "topics-report: gateway respondeu 500"}` quando falha |
| | `303 See Other`, `Location: /reports/topics/<id>` quando está `done` |
| `GET /reports/topics/<id>` | `200` com o relatório; `409 {"detail": "Relatório ainda não concluído", "status": "<url de status>"}` antes do `done` |
| id desconhecido (nas duas URLs) | `404 {"detail": "Relatório não encontrado"}` |

Como funciona: a tarefa roda em segundo plano dentro do próprio serviço `app` (`ReportJobs` em `app/helpdesk/report.py`), sem fila, worker ou banco extra.

- **Estado em memória:** um reinício da `app` perde as tarefas, o que o enunciado deixa fora de escopo.
- **Paralelismo:** até 2 relatórios ao mesmo tempo, cada um com até 12 lotes de 150 tickets em andamento.
- **Agregação:** segue a ordem dos lotes, então o resultado não depende de qual lote termina primeiro.
- **Falha:** o primeiro lote que falha leva a tarefa a `failed`, e os lotes ainda não iniciados são descartados.
- **Timeout:** cada lote tem timeout de 50 s, acima dos 45 s do pior caso do gateway. Toda tarefa termina em `done` ou `failed`.

### F4: extração de dados do pedido (síncrona)

```bash
curl -s -X POST localhost:8000/tickets/extraction -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00036", "text": "Tenho aqui a nota fiscal 927477. Recebi o tapete de yoga e o aparelho não liga, pedido nº 389511."}'
# {"ticket_id":"TK-00036","order_number":"#389511","product":"tapete de yoga"}
```

Timeout de 13 s na `app` e de 4 s por tentativa no gateway, sem modelo mini na cadeia. Sem `large` disponível: `503 {"detail": "Capacidade de IA indisponível (order-extraction: ...)"}`.

### Medições pela borda

Medido em 2026-12-10, com o provider em modo normal salvo indicação (`tests/flows/` e `curl`):

| Verificação | Resultado |
|---|---|
| F1 | `200` em 1,10–1,15 s (exigido: até 3 s) |
| F2, primeiro trecho / total | 0,83 s / 16,4 s; 606 trechos chegando ao longo da geração; `event: end` |
| F2, Anthropic em `midstream_error` | `200`, parte do texto e `event: error` em 4,7 s |
| F2, os dois providers em `error_500` | `503` em JSON, antes do stream, em ~8 s |
| F3, mês inteiro | `202` em 0,006 s; `303` em ~30 s; `total_tickets` 5000; 34 chamadas `topics` em `/admin/calls`, todas `200` |
| F3, os dois providers em `error_500` | `failed` com o motivo em 7,6 s |
| F3, os dois providers em `timeout` | `failed` em ~45 s (exigido: até 60 s) |
| F4 | `200` em ~1,2 s |
| F1 e F4, primário em `timeout` | `200` via fallback técnico em ~5,1–5,2 s |
| F4, os dois `large` em `timeout` | `503` explícito em 8,1 s, sem chamada ao mini |

Nenhuma dessas verificações terminou em `504`.

## Capacidades lógicas

A aplicação só conhece estes nomes (constante `CAPABILITY` de cada feature). O mapeamento para modelos físicos fica em `gateway/config.yaml` ([ADR 0002](docs/adr/0002-capacidades-logicas.md)).

| Capacidade lógica | Feature | Módulo | Modelo primário | Fallback técnico | Política com modelo fraco | Máx. de tentativas por destino |
|---|---|---|---|---|---|---|
| `ticket-classification` | F1 | `classification.py` | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | aceita: `anthropic/claude-fake-mini` | 2 (5xx/429) · 1 (timeout) |
| `reply-suggestion` | F2 | `suggestion.py` | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | aceita: `openai/gpt-fake-mini` | 2 (5xx/429) · 1 (timeout) |
| `topics-report` | F3 | `report.py` | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | aceita: `openai/gpt-fake-mini` | 2 (5xx/429) · 1 (timeout) |
| `order-extraction` | F4 | `extraction.py` | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | **não**: falha explícita | 2 (5xx/429) · 1 (timeout) |

## Modelos primários e fallback técnico

Os destinos de cada capacidade são grupos de modelo no gateway: `<capacidade>` (primário), `<capacidade>-fallback` (fallback técnico) e `<capacidade>-mini` (modelo fraco). A ordem está em `router_settings.fallbacks`. A chave da aplicação só acessa os grupos primários, e o gateway percorre a cadeia ([ADR 0004](docs/adr/0004-politica-de-fallback.md)).

| Capacidade | Primário | Fallback técnico (outro provider) | Timeout por tentativa no gateway | Timeout na `app` |
|---|---|---|---|---|
| `ticket-classification` | `gpt-fake-large` | `claude-fake-large` | 4 s | 13 s |
| `reply-suggestion` | `claude-fake-large` | `gpt-fake-large` | `stream_timeout` 4 s até o 1º byte e entre bytes | 14 s por trecho |
| `topics-report` | `claude-fake-large` | `gpt-fake-large` | 15 s (maior lote: ~9,85 s com large) | 50 s por lote |
| `order-extraction` | `gpt-fake-large` | `claude-fake-large` | 4 s | 13 s |

Os dois `large` dão a mesma saída em todas as tarefas (5000/5000 tickets, `scripts/model_matrix.py`). Por isso o fallback técnico não muda a resposta: com o primário da F3 em `error_500`, o relatório de um dia é igual ao fixado na v1. Na F2, o fallback só acontece **antes do primeiro trecho**. Depois que o texto começou a chegar, uma falha vira `event: error` e não troca de destino.

Os preços por token de cada destino estão declarados em `gateway/config.yaml`, iguais aos do provider simulado (US$/1M tokens de entrada/saída: gpt-large 2,50/10,00 · gpt-mini 0,15/0,60 · claude-large 3,00/15,00 · claude-mini 0,80/4,00).

## Número máximo de tentativas por destino

Os retries existem **só no router do gateway** ([ADR 0003](docs/adr/0003-resiliencia-timeout-retry-backoff.md)). O SDK da `app` e o cliente interno do LiteLLM usam `max_retries=0`, para as tentativas não se multiplicarem. Destino é cada modelo da cadeia: primário, fallback técnico e mini.

| Falha no destino | Tentativas por destino | Espera entre tentativas | Configuração |
|---|---|---|---|
| 5xx (`error_500`) | **2** (1 + 1 retry) | backoff exponencial do LiteLLM (0,5 s × 2^n + jitter); medido de 0,6 a 1,3 s | `InternalServerErrorRetries: 1`, `ServiceUnavailableErrorRetries: 1` |
| 429 (`error_429`) | **2** (1 + 1 retry) | respeita o `Retry-After` do provider (2 s) | `RateLimitErrorRetries: 1` |
| timeout | **1** (segue para o próximo destino) | — | `TimeoutErrorRetries: 0` |
| 400, 401, violação de conteúdo | **1** | — | `...Retries: 0` |

Pior caso por requisição: 6 chamadas ao provider na F1, F2 e F3 (3 destinos × 2) e 4 na F4 (2 × 2). Medido na F1 com os dois providers fora: `503` em 7,7 s com `error_500` (6 chamadas) e em 12,1 s com `timeout` (3 chamadas, uma por destino). `disable_cooldowns: true` faz toda requisição percorrer a cadeia inteira, então a contagem não depende de requisições anteriores.

## Fallback com modelo mini (sem nenhum `large`)

Decisão de produto feita feature por feature, com a evidência do provider simulado ([ADR 0004](docs/adr/0004-politica-de-fallback.md)). A tabela mostra o comportamento com `gpt-fake-large` e `claude-fake-large` em `error_500`; cada linha é verificada por `tests/gateway/test_resilience.py::test_sem_nenhum_large_cada_feature_segue_a_tabela_de_fallback`.

| Feature | Responde com | Resposta e status | Por quê |
|---|---|---|---|
| F1 classificação | `claude-fake-mini` | `200`, o mesmo corpo do `large` | o mini dá saída idêntica em 5000/5000 tickets |
| F2 sugestão | `gpt-fake-mini` | `200` SSE com texto mais curto (~1.066 contra ~2.424 caracteres no TK-00042) e `event: end` | o atendente revisa e edita; uma sugestão mais curta é melhor que nenhuma |
| F3 relatório | `gpt-fake-mini` | `202` → `done` → `303`, o mesmo relatório do `large` | o mini dá saída idêntica em todos os 34 lotes do mês |
| F4 extração | **ninguém** | `503 {"detail": "Capacidade de IA indisponível (order-extraction: gateway respondeu 500)"}`, sem chamada ao mini | o mini devolve um número de pedido errado e válido no formato em 717 de 5.000 tickets e nunca acha o produto; a saída alimenta automação sem revisão |

Com os `large` em `timeout` em vez de `error_500`, a F4 responde `503` com `gateway respondeu 408`.

## Cenários de falha

Cada cenário começa limpando o provider (`POST /admin/reset`) e ligando um modo de falha (`POST /admin/failures`). Depois de chamar a feature, confira as tentativas com `curl -s 'localhost:8090/admin/calls?last=10'` (a mais recente primeiro).

```bash
# provider primário da F1 fora: 2 × 500 no gpt-fake-large, depois 200 no claude-fake-large
curl -s -X POST localhost:8090/admin/reset > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "openai", "mode": "error_500"}' > /dev/null
curl -s -w '  -> HTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'
curl -s 'localhost:8090/admin/calls?last=10'; echo

# nenhum large disponível: F1, F2 e F3 respondem com mini; F4 responde 503
curl -s -X POST localhost:8090/admin/reset > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}' > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}' > /dev/null
curl -s -w '  -> HTTP %{http_code}\n' -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s -w '  -> HTTP %{http_code}\n' -X POST localhost:8000/tickets/extraction -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s 'localhost:8090/admin/calls?last=10'; echo     # F1 termina em claude-fake-mini 200; F4 sem nenhuma chamada a mini

# primário da F1 travado: 1 tentativa (504 no provider) e fallback técnico, resposta em até 15 s
curl -s -X POST localhost:8090/admin/reset > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "openai", "mode": "timeout"}' > /dev/null
curl -s -w '  -> HTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou"}'

# falha no meio do stream da F2: trechos e, em seguida, event: error
curl -s -X POST localhost:8090/admin/reset > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "anthropic", "mode": "midstream_error"}' > /dev/null
curl -sN -X POST localhost:8000/tickets/reply-suggestion -H 'Content-Type: application/json' \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}' | tail -4

# os dois providers fora: o relatório da F3 chega a failed, com o motivo, em segundos
curl -s -X POST localhost:8090/admin/reset > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "openai", "mode": "error_500"}' > /dev/null
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider": "anthropic", "mode": "error_500"}' > /dev/null
LOC=$(curl -s -D - -o /dev/null -X POST localhost:8000/reports/topics -H 'Content-Type: application/json' \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}' | tr -d '\r' | awk 'tolower($1) == "location:" {print $2}')
sleep 15
curl -s "localhost:8000$LOC"       # {"state":"failed","reason":"topics-report: gateway respondeu 500"}

curl -s -X POST localhost:8090/admin/reset > /dev/null
```

## Troca de modelo sem reiniciar a app

Muda **só** `gateway/config.yaml` e reinicia **só** o serviço `gateway` ([ADR 0001](docs/adr/0001-ai-gateway-litellm.md)). Exemplo: a F1 passa do `large` da OpenAI para o da Anthropic.

1. **Arquivo e o que alterar:** em `gateway/config.yaml`, na entrada `model_name: ticket-classification`, troque as âncoras de provider e modelo. As âncoras `*openai`/`*anthropic` levam URL, chave e `max_retries: 0`; `*gpt-large`, `*claude-large`, `*gpt-mini` e `*claude-mini` levam o modelo e os preços. Antes e depois:

   ```yaml
   - model_name: ticket-classification
     litellm_params: {<<: [*openai, *gpt-large], timeout: 4}          # antes
     litellm_params: {<<: [*anthropic, *claude-large], timeout: 4}    # depois
   ```

   Pode editar à mão, ou com o comando (GNU sed, no Linux e no WSL):

   ```bash
   sed -i '/model_name: ticket-classification$/{n;s/\*openai, \*gpt-large/*anthropic, *claude-large/}' gateway/config.yaml
   ```

2. **Comando:** reinicie só o gateway e espere ele ficar saudável:

   ```bash
   docker inspect -f '{{.State.StartedAt}} restarts={{.RestartCount}}' $(docker compose ps -q app)   # anote
   docker compose restart gateway
   docker compose up -d --wait gateway
   ```

3. **Verificação:** a próxima chamada usa o modelo novo, e a `app` não foi reiniciada:

   ```bash
   curl -s -X POST localhost:8090/admin/reset
   curl -s -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' \
     -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
   curl -s 'localhost:8090/admin/calls?last=1'        # "provider":"anthropic","model":"claude-fake-large"
   docker inspect -f '{{.State.StartedAt}} restarts={{.RestartCount}}' $(docker compose ps -q app)   # igual ao anotado
   ```

4. **Desfazer:**

   ```bash
   sed -i '/model_name: ticket-classification$/{n;s/\*anthropic, \*claude-large/*openai, *gpt-large/}' gateway/config.yaml
   docker compose restart gateway && docker compose up -d --wait gateway
   ```

Executado em 2026-12-10 na `main`:

- A chamada seguinte foi registrada como `"provider":"anthropic","model":"claude-fake-large","task":"classify"`.
- A `app` manteve `StartedAt` `2026-12-10T20:00:25Z` e `restarts=0`.
- O reinício do gateway até ficar saudável levou ~22 s. Nesse intervalo, as features de IA ficam indisponíveis.
- A reversão deixou o arquivo idêntico ao original, e o tráfego voltou para `gpt-fake-large`.

## Roteiro de governança

Chaves virtuais criadas na subida a partir de `gateway/keys.json` ([ADR 0005](docs/adr/0005-governanca-chaves-orcamento-limites.md), nível corporativo):

| Alias | Chave (`.env`) | Capacidades | Orçamento | Limite |
|---|---|---|---|---|
| `helpdesk-app` | `GATEWAY_APP_KEY` | as 4 | US$ 50 a cada 30 dias | 600 req/min |
| `governance-demo-budget` | `GOV_BUDGET_KEY` | `ticket-classification` | US$ 0,0001 | — |
| `governance-demo-rpm` | `GOV_RPM_KEY` | `ticket-classification` | — | 2 req/min |

As duas recusas acontecem **no gateway, antes do provider**: o número de chamadas em `/admin/calls` não aumenta com elas. As requisições vão direto ao gateway (`localhost:4000`), com a chave de cada demonstração.

### Orçamento

Uma classificação com `large` custa ~US$ 0,00014 pelos preços declarados, acima do teto de US$ 0,0001. A primeira requisição passa (o orçamento é verificado antes da chamada, com o gasto até ali), e as seguintes são recusadas:

```bash
curl -s -X POST localhost:8090/admin/reset
# zera o gasto da chave de demonstração com a master key, para o roteiro poder ser repetido
curl -s -X POST localhost:4000/key/update \
  -H "Authorization: Bearer sk-gateway-master-0001" -H "Content-Type: application/json" \
  -d '{"key": "sk-gov-budget-0001", "spend": 0}' > /dev/null
for i in 1 2 3; do
  curl -s -w "  -> HTTP %{http_code}\n" localhost:4000/chat/completions \
    -H "Authorization: Bearer sk-gov-budget-0001" -H "Content-Type: application/json" \
    -d '{"model": "ticket-classification", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido não chegou"}]}'
done
curl -s "localhost:8090/admin/calls?last=10"
```

Executado em 2026-12-10:

```
{"id":"chatcmpl-...","model":"ticket-classification",...}  -> HTTP 200
{"error":{"message":"Budget has been exceeded! Key=governance-demo-budget (sk-...0001) Current cost: 0.000142499999999989, Max budget: 0.0001","type":"budget_exceeded","param":null,"code":"429"}}  -> HTTP 429
{"error":{"message":"Budget has been exceeded! ...","type":"budget_exceeded","param":null,"code":"429"}}  -> HTTP 429
[{"id":"f23652ca5d35","ts":"2026-12-10T20:29:21.704+00:00","provider":"openai","model":"gpt-fake-large","task":"classify","stream":false,"status":200,...}]
```

Uma chamada só em `/admin/calls`: as duas recusadas não chegaram ao provider.

### Limite de requisições

```bash
curl -s -X POST localhost:8090/admin/reset
for i in 1 2 3; do
  curl -s -o /dev/null -w "HTTP %{http_code}\n" localhost:4000/chat/completions \
    -H "Authorization: Bearer sk-gov-rpm-limit-0001" -H "Content-Type: application/json" \
    -d '{"model": "ticket-classification", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido não chegou"}]}'
done                                            # HTTP 200, HTTP 200, HTTP 429 ("Rate limit exceeded for api_key: ...")
curl -s "localhost:8090/admin/calls?last=10"    # 2 chamadas: a 3ª não chegou ao provider
```

Executado em 2026-12-10: `200, 200, 429`, com 2 chamadas em `/admin/calls`. A janela do limite é de 1 minuto: se o roteiro (ou `python scripts/demo_gateway.py governanca`) acabou de rodar, as três dão `429`, e é preciso esperar a janela passar.

O mesmo roteiro, com a saída comentada, roda com `python scripts/demo_gateway.py governanca`. Os testes automatizados estão em `tests/gateway/test_governance.py`. Eles também verificam que a chave da app recebe `403` fora das 4 capacidades e que uma chave de provider recebe `401` no gateway.

## Métrica de acoplamento

Régua do requisito 3, aplicada por `metrics/measure.py` às três versões. Resultados em `metrics/results/`; leitura completa e exceções no [ADR 0008](docs/adr/0008-leitura-da-metrica.md).

| Componente | v1-coupled (Ca, Ce, I, A, D) | v2-decoupled | main |
|---|---|---|---|
| `llm` | **4, 1, 0,20, 0, 0,80** | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 |
| `ports` | — | 5, 0, 0, 1,00, 0 | 6, 0, 0, 0,50, 0,50 |
| `classification`, `extraction`, `suggestion` | 1, 3, 0,75, 0, 0,25 | 1, 2, 0,67, 0, 0,33 | 1, 2, 0,67, 0, 0,33 |
| `report` | 1, 4, 0,80, 0, 0,20 | 1, 4, 0,80, 0, 0,20 | 1, 4, 0,80, 0, 0,20 |
| `tickets` | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 |
| `main` | 0, 5, 1,00, 0, 0 | 0, 7, 1,00, 0, 0 | 0, 8, 1,00, 0, 0 |
| `config` | **6, 0, 0, 0, 1,00** | **3, 0, 0, 0, 1,00** | **3, 0, 0, 0, 1,00** |
| `schemas` | **5, 0, 0, 0, 1,00** | **5, 0, 0, 0, 1,00** | **5, 0, 0, 0, 1,00** |

Em negrito, os componentes na zona de dor (A < 0,5, I < 0,5 e D ≥ 0,5).

| v1-coupled | v2-decoupled | main |
|---|---|---|
| ![v1-coupled](metrics/results/v1-coupled.svg) | ![v2-decoupled](metrics/results/v2-decoupled.svg) | ![main](metrics/results/main.svg) |

**v1-coupled.** Nenhum módulo é abstrato (A = 0 em todos), então todos ficam no eixo de baixo do gráfico. `llm` está na zona de dor no sentido real: 4 features dependem dele, e ele concentra o que muda (dois SDKs, base URLs, defaults de 600 s e 2 retries). `config` também está na zona pelo conteúdo: modelos físicos e chaves, com 6 dependentes. As features aparecem perto da Main Sequence (I 0,75) só porque dependem de tudo, não por serem bem desenhadas.

**v1 → v2.** A inversão de dependência tirou `llm` da zona: as features passaram a depender da porta `ports.LLMGateway`, e só `main` importa `llm`.

- **`llm`:** Ca caiu de 4 para 1, e o componente foi de (I 0,20, D 0,80) para (I 0,50, D 0,50).
- **`ports`:** nasceu em (I 0, A 1,00), exatamente sobre a Main Sequence. É estável e abstrata, que é o que se espera de uma porta.
- **`config`:** perdeu metade dos dependentes (Ca 6 → 3), porque as features deixaram de ler modelos.
- **Features:** o D subiu de 0,25 para 0,33. Elas trocaram duas dependências concretas (`config` e `llm`) por uma abstrata (`ports`), e o número piorou um pouco enquanto o desenho melhorou. É um exemplo de que a métrica orienta, mas não decide sozinha.

**v2 → main.** Governança, resiliência, streaming e execução assíncrona entraram sem novas dependências entre componentes:

- o streaming usa a mesma porta (`stream()`);
- o assíncrono fica dentro de `report`;
- retry e fallback ficam no gateway.

As duas mudanças:

- **`main`:** passou a importar `ports` (Ce 8), para traduzir `GatewayError` em `503`.
- **`ports`:** ganhou `GatewayError`, uma classe concreta que faz parte do contrato da porta. O A caiu de 1,00 para 0,50 e o D subiu para 0,50. `ports` está na fronteira da zona, mas fora dela (A não é menor que 0,5). Mover a exceção para outro lugar só para recuperar o número foi recusado.

**Exceções declaradas, estáveis por natureza** ([ADR 0008](docs/adr/0008-leitura-da-metrica.md)):

- **`schemas`:** modelos pydantic do contrato HTTP, tipos de valor sem comportamento, fixados pelo enunciado. Quando mudam, é porque o contrato mudou, e os dependentes mudariam de qualquer forma.
- **`config`:** só valores lidos uma vez: endereço e chave do gateway, timeouts, tamanho do lote, caminho dos tickets e paralelismo. Desde a v2 não tem mais nada de provider. Mudar um valor não obriga nenhum dependente a mudar.

O componente que chama o gateway (`llm`) e as features **não** são exceção: nenhum deles está na zona de dor.

## Mapa de decisões (ADRs)

Os ADRs ficam em [`docs/adr/`](docs/adr/README.md), um arquivo por decisão, com contexto, problema, opções, decisão, justificativa, consequências e evidências.

| ADR | Nível | Decisão |
|---|---|---|
| [0001](docs/adr/0001-ai-gateway-litellm.md) | solução | AI Gateway (LiteLLM Proxy) entre a aplicação e os providers, com a `app` sem acesso à rede dos providers |
| [0002](docs/adr/0002-capacidades-logicas.md) | software | a aplicação pede capacidades lógicas pela porta `LLMGateway`; o mapeamento para modelos físicos fica na configuração do gateway |
| [0003](docs/adr/0003-resiliencia-timeout-retry-backoff.md) | solução | retry só no gateway (2 tentativas por destino para 5xx/429, 1 para timeout), com backoff e timeout em todas as camadas |
| [0004](docs/adr/0004-politica-de-fallback.md) | solução | fallback técnico para o `large` do outro provider em toda capacidade; mini aceito em F1, F2 e F3 e recusado na F4, com a evidência de qualidade |
| [0005](docs/adr/0005-governanca-chaves-orcamento-limites.md) | corporativa | cada aplicação usa uma chave própria do gateway, restrita às suas capacidades, com teto de gasto mensal (US$ 50 para o helpdesk) e limite de requisições |
| [0006](docs/adr/0006-banco-do-gateway.md) | solução | Postgres (`gateway-db`) exclusivo do gateway, o único serviço além dos quatro do enunciado |
| [0007](docs/adr/0007-modos-de-execucao.md) | solução | F1 e F4 síncronas, F2 em streaming SSE, F3 em Asynchronous Request-Reply, com uma seção por feature |
| [0008](docs/adr/0008-leitura-da-metrica.md) | software | métrica como guia; `schemas` e `config` declarados estáveis por natureza |

## Estrutura do repositório e marcos no git

```
.
├── README.md                  este documento
├── compose.yaml               edge, app, gateway, gateway-db, provider-fake
├── .env.example               chaves dos providers simulados, master key e chaves virtuais
├── provider-fake/ edge/ data/ recebidos, não alterados
├── app/helpdesk/              a aplicação (main, ports, llm, config, schemas, tickets e as 4 features)
├── gateway/                   config.yaml (capacidades, fallback, retry, preços), keys.json (chaves e limites),
│                              start.sh + bootstrap_keys.py (chaves na subida), healthcheck.py
├── tests/characterization/    suíte de caracterização (golden/ com as respostas longas)
├── tests/gateway/             resiliência, governança e large × mini, provados por /admin/calls
├── tests/flows/               contratos e tempos dos modos de execução, pela borda
├── metrics/                   measure.py, tests/ e results/ (v1-coupled, v2-decoupled, main: CSV + SVG)
├── scripts/                   demo_gateway.py (demonstrações), model_matrix.py (matriz large × mini)
└── docs/                      refactoring-plan.md (plano, piloto, revisões, handoff) e adr/
```

| Marco | Conteúdo |
|---|---|
| tag `v1-coupled` | a aplicação recebida (`app/` idêntico ao commit base `a1aedd7`), a suíte de caracterização, a métrica e o diagnóstico |
| tag `v2-decoupled` | a aplicação refatorada, chamando os modelos só pelo gateway, com capacidades lógicas e a chave do gateway; mesmo comportamento externo (caracterização sem alteração) |
| branch `main` | governança, resiliência e fallback no gateway; modo de execução de cada feature; ADRs |

O plano de refatoração, o piloto (classificação) com a medição antes e depois, as revisões do plano e o registro do handoff para o agente de IA estão em [docs/refactoring-plan.md](docs/refactoring-plan.md).
