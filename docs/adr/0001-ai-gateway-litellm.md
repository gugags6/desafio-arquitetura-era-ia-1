# 0001. Colocar um AI Gateway (LiteLLM Proxy) entre a aplicação e os providers

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

Na v1, cada feature chamava o SDK oficial de um provider específico (`call_openai` ou `call_anthropic` em `app/helpdesk/llm.py`), com o nome do modelo físico em `app/helpdesk/config.py:10-13`, as chaves dos providers em `config.py:3-4` (entregues ao serviço `app` por `env_file: .env`) e os defaults dos SDKs: 600 s de leitura e 2 retries (medido no container, seção "Diagnóstico da v1" do README).

## Problema

Provider, modelo, formato de API, credencial e política de falha estavam espalhados pelo código da aplicação. Consequências medidas no diagnóstico (2026-12-10, pela borda):

- trocar o modelo de uma feature exigiu alterar `app/` e reconstruir a imagem (15,2 s de rebuild, mais reinício da `app`);
- com a Anthropic em `error_500`, a F2 respondeu `500` em 1,39 s após 3 tentativas no mesmo provider, sem nenhum destino alternativo;
- com a Anthropic em `timeout`, a F2 terminou em `504` da borda aos 30,03 s, e o SDK abriu uma 2ª tentativa depois de 300 s.

Credencial, custo, limites e resiliência precisavam sair de cada serviço e ir para um lugar só, sem a aplicação conhecer o provider.

## Opções consideradas

1. **Manter os SDKs na aplicação** e só configurar timeout, retry e fallback nela. A chave e o nome do provider continuariam em `app/`, e a troca de modelo continuaria exigindo reconstrução.
2. **Biblioteca LiteLLM (SDK) dentro da aplicação.** Unifica o formato de API, mas as chaves dos providers e a configuração de modelos continuariam no processo da `app`.
3. **Gateway próprio** (um serviço FastAPI escrito para o desafio). Daria controle total, mas exigiria escrever e testar retry, backoff, fallback, chaves virtuais, orçamento e limite de requisições, todos já prontos em ferramentas existentes.
4. **LiteLLM Proxy** como serviço `gateway` no compose, com a configuração versionada em `gateway/`.

Outros gateways de mercado não foram avaliados em execução.

## Decisão

Opção 4: serviço `gateway` com a imagem pública `ghcr.io/berriai/litellm:v1.102.1`, configurado por `gateway/config.yaml`. A aplicação fala com ele pela API compatível com OpenAI (SDK `openai` com `base_url=http://gateway:4000`), usando nomes lógicos de capacidade ([0002](0002-capacidades-logicas.md)) e uma chave virtual do próprio gateway ([0005](0005-governanca-chaves-orcamento-limites.md)).

Posição na topologia (compose):

- rede `frontend`: `edge`, `app`, `gateway`;
- rede `backend`: `gateway`, `provider-fake`, `gateway-db`.

A `app` não está na rede `backend`: não resolve nem alcança o `provider-fake`.

## Justificativa

- O LiteLLM Proxy entrega, por configuração, os mecanismos que o requisito 5 pede: timeout por destino, retry por tipo de erro, backoff, fallback entre grupos de modelos, chaves virtuais com orçamento e `rpm_limit`, preço por modelo.
- Fala o formato OpenAI para a aplicação e os dois formatos (OpenAI e Anthropic) para os providers. A aplicação precisa de um único SDK (`openai`); o SDK `anthropic` saiu de `app/requirements.txt`.
- É uma imagem pública, compatível com a restrição de não depender de serviço externo no fluxo do avaliador.
- Trocar de ferramenta no futuro afeta só o adaptador `llm.py` e a pasta `gateway/`, por causa da porta definida em [0002](0002-capacidades-logicas.md).

## Consequências

Positivas:

- A troca de modelo físico passa a ser só configuração mais reinício do `gateway`; a `app` não é reconstruída nem reiniciada.
- As chaves dos providers vivem só no ambiente do serviço `gateway`.
- Retry, fallback, timeout e governança ficam num único lugar, com o mesmo comportamento para as 4 capacidades.

Negativas:

- Mais um salto de rede e mais um serviço para operar; o gateway é ponto único de falha para todas as features de IA.
- O reinício do gateway leva ~16,6 s até ficar saudável, período em que as features de IA ficam indisponíveis.
- Chaves virtuais exigem um banco ([0006](0006-banco-do-gateway.md)).
- Limitações da ferramenta passam a valer para a solução: em streaming, o fallback só acontece antes do primeiro trecho ([0004](0004-politica-de-fallback.md)).

## Evidências observadas

- `grep -rE "gpt-fake|claude-fake" app/` e `grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` não retornam nada (verificado em 2026-12-10).
- `docker compose exec app env` mostra só `GATEWAY_URL=http://gateway:4000` e `GATEWAY_API_KEY=sk-helpdesk-app-0001` (a chave virtual da app).
- Na v2, a suíte de caracterização gerou 13 requisições no log do gateway (`POST /(v1/)?chat/completions`) e 13 chamadas em `/admin/calls`: toda chamada ao provider passou pelo gateway.
- Troca de modelo pelo roteiro do README (F1 para `claude-fake-large`): a chamada seguinte apareceu em `/admin/calls` como `"provider": "anthropic", "model": "claude-fake-large"`, e o container `app` manteve `StartedAt` 2026-12-10T18:54:31Z e `RestartCount` 0.
