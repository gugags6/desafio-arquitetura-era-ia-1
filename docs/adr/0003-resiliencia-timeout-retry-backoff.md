# 0003. Timeout, retry e backoff: retry só no gateway, timeout em todas as camadas

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

Na v1 valiam os defaults dos SDKs (`openai 3.19.0` e `anthropic 1.8.0`): `Timeout(connect=5.0, read=600, ...)` e 2 retries, ou seja, 3 tentativas por chamada contra 30 s de paciência da borda. Com a Anthropic em `timeout` (o provider segura 300 s sem responder), a F2 terminou em `504` da borda aos 30,03 s enquanto a thread da aplicação continuou presa; depois de 300 s o SDK abriu a 2ª tentativa (até ~15 min por requisição). As rotas são `def` síncronas no threadpool, então chamadas presas consomem threads da aplicação inteira.

Com o gateway ([0001](0001-ai-gateway-litellm.md)), passam a existir três lugares onde um retry pode morar: SDK da aplicação, cliente interno do LiteLLM e router do LiteLLM. Retries em mais de um deles se multiplicam.

## Problema

Definir onde ficam timeout, retry e backoff, e quantas tentativas cada destino recebe, de modo que:

- falhas transitórias (5xx, 429) sejam reabsorvidas;
- nenhuma chamada fique pendurada;
- as features síncronas respondam (sucesso ou erro explícito) em até 15 s;
- o número máximo de tentativas por destino seja previsível e declarado.

## Opções consideradas

1. **Retry na aplicação** (SDK ou laço próprio) e gateway sem retry. A aplicação voltaria a conhecer a política de falha de cada destino, e o fallback entre providers (que está no gateway) ficaria separado do retry.
2. **Retry no gateway e também no SDK da aplicação.** Multiplica as tentativas: com os defaults (3 no SDK) e 3 por destino no gateway, uma requisição poderia gerar 9 tentativas no primário.
3. **Retry só no router do gateway, por tipo de erro; SDK da aplicação e cliente interno do LiteLLM com `max_retries=0`; timeout em todas as camadas**, cada camada acima do pior caso da camada de baixo.

Para o número de retries, foram consideradas 2 (3 tentativas por destino) e 1 (2 tentativas por destino).

## Decisão

Opção 3, com 1 retry para falhas transitórias.

| Onde | Configuração |
|---|---|
| SDK da aplicação (`app/helpdesk/llm.py`) | `max_retries=0` |
| Cliente interno do LiteLLM (`gateway/config.yaml`, âncoras `x-openai`/`x-anthropic`) | `max_retries: 0` |
| Router do LiteLLM (`router_settings.retry_policy`) | 1 retry para `InternalServerError`, `ServiceUnavailableError` e `RateLimitError`; 0 para `Timeout`, `BadRequest`, `Authentication` e `ContentPolicyViolation` |
| Backoff | o do LiteLLM: exponencial (0,5 s × 2^n mais jitter); no 429, respeita o `Retry-After` do provider |
| Cooldown | desligado (`disable_cooldowns: true`): toda requisição percorre a cadeia inteira, e o número de tentativas não depende de requisições anteriores |

Número máximo de tentativas por destino (primário, fallback técnico e mini, quando houver):

| Falha | Tentativas por destino |
|---|---|
| 5xx | 2 |
| 429 | 2 |
| timeout | 1 |
| 400, 401, violação de conteúdo | 1 |

Timeouts, de baixo para cima:

| Capacidade | Por tentativa no gateway | Pior caso da cadeia com timeout em tudo | Timeout na aplicação |
|---|---|---|---|
| F1 `ticket-classification` | 4 s | 3 × 4 s = 12 s | 13 s |
| F4 `order-extraction` | 4 s | 2 × 4 s = 8 s | 13 s |
| F2 `reply-suggestion` (stream) | `stream_timeout` 4 s até o 1º byte e entre bytes | 3 × 4 s = 12 s até o 1º trecho | 14 s por espera de trecho |
| F3 `topics-report` (por lote) | 15 s (lote máximo ~9,85 s com large) | 3 × 15 s = 45 s | 50 s por lote |

