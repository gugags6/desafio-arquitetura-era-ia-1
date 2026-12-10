# Plano de refatoração: da v1 acoplada à v2 atrás do gateway

- Status: executado até a v2 (piloto, escala e limpeza concluídos em 2026-12-10; ver as seções finais)
- Ponto de partida: tag `v1-coupled` (`app/` idêntico ao commit base `a1aedd7`)
- Destino desta etapa: tag `v2-decoupled`
- Juízes: a suíte `tests/characterization/` (comportamento) e `metrics/measure.py` (estrutura)

O objetivo da v2 é estrutural: **mesmo comportamento externo, outra forma de depender da IA.** A aplicação deixa de conhecer provider, modelo físico, formato de API e credencial, e passa a pedir uma capacidade lógica a um gateway. Mudanças de modo de execução (streaming, assíncrono), fallback e governança ficam para depois da tag, mas o desenho daqui não pode bloqueá-las.

## 1. Diagnóstico estrutural

### Métrica da v1 (`metrics/results/v1-coupled.csv`)

| component | ca | ce | i | a | d | leitura |
|---|---|---|---|---|---|---|
| config | 6 | 0 | 0.00 | 0.00 | 1.00 | zona de dor |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 | zona de dor |
| llm | 4 | 1 | 0.20 | 0.00 | 0.80 | zona de dor |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 | no limite, fora da zona (I não é < 0,5) |
| classification, extraction, suggestion | 1 | 3 | 0.75 | 0.00 | 0.25 | perto da Main Sequence |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 | perto da Main Sequence |
| main | 0 | 5 | 1.00 | 0.00 | 0.00 | na Main Sequence |

`A = 0` em todos os componentes: não existe nenhuma abstração na aplicação.

### O que a métrica aponta e o que o código confirma

A métrica diz **onde olhar**. O diagnóstico de cada ponto vem do código e das dores medidas (README, "Diagnóstico da v1"):

```mermaid
graph LR
  main --> classification & extraction & suggestion & report
  classification & extraction & suggestion & report --> llm
  classification & extraction & suggestion & report --> config
  classification & extraction & suggestion & report --> schemas
  report --> tickets --> config
  llm --> config
  llm -. "SDKs openai e anthropic" .-> provider[(provider-fake)]
  main --> schemas
```

1. **`llm` é concreto, estável pela posição e volátil pelo conteúdo.** Quatro features dependem dele, e ele depende de detalhes que mudam: dois SDKs, dois formatos de API, base URLs, defaults de timeout e retry (600 s e 2 retries, medidos). Na prática, `call_openai` e `call_anthropic` fazem a feature escolher o provider pelo nome da função. É a zona de dor no sentido real: difícil de mudar e com motivo para mudar. A Dor 3 (provider fora do ar derruba metade do helpdesk) e o retry triplicado no `/admin/calls` vêm daqui.
2. **`config` é um ponto global de detalhes voláteis.** Concentra credenciais dos providers, URLs do provider-fake e **nomes de modelos físicos por feature**, e é importado por 6 componentes. É a causa da Dor 4 (trocar modelo exige build). O problema não é existir um módulo de configuração, mas o que ele contém e quem o lê.
3. **As features misturam política e detalhe.** Cada uma escolhe provider (`llm.call_openai` ou `llm.call_anthropic`), lê o modelo físico de `config` e levanta `HTTPException` do FastAPI. A regra de negócio (validar a categoria, o formato `#NNNNNN`, agregar temas) está correta, mas não dá para executá-la fora de uma requisição HTTP nem com outro destino de IA.
4. **`schemas` está na zona de dor só pela fórmula.** São tipos de valor do contrato HTTP (pydantic), fixos pelo enunciado ("as quatro features são fixas no que recebem e no resultado que produzem"). Muita gente depende deles, e eles quase não mudam. Não é um problema real.
5. **`tickets` está correto como está.** Lê um arquivo montado somente leitura (`data/` não pode mudar), depende só de `config` para o caminho e não está na zona de dor.

### Acoplamentos concretos fora da métrica

A régua não enxerga bibliotecas externas, mas elas pesam no desenho:

