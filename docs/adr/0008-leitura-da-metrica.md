# 0008. Ler a métrica de acoplamento como guia, com `schemas` e `config` declarados estáveis por natureza

- Status: aceita
- Data: 2026-12-10
- Nível: software

## Contexto

A régua do requisito 3 mede, por módulo de `app/helpdesk/`, Ca, Ce, I = Ce/(Ce+Ca), A (classes que herdam de `typing.Protocol` ou `abc.ABC` sobre o total de classes) e D = |A + I − 1|. A zona de dor é A < 0,5, I < 0,5 e D ≥ 0,5. O script é `metrics/measure.py` (análise estática com `ast`, só biblioteca padrão), e as interpretações da régua estão documentadas no topo dele:

- import relativo ou absoluto com o prefixo do pacote;
- todo import conta, inclusive dentro de funções;
- só herança direta de `Protocol`/`ABC` conta como abstrata;
- arredondamento meio-para-cima sobre frações exatas.

Medições versionadas (`metrics/results/`):

| Componente | v1-coupled (Ca, Ce, I, A, D) | v2-decoupled | main |
|---|---|---|---|
| `classification` | 1, 3, 0,75, 0, 0,25 | 1, 2, 0,67, 0, 0,33 | 1, 2, 0,67, 0, 0,33 |
| `extraction` | 1, 3, 0,75, 0, 0,25 | 1, 2, 0,67, 0, 0,33 | 1, 2, 0,67, 0, 0,33 |
| `suggestion` | 1, 3, 0,75, 0, 0,25 | 1, 2, 0,67, 0, 0,33 | 1, 2, 0,67, 0, 0,33 |
| `report` | 1, 4, 0,80, 0, 0,20 | 1, 4, 0,80, 0, 0,20 | 1, 4, 0,80, 0, 0,20 |
| `llm` | **4, 1, 0,20, 0, 0,80** | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 |
| `ports` | — | 5, 0, 0, 1,00, 0 | 6, 0, 0, 0,50, 0,50 |
| `tickets` | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 | 1, 1, 0,50, 0, 0,50 |
| `main` | 0, 5, 1,00, 0, 0 | 0, 7, 1,00, 0, 0 | 0, 8, 1,00, 0, 0 |
| `config` | **6, 0, 0, 0, 1,00** | **3, 0, 0, 0, 1,00** | **3, 0, 0, 0, 1,00** |
| `schemas` | **5, 0, 0, 0, 1,00** | **5, 0, 0, 0, 1,00** | **5, 0, 0, 0, 1,00** |

Em negrito, os componentes na zona de dor. A medição da `main` foi feita em 2026-12-10, sobre o código com os modos de execução do requisito 6.

## Problema

1. Como usar a métrica para orientar a refatoração sem deixar que ela determine o desenho sozinha?
2. Os componentes que continuam na zona de dor na `main` (`config` e `schemas`) são problemas reais ou falsos positivos da fórmula? O desafio exige que nenhum componente fique na zona de dor, exceto os declarados aqui com justificativa; o componente que chama o gateway (`llm`) e os componentes das features não podem ser exceção.

## Opções consideradas

1. **Zerar a zona de dor a qualquer custo.** Exemplos: um `Protocol` em `config` ou em `schemas`, um import extra para subir o I, ou mover `GatewayError` para outro módulo só para recuperar o A de `ports`. Isso move pontos no gráfico sem mudar a capacidade de evoluir o código.
2. **Incorporar `config` ao ponto de composição** (`main.py` lê o ambiente e passa todos os valores por parâmetro). `config` sumiria da medição, mas `main.py` acumularia a leitura de ambiente e os parâmetros de ajuste de todas as features, e `tickets` e `report` passariam a receber constantes por parâmetro só para isso.
3. **Usar a métrica como sinal, verificar cada caso no código e declarar como exceção só o que é concreto, muito usado e quase nunca muda de um jeito que obrigue os dependentes a mudar.**

## Decisão

Opção 3.