A aplicação fica sempre acima do pior caso do gateway, para o erro explícito do gateway chegar primeiro; F1, F2 e F4 ficam abaixo dos 15 s exigidos e dos 30 s da borda. A F3 roda em segundo plano ([0007](0007-modos-de-execucao.md)), fora do limite da borda.

## Justificativa

- Um único dono para o retry evita a multiplicação que o `/admin/calls` mostraria na hora.
- O retry precisa ficar junto do fallback: depois de esgotar as tentativas de um destino, o próximo destino é do outro provider, e só o gateway conhece a cadeia.
- Timeout não ganha retry: um provider travado tende a continuar travado, e repetir só gasta o orçamento de tempo que o fallback precisa.
- 1 retry em vez de 2: com 3 tentativas por destino, o teste "dois providers fora, F1 falha explicitamente em até 15 s" passou isolado em 13,77 s e falhou numa execução completa da suíte, ou seja, sem margem. Com 2 tentativas, o pior caso medido caiu para 7,7 s.
- O timeout da F1 por tentativa (4 s) cobre com folga a latência normal do large (~1,1 s) e cabe 3 vezes em 15 s.
- Na F2 em streaming, o `timeout` do LiteLLM só cortou a espera pelo 1º byte aos 20 s (primeiro trecho do fallback em 20,87 s, medido antes da mudança). O `stream_timeout` limita a espera por byte, não a duração do stream: com ele, o stream normal continua terminando (16,5 s), e um primário travado ou `slow` cede ao fallback em ~5 s.

## Consequências

Positivas:

- Nenhuma chamada fica pendurada: cada espera tem um limite, e o limite da aplicação nunca é atingido antes do gateway responder.
- O número de chamadas por requisição é previsível e verificável em `/admin/calls`.
- O provider travado não consome threads da aplicação além do timeout do modo.

Negativas:

- Com 1 retry, uma falha transitória que dure mais que ~1 s num destino já leva ao fallback.
- Desistir não é cancelar: a tentativa abandonada por timeout continua aberta no provider simulado (ele segura 300 s), e lotes da F3 já em andamento quando a tarefa falha ainda terminam no gateway.
- Os timeouts precisam ser revistos juntos se a latência dos modelos mudar (o pior caso de cada camada depende da de baixo).

## Evidências observadas

Medido em 2026-12-10, pela borda, com prova em `/admin/calls` (`tests/gateway/test_resilience.py`, `tests/flows/`, `scripts/demo_gateway.py`):

- F1 com o OpenAI em `error_500`: `gpt-fake-large 500` às 19:47:18.377 e 19:47:19.275 e `claude-fake-large 200` às 19:47:20.345; resposta `200` em 3,06 s.
- Intervalo de backoff entre as duas tentativas: entre 0,5 s e 1,5 s (asserção do teste; valores observados de 0,6 s a 1,3 s).
- Com `error_429` (`Retry-After: 2`): intervalos de pelo menos 2 s entre as tentativas.
- F1 com o primário em `timeout`: 1 tentativa (`gpt-fake-large 504`) e `claude-fake-large 200`; resposta em ~5,1 s.
- F1 com os dois providers em `error_500`: `503` explícito em 7,7 s, com 6 chamadas (3 destinos × 2). Com os dois em `timeout`: `503` em 12,1 s, com 3 chamadas (1 por destino).
- F4 com os dois `large` em `timeout`: `503` "gateway respondeu 408" em 8,1 s, com 2 chamadas.
- F2 com a Anthropic em `timeout`, de dentro do container `app` direto no gateway: primeiro trecho (do `gpt-fake-large`) em 20,87 s só com `timeout: 20`, e em 5,07 s com `stream_timeout: 4`. Com o primário em `slow`, primeiro trecho em 4,9 s. Pela borda, `tests/flows/test_f2_streaming.py::test_primario_travado_segue_pelo_fallback_sem_504` exige o primeiro trecho em até 6 s.