- SDKs `openai` e `anthropic` usados direto, com clientes criados no import de `llm`.
- `fastapi.HTTPException` dentro de `classification`, `extraction` e `report`.
- `compose.yaml`: o serviço `app` recebe `env_file: .env`, que contém as chaves dos providers.

## 2. Componentes-alvo

| Componente | Precisa mudar? | Por quê |
|---|---|---|
| `llm` | **sim, prioridade 1** | É o componente que vai chamar o gateway; não pode ficar na zona de dor nem ser importado por features (critério da `main`). |
| `classification`, `extraction`, `suggestion`, `report` | **sim** | Dependem de `llm` concreto e de modelos físicos em `config`; usam `HTTPException`. |
| `config` | **sim, no conteúdo** | Sai o que é de provider (chaves, URLs, modelos físicos); entra o endereço e a chave do gateway. |
| `main` | **sim** | Vira o ponto de composição: monta o adaptador do gateway e o entrega às features; traduz erros de domínio em HTTP. |
| `ports` (novo) | **criar** | Abstração da capacidade de IA, da qual as features passam a depender. |
| `schemas` | não | Tipos do contrato; candidato a "estável por natureza" no ADR da métrica. |
| `tickets` | não | Sem problema real; mexer só aumentaria o risco. |

## 3. Estratégia por componente

### `ports` (novo): a abstração da capacidade de IA

```python
class LLMGateway(Protocol):
    def complete(self, capability: str, prompt: str) -> str: ...
```

- **Por que existe:** é a inversão de dependência que o gateway representa no nível de infraestrutura, repetida no código. As features pedem "a capacidade X para este prompt" e não sabem quem responde.
- **Por que não é artificial:** tem quatro consumidores reais (as features) e uma implementação real (o adaptador do gateway). Além disso, é por ele que a `main` vai crescer sem tocar nas features: `stream()` para a F2 e um erro de gateway (`GatewayError`) que as features precisam tratar sem conhecer exceções de SDK.
- **O que não entra agora:** `stream()` e `GatewayError` só serão adicionados quando houver consumidor (depois da tag). Na v2, o port tem só `complete`.

### `llm`: de "dois SDKs" para "um adaptador do gateway"

- Vira uma classe que implementa `LLMGateway` explicitamente (`class GatewayLLM(LLMGateway)`), com um único cliente HTTP compatível com OpenAI apontado para o gateway. O LiteLLM traduz para o formato Anthropic quando a capacidade estiver mapeada para um modelo `claude-*`.
- Recebe pelo construtor a URL do gateway, a chave do gateway, o timeout e o `max_tokens`. Não lê `config` nem variáveis de ambiente: quem lê é o ponto de composição.
- Timeout explícito e `max_retries=0` no SDK, porque retry e fallback ficam no gateway (um lugar só, para as tentativas não se multiplicarem no `/admin/calls`). Na v2 a F2 ainda é síncrona e leva ~16 s, então o timeout por chamada precisa ficar **acima de 16 s e abaixo dos 30 s da borda** (proposta: 25 s; revisar no modo streaming).
- Sai `parse_json` (é só `json.loads`, cada feature chama o seu) e sai o SDK `anthropic` de `requirements.txt`.
- O módulo mantém o nome `llm` para que o mesmo componente possa ser seguido nos três gráficos. O README vai identificá-lo como o único componente que chama o gateway.

### Features (`classification`, `extraction`, `suggestion`, `report`)

- Recebem um `LLMGateway` como parâmetro (`classify(ticket, gateway)`) em vez de importar `llm`.
- Pedem uma **capacidade lógica**, declarada como constante da própria feature, porque é uma propriedade dela (o que ela precisa). Qual modelo atende cada capacidade é decisão do gateway. Proposta de nomes, a fixar no ADR de capacidades: `ticket-classification`, `reply-suggestion`, `topics-report`, `order-extraction`.
- Montam o próprio prompt (`TASK: <tarefa>\n<conteúdo>`), que é conhecimento da tarefa, não do transporte.
- Trocam `HTTPException` por exceções de domínio definidas no próprio módulo (ex.: `report.InvalidPeriod`, `classification.InvalidClassification`), traduzidas em HTTP no `main` **com o mesmo status e o mesmo corpo de hoje**. Motivo concreto: a F3 vai rodar fora da requisição na `main` (assíncrona), onde uma `HTTPException` não faz sentido. Não se cria um módulo `errors` à parte: cada exceção pertence à feature que a levanta.
- `report` continua usando `tickets` e o tamanho do lote de `config`. Lotes de 150 já ficam perto da janela de 8.000 tokens (o 1º lote registrou 6.711 tokens de entrada).