- **Alvo real da refatoração:** `llm` (o componente que chama o modelo) e as features. Na v1, `llm` estava na zona de dor de verdade: concreto, com 4 dependentes, e volátil pelo conteúdo (dois SDKs, base URLs, defaults de timeout e retry). Ele saiu da zona pela inversão de dependência ([0002](0002-capacidades-logicas.md)), não por artifício: as features passaram a depender da porta `ports.LLMGateway`, e só `main` importa `llm`.
- **Exceções declaradas, estáveis por natureza:**
  - **`schemas`**: modelos pydantic do contrato HTTP (`TicketInput`, `Classification`, `OrderData`, `PeriodInput`, `Topic`, `TopicsReport`). São tipos de valor sem comportamento, e o enunciado fixa o que cada feature recebe e produz. Têm 5 dependentes porque descrevem o contrato que todos compartilham. Quando um deles muda, a mudança vem do contrato, e os dependentes precisariam mudar de qualquer forma; uma abstração sobre eles não teria um segundo implementador.
  - **`config`**: só valores, sem classes nem lógica. São o endereço e a chave do gateway (lidos do ambiente), timeouts por modo de execução, tamanho do lote, caminho do arquivo de tickets e paralelismo da F3. Desde a v2 não contém mais nada de provider (chaves, URLs, modelos físicos), que era o que o tornava volátil de verdade na v1. Seus 3 dependentes (`main`, `report`, `tickets`) leem constantes pelo nome. Mudar um valor (por exemplo, um timeout) não obriga nenhum dependente a mudar, e por isso a rigidez que a zona de dor aponta não se materializa. A opção 2 foi recusada porque espalharia parâmetros sem ganho de desenho.
- **Não são exceção** (e não estão na zona): `llm` (I 0,50), as features (`classification`/`extraction`/`suggestion` I 0,67; `report` I 0,80), `tickets` (I 0,50) e `ports` (A 0,50).

## Justificativa

- A fórmula não distingue "estável porque é difícil de mudar" de "estável porque não tem motivo para mudar". Tipos de valor e constantes caem na zona por construção (Ce = 0, sem classes), e o requisito 3 prevê declará-los.
- As abstrações que ajudariam a fórmula sem ajudar o código foram recusadas no plano de refatoração ([docs/refactoring-plan.md](../refactoring-plan.md)): `Protocol` em `config`, porta para `tickets`, uma interface por feature e um módulo `errors` comum.
- A métrica orientou decisões reais: mostrou que `llm` era o ponto de rigidez e que a porta precisava ser o destino das dependências das features.
- A métrica nem sempre melhora quando o desenho melhora. Na escala incremental, o D de `llm` passou por 0,67 → 0,60 → 0,50 → 0,33 → 0,50. O último passo, a limpeza que tirou chaves e URLs da aplicação, "piorou" o número porque removeu a dependência `llm → config`, e ainda assim melhorou o desenho: o adaptador passou a receber tudo pelo construtor.
- Do mesmo modo, `ports` foi de A 1,00 (v2) para 0,50 (`main`) quando `GatewayError` entrou na porta. A exceção faz parte do contrato da porta (o adaptador a levanta; o ponto de composição a traduz em `503`), e ali é o lugar dela.

## Consequências

Positivas:

- A leitura da métrica fica explicada e reproduzível: qualquer pessoa pode rodar o script nas três versões e chegar aos mesmos números e às mesmas exceções.
- O critério de pronto da refatoração continua objetivo: nenhum componente na zona de dor além de `schemas` e `config`.

Negativas e pontos a vigiar:

- Se `config` voltar a receber detalhes de provider, ou lógica, a exceção deixa de valer.
- Se `schemas` ganhar comportamento (regras de negócio, conversões), a exceção deixa de valer.
- `ports` está na fronteira (A = 0,50): mais uma classe concreta ali o colocaria na zona de dor (A < 0,5 com I = 0 e D ≥ 0,5). Uma nova exceção de porta exige reavaliar onde ela mora.
- `llm` e `tickets` estão em I = 0,50, D = 0,50, fora da zona só porque I não é menor que 0,5. Um novo dependente direto de qualquer um deles os colocaria na zona. Para `llm`, isso só aconteceria se uma feature voltasse a importá-lo, o que violaria [0002](0002-capacidades-logicas.md).

## Evidências observadas

```
$ python metrics/measure.py app/helpdesk --name main
component,ca,ce,i,a,d
classification,1,2,0.67,0.00,0.33
config,3,0,0.00,0.00,1.00  <- zona de dor
extraction,1,2,0.67,0.00,0.33
llm,1,1,0.50,0.00,0.50
main,0,8,1.00,0.00,0.00
ports,6,0,0.00,0.50,0.50
report,1,4,0.80,0.00,0.20
schemas,5,0,0.00,0.00,1.00  <- zona de dor
suggestion,1,2,0.67,0.00,0.33
tickets,1,1,0.50,0.00,0.50
```

- `metrics/results/v1-coupled.csv` bate com o cálculo manual registrado antes do script, e `metrics/tests/test_measure.py` (35 testes) confere a régua em pacotes sintéticos e na v1.
- Gráficos A × I com a Main Sequence: `metrics/results/{v1-coupled,v2-decoupled,main}.svg`.
- Medições antes e depois do piloto e da escala incremental: [docs/refactoring-plan.md](../refactoring-plan.md).