### `config`

- Sai: `FAKE_OPENAI_KEY`, `FAKE_ANTHROPIC_KEY`, as URLs do provider-fake e os quatro `*_MODEL`.
- Entra: `GATEWAY_URL`, `GATEWAY_API_KEY` (lidos do ambiente) e o timeout por chamada.
- Fica: `MAX_OUTPUT_TOKENS`, `TICKETS_FILE`, `TICKETS_PER_CALL`.
- Quem lê depois: `main` (para montar o adaptador), `tickets` e `report`. As features que chamam IA deixam de importá-lo.
- **Ponto de decisão (resolver no piloto):** pela fórmula, `config` continua na zona de dor (`Ce = 0`, sem classes). Há dois caminhos honestos: (a) declará-lo "estável por natureza" no ADR da métrica, já que, sem nomes de modelo e com os valores vindos do ambiente, o código dele quase não muda; ou (b) incorporar a leitura de ambiente ao ponto de composição. **Não** se introduz uma classe ou um `Protocol` em `config` só para mover o ponto no gráfico.

### `main`: o ponto de composição

- Lê `config`, cria **uma** instância de `GatewayLLM` e a entrega às features (via dependência do FastAPI ou closure). Registra os tradutores de exceção de domínio para HTTP.
- É o único componente autorizado a importar `llm` (critério da `main`, adotado já na v2).

### Fora de `app/`

- `gateway/`: configuração do LiteLLM com as quatro capacidades lógicas mapeadas para modelos **`large`**. Na v2, cada capacidade usa o mesmo provider de hoje: F1 e F4 em `gpt-fake-large`, F2 e F3 em `claude-fake-large`. Os dois `large` dão a mesma saída, mas manter o provider de hoje deixa o `/admin/calls` comparável com a v1.
- `compose.yaml`: novo serviço `gateway`, que recebe as chaves dos providers. O serviço `app` deixa de usar `env_file: .env` e recebe só `GATEWAY_URL` e `GATEWAY_API_KEY`.

## 4. Abstrações introduzidas (e as recusadas)

| Abstração | Decisão | Justificativa |
|---|---|---|
| `ports.LLMGateway` (`Protocol`) | **introduzir** | Inverte a dependência features → infraestrutura de IA. Tem 4 consumidores e 1 implementação real, e é o ponto de extensão da `main` (streaming, erro de gateway). |
| Porta para a fonte de tickets | **recusar** | `data/` é fixo e somente leitura, e `tickets` não está na zona de dor. Uma porta aqui só moveria números. |
| Classe ou `Protocol` em `config` | **recusar** | Não haveria consumidor polimórfico; seria abstração para a fórmula. |
| Interface por feature (ex.: `Classifier`) | **recusar** | Há uma implementação por feature, e o `main` as chama diretamente. Não existe variação a esconder. |
| Módulo `errors` compartilhado | **recusar** | Cada exceção de domínio pertence a uma feature. Um módulo comum criaria mais um componente estável e concreto sem ganho. |

## 5. Dependências invertidas

```mermaid
graph LR
  main --> classification & extraction & suggestion & report
  main --> llm
  main --> config
  classification & extraction & suggestion & report --> ports
  llm --> ports
  classification & extraction & suggestion & report --> schemas
  report --> tickets --> config
  report --> config
  llm -. "capacidade lógica + chave do gateway" .-> gateway[(gateway)] -.-> provider[(provider-fake)]
  main --> schemas
```

1. **Features → `llm` (concreto)** vira **features → `ports` ← `llm`**. A seta do detalhe aponta para a abstração.
2. **Features → modelo físico (`config`)** é removida da aplicação: quem decide o modelo é a configuração do gateway.
3. **`app` → credenciais dos providers** é removida: as chaves vivem só no gateway, e a aplicação usa uma chave do gateway.
4. **Features → FastAPI** é removida: as features levantam exceções de domínio, e o `main` faz a tradução para HTTP.

## 6. Como reduzir o acoplamento concreto

- **Um SDK, um formato, um destino:** só o cliente compatível com OpenAI, apontado para o gateway; sai o SDK `anthropic`.
- **Nomes lógicos em vez de modelos:** `grep -rE "gpt-fake|claude-fake" app/` deve voltar vazio.
- **Credencial fora da aplicação:** `grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` vazio; nenhuma chave de provider no ambiente do serviço `app`.
- **Configuração lida em um lugar:** o adaptador recebe parâmetros pelo construtor; não há leitura de ambiente espalhada.
- **Nada criado no import:** o cliente HTTP nasce no ponto de composição, não como efeito colateral de `import llm`.
- **Resiliência num lugar só:** SDK com `max_retries=0`; retry e fallback configurados no gateway (requisito 5, depois da tag).

## 7. Critérios mensuráveis de conclusão (tag `v2-decoupled`)

Status: todos cumpridos e verificados na tag `v2-decoupled`, com a evidência ao lado de cada item.

Comportamento:

- [x] `python -m pytest tests/characterization` passa, 30/30, contra a aplicação no compose. *(30/30 depois do piloto, em cada passo da escala e na tag.)*
- [x] `git diff v1-coupled -- tests/characterization/` não mostra diferença. *(`git diff v1-coupled v2-decoupled -- tests/characterization/` vazio.)*
- [x] Rotas, status e corpos iguais, incluindo os 422 (com o `detail` textual de período inválido). *(Fixados pela suíte, que passa sem alteração.)*
- [x] Os 502 de saída inválida da F1 e da F4 preservados no código, com o mesmo status e `detail`. A suíte não consegue exercitá-los, porque o provider simulado nunca devolve saída fora do contrato; a verificação é por revisão do diff. *(Revisão do diff: `HTTPException(502, "Classificação fora dos valores permitidos")` e `HTTPException(502, "Número de pedido em formato inválido")` da v1 viraram `InvalidClassification` e `InvalidOrderNumber` com as mesmas mensagens, mapeadas para 502 em `main.py` com o corpo `{"detail": ...}`.)*

Gateway e acoplamento concreto:

- [x] `grep -rE "gpt-fake|claude-fake" app/` vazio. *(Também com `git grep` na tag.)*
- [x] `grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` vazio; `docker compose exec app env` sem as chaves; o serviço `app` em `docker compose config` sem `env_file` com as chaves. *(O ambiente da `app` só tem `GATEWAY_URL` e `GATEWAY_API_KEY`.)*
- [x] Em `/admin/calls`, depois da suíte, cada tarefa chega ao modelo `large` esperado, e não há chamada ao provider vinda de outro lugar que não o gateway. *(13 chamadas, todas `large`; 13 requisições da `app` no log do gateway; a `app` fora da rede do provider.)*
- [x] Trocar o modelo de uma capacidade em `gateway/` e reiniciar só o `gateway` muda o modelo registrado na chamada seguinte, sem reiniciar a `app`. *(F1 para `claude-fake-large`: chamada seguinte com o modelo novo; `StartedAt` da `app` inalterado e `RestartCount` 0.)*

Estrutura (medida com `python metrics/measure.py app/helpdesk --name v2-decoupled`):

- [x] `llm` fora da zona de dor e com `Ca = 1` (só `main` o importa). *(`llm`: 1, 1, 0.50, 0.00, 0.50 em `metrics/results/v2-decoupled.csv`.)*
- [x] Nenhuma feature importa `llm` nem lê modelo físico; as features dependem de `ports` e `schemas` (e `report` também de `tickets` e `config`).
- [x] Nenhum componente na zona de dor (A < 0,5, I < 0,5 e D ≥ 0,5) além dos declarados estáveis por natureza no ADR da métrica, com justificativa. Candidatos: `schemas` e, conforme o ponto de decisão do item 3, `config`. *(Só `schemas` e `config`, declarados no [ADR 0008](adr/0008-leitura-da-metrica.md).)*
- [x] `ports` com `A = 1` (só abstrações) e consumido por todas as features. *(Na `v2-decoupled`: 5, 0, 0.00, 1.00, 0.00. Nota: na `main`, `GatewayError` entrou no port e `ports` passou a A = 0,50, D = 0,50, fora da zona mas no limite, como previsto na leitura crítica abaixo; ver [ADR 0008](adr/0008-leitura-da-metrica.md).)*

**Projeção** feita à mão a partir dos imports planejados (não é medição; serve de hipótese a confirmar):

| component | ca | ce | i | a | d |
|---|---|---|---|---|---|
| classification, extraction, suggestion | 1 | 2 | 0.67 | 0.00 | 0.33 |
| config | 3 | 0 | 0.00 | 0.00 | 1.00 |
| llm | 1 | 1 | 0.50 | 0.00 | 0.50 |
| main | 0 | 7 | 1.00 | 0.00 | 0.00 |
| ports | 5 | 0 | 0.00 | 1.00 | 0.00 |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 |

Leitura crítica da projeção:

- `llm` fica em I = 0,50, no limite da zona. Isso não é coincidência: ele fica fora da zona porque só o ponto de composição depende dele, que é exatamente a regra arquitetural. Se uma feature voltar a importá-lo, ele volta para a zona. Aqui a métrica e a regra concordam.
- Quando a `main` adicionar `GatewayError` ao port, `ports` passa a A = 0,50 e D = 0,50: fora da zona pela regra do A, mas também no limite. Acompanhar.

## 8. Estratégia de piloto

**Componente piloto: `classification` (F1).** Os motivos:

- É a feature mais simples (saída curta, ~1,1 s), então o ciclo de teste é rápido.
- Exercita todo o caminho novo de ponta a ponta: o serviço `gateway` no compose, a capacidade lógica, a chave do gateway, o cliente compatível com OpenAI, a injeção pelo `main` e a tradução da exceção de domínio.
- Permite que as outras três features continuem no caminho antigo durante o piloto, o que dá um rollback trivial.

Escopo do piloto:

1. Serviço `gateway` (LiteLLM) com a capacidade `ticket-classification` → `gpt-fake-large`, e as chaves de provider no gateway.
2. `ports.LLMGateway` e a classe `GatewayLLM` em `llm`, convivendo com `call_openai` e `call_anthropic`.
3. `classification` passa a receber o gateway e deixa de importar `llm` e `config`; o `main` faz a composição.
4. As chaves dos providers **continuam** no serviço `app` durante o piloto (as outras features ainda precisam delas). A remoção é critério da tag, não do piloto.

**Projeção** do piloto (hipótese a confirmar com a medição real):

| component | ca | ce | i | a | d |
|---|---|---|---|---|---|
| classification | 1 | 2 | 0.67 | 0.00 | 0.33 |
| llm | 4 | 2 | 0.33 | 0.00 | 0.67 (ainda na zona) |
| ports | 2 | 0 | 0.00 | 1.00 | 0.00 |
| main | 0 | 7 | 1.00 | 0.00 | 0.00 |

Durante o piloto, `llm` continua na zona de dor porque três features ainda o importam. Isso é esperado: o piloto não é avaliado pela posição de `llm`, e sim pelo que ele ensina:

- Se a projeção se confirma.
- Se o LiteLLM preserva a saída (suíte da F1 verde, `/admin/calls` com `gpt-fake-large` e `task=classify`).
- Se a tradução de formato quebra algo (`max_tokens`, mensagens, erros).
- Quanto custa a injeção no `main`.

Critério para escalar: suíte inteira verde (as outras features não podem regredir), `/admin/calls` coerente e medição registrada aqui (antes e depois). Se a medição divergir da projeção, a divergência é investigada e registrada como revisão do plano antes de seguir.

Ordem depois do piloto: `extraction` (mesmo provider e formato da F1), `suggestion` (primeira pelo caminho Anthropic via gateway; saída longa, ~16 s, testa o timeout de 25 s), `report` (34 lotes; testa o volume pelo gateway). Depois: remover `call_openai`, `call_anthropic` e o SDK `anthropic`, limpar `config` e tirar as chaves do serviço `app`.

## 9. Validação com testes

- **Portão de cada passo:** `python -m pytest tests/characterization`, com o compose no ar e modelos `large` atrás de todas as capacidades. Nenhum passo é aceito com teste vermelho, e a suíte não é editada até a tag (`git diff v1-coupled -- tests/characterization/` vazio é critério).
- **Rede de segurança contra falso verde:** depois de cada passo, conferir em `/admin/calls` que a chamada da feature migrada passou pelo gateway (modelo e tarefa esperados), e não pelo caminho antigo. Teste verde com tráfego no lugar errado não conta.
- **O que a suíte não cobre:** comportamento sob falha do provider (500, timeout). Na v1 isso é exatamente a dor, e não é contrato a preservar. É verificado à parte, pelos critérios do requisito 5, depois da tag.
- **Testes do script de métrica:** `python -m pytest metrics/tests` antes de cada medição, para garantir que a régua não mudou.
- **Sem novos testes de unidade por padrão.** Só entram se o agente precisar de um ciclo mais rápido que os ~55 s da suíte (ex.: features com um `LLMGateway` falso em memória). Nesse caso, ficam fora de `tests/characterization/`.

## 10. Validação com a métrica

- Medir depois do piloto e depois de cada feature migrada (`python metrics/measure.py app/helpdesk --name <etapa> --out <scratch>`), e versionar só as medições exigidas (`v2-decoupled` e, depois, `main`).
- Comparar cada medição com a projeção. A métrica **orienta**, não decide:
  - Um componente que se move na direção esperada confirma o desenho.
  - Um componente que se move para o lado errado é sinal para investigar o **código**, não para ajustar imports.
- Regras contra desenhar para a fórmula:
  - nenhum import existe só para mudar I;
  - nenhuma classe abstrata existe sem consumidor que dependa dela e sem um motivo concreto (inversão, substituição ou extensão prevista com consumidor);
  - nenhum componente de feature, nem o que chama o gateway, entra na lista de exceções;
  - cada exceção ("estável por natureza") vai para o ADR da métrica, com o motivo pelo qual o componente quase não muda.
- A leitura final (o que saiu de onde, e por quê) vai para a seção "Métrica" do README, com os três gráficos.

## Piloto: medição antes e depois

Executado em 2026-12-10 em `classification`, com o escopo do item 8: serviço `gateway` (LiteLLM `v1.102.1`) com as quatro capacidades definidas, `ports.LLMGateway`, `llm.GatewayLLM` convivendo com `call_openai`/`call_anthropic`, `classification` recebendo o gateway pelo `main`, e `InvalidClassification` no lugar de `HTTPException`.

| component | antes (v1) ca,ce,i,a,d | depois do piloto ca,ce,i,a,d | projeção do piloto |
|---|---|---|---|
| classification | 1,3,0.75,0.00,0.25 | 1,2,0.67,0.00,0.33 | igual |
| llm | 4,1,0.20,0.00,0.80 | 4,2,0.33,0.00,0.67 (zona de dor) | igual |
| config | 6,0,0.00,0.00,1.00 | 6,0,0.00,0.00,1.00 | igual |
| ports | (não existia) | 2,0,0.00,1.00,0.00 | igual |
| main | 0,5,1.00,0.00,0.00 | 0,7,1.00,0.00,0.00 | igual |
| extraction, suggestion, report, schemas, tickets | sem mudança | sem mudança | igual |

Verificações do piloto:

- Suíte de caracterização: 30/30, sem editar a suíte.
- Gateway: 5 requisições `POST /chat/completions` vindas da `app` no log do LiteLLM, exatamente as 5 classificações da suíte. As outras 8 chamadas da suíte (extract, suggest, topics) ainda foram direto ao provider, como previsto.
- `/admin/calls`: as 5 chamadas `classify` chegaram em `openai` / `gpt-fake-large`, com a mesma saída da v1.
- Cada capacidade testada direto no gateway antes do piloto: mesma saída da v1, e uma chave de provider usada no gateway foi recusada (`400`).

A medição bateu com a projeção em todos os componentes, então a escala seguiu a ordem planejada.

### Escala incremental, passo a passo

A primeira execução da escala (commit `fb2a851`) migrou as três features e fez a limpeza num único bloco, com testes só no fim. Para cumprir "testes depois de cada mudança, métrica depois de cada grupo", a escala foi refeita incrementalmente a partir do commit do piloto (`9c74a22`), em 2026-12-10, e o resultado final conferido contra a tag `v2-decoupled`.

Cada passo foi validado do mesmo jeito: rebuild da `app` (com conferência de que o código dentro da imagem era o da etapa), suíte de caracterização inteira, contagem de requisições de inferência no log do gateway contra as chamadas no `/admin/calls`, resolução de `provider-fake` a partir da `app`, chaves de provider no ambiente da `app` e métrica.

| Passo | Mudança | Suíte | Gateway / provider | App alcança o provider? | Chaves na app |
|---|---|---|---|---|---|
| piloto | classification | 30/30 | 5 / 13 | sim | 2 |
| A | + extraction (`order-extraction`, `InvalidOrderNumber`) | 30/30 | 10 / 13 | sim | 2 |
| B | + suggestion (`reply-suggestion`; 1ª pelo caminho Anthropic via gateway) | 30/30 | 12 / 13 | sim | 2 |
| C | + report (`topics-report`, `InvalidPeriod`) | 30/30 | 13 / 13 | sim | 2 |
| D | limpeza: `llm` só com o adaptador, `config` sem chaves/URLs/modelos, sem SDK `anthropic`, `app` sem `env_file` e só na rede `frontend` | 30/30 | 13 / 13 | **não** (`gaierror`) | **0** |

Métrica por passo (só os componentes que mudam):

| component | piloto | A | B | C | D (= v2) |
|---|---|---|---|---|---|
| llm (ca,ce → i, d) | 4,2 → 0.33, **0.67** | 3,2 → 0.40, **0.60** | 2,2 → 0.50, 0.50 | 1,2 → 0.67, 0.33 | 1,1 → 0.50, 0.50 |
| config (ca) | 6 | 5 | 4 | 4 | 3 |
| ports (ca) | 2 | 3 | 4 | 5 | 5 |
| extraction (ce → i, d) | 3 → 0.75, 0.25 | 2 → 0.67, 0.33 | = | = | = |
| suggestion (ce → i, d) | 3 → 0.75, 0.25 | = | 2 → 0.67, 0.33 | = | = |
| report (ce → i, d) | 4 → 0.80, 0.20 | = | = | 4 → 0.80, 0.20 | = |

Em negrito, os passos em que `llm` estava na zona de dor. No D, o resultado ficou idêntico à tag: `git diff v2-decoupled -- app/ compose.yaml` vazio.

O que a sequência mostra:

- **A métrica acompanhou o desenho.** `llm` sai da zona de dor quando o número de features que o importam cai para o ponto em que só o `main` e uma feature restam (passo B). Na v2 ele fica com `Ca = 1`.
- **Onde a métrica e o desenho divergem.** Do passo C para o D, o D de `llm` *sobe* de 0,33 para 0,50, porque a limpeza removeu a dependência `llm → config` (o adaptador passou a receber tudo pelo construtor) e isso reduz o I. Pela fórmula parece piora; pelo desenho é melhora: uma dependência a menos, configuração lida num só lugar e nenhuma chave de provider no componente. A mudança foi mantida. É o caso concreto de "a métrica orienta, não decide".
- **No `report`, a métrica não muda** (troca `llm` por `ports`, `Ce` continua 4), embora a dependência concreta tenha sido invertida. Mais um sinal de que o número sozinho não descreve a qualidade da dependência.
- **"Todas as chamadas passam pelo gateway" e "nenhuma chamada direta é possível" são critérios diferentes.** O passo C já cumpria o primeiro (13/13), mas só o D cumpre o segundo: até ali, a `app` ainda tinha as chaves e a rota até o provider.

### Depois da escala (v2)

| component | ca | ce | i | a | d |
|---|---|---|---|---|---|
| classification, extraction, suggestion | 1 | 2 | 0.67 | 0.00 | 0.33 |
| config | 3 | 0 | 0.00 | 0.00 | 1.00 |
| llm | 1 | 1 | 0.50 | 0.00 | 0.50 |
| main | 0 | 7 | 1.00 | 0.00 | 0.00 |
| ports | 5 | 0 | 0.00 | 1.00 | 0.00 |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 |

Igual à projeção do item 7. `llm` saiu da zona de dor (D de 0,80 para 0,50), com `Ca = 1` (só `main`). Restam na zona apenas `schemas` e `config`, os dois candidatos a "estável por natureza".

## Revisões do plano

1. **Rede separada entre a aplicação e o provider (acréscimo).** O plano previa provar "toda chamada passa pelo gateway" só pela ausência de chaves e pelo `/admin/calls`. Mas o `/admin/calls` não registra a origem da chamada, então ele mostra *o que* chegou ao provider, não *por onde*. Revisão: o `compose.yaml` passou a ter duas redes, `frontend` (edge, app, gateway) e `backend` (gateway, provider-fake). A `app` deixou de resolver o nome `provider-fake` (`gaierror`), e a garantia passou de convenção a topologia. Não é um serviço novo.
2. **Decisão sobre `config` adiada para o ADR da métrica.** O plano dizia "resolver no piloto", mas o piloto não trouxe informação nova sobre isso. A limpeza deixou `config` só com o endereço e a chave do gateway (lidos do ambiente), o timeout e os parâmetros dos tickets; a decisão entre declará-lo estável por natureza ou incorporá-lo ao `main` fica para o ADR da métrica, com esse conteúdo final à vista.
3. **Tradução de erros num mapa único.** Em vez de um handler por exceção, o `main` tem um mapa `exceção de domínio → status` e um único handler que devolve `{"detail": str(exc)}`. É o mesmo corpo que o `HTTPException` produzia.

## Handoff para o agente de IA

- **Agente:** Claude Code (modelo Claude Opus 5.5), na mesma sessão em que o diagnóstico, a suíte e a métrica foram construídos.
- **O que foi entregue ao agente:**
  - este plano;
  - as restrições do desafio (não alterar `provider-fake/`, `edge/`, `data/`; manter `large`; nada de modelo físico ou chave de provider em `app/`);
  - a suíte de caracterização como portão;
  - o script de métrica, com as projeções do piloto e da v2 calculadas antes de mexer no código;
  - a exigência de demonstrar pelo `/admin/calls` que as chamadas chegam ao provider só pelo gateway.
- **Como a suíte foi usada:**
  - rodada contra a v1 restaurada antes da tag `v1-coupled`;
  - rodada depois do piloto e depois da escala, sempre sem edição (30/30 nas três vezes);
  - teste verde só foi aceito com tráfego conferido: contagem de requisições da `app` no log do gateway igual ao número de chamadas no `/admin/calls` (13 = 13 na v2).
- **Como a métrica foi usada:** a medição real do piloto e a da v2 foram comparadas componente a componente com as projeções. Ambas bateram. Uma divergência teria levado à revisão do plano antes de seguir.
- **Escala refeita incrementalmente:** a primeira execução migrou as três features e fez a limpeza num único bloco. Ela foi refeita passo a passo (A–D acima), com a suíte e a métrica a cada passo, e o resultado foi conferido como idêntico à tag `v2-decoupled`.
- **Correções feitas durante o trabalho:**
  - A primeira contagem no log do gateway deu zero, porque o filtro procurava `/v1/chat/completions` e o SDK chama `/chat/completions`. Foi tratada como erro de verificação, não como sucesso, e refeita.
  - Um `docker compose up --build` logo depois de um `git checkout` reaproveitou a imagem antiga. Desde então, toda reconstrução é seguida de uma conferência do arquivo dentro do container.
