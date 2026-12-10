# Decisões de arquitetura (ADRs)

Um arquivo por decisão, no formato de `0000-template.md` ampliado com Problema, Justificativa e Evidências observadas. Todas as medições citadas foram feitas em 2026-12-10 com o provider simulado.

| ADR | Decisão | Nível |
|---|---|---|
| [0001](0001-ai-gateway-litellm.md) | Colocar um AI Gateway (LiteLLM Proxy) entre a aplicação e os providers | solução |
| [0002](0002-capacidades-logicas.md) | Pedir capacidades lógicas por uma porta; o mapeamento para modelos físicos fica no gateway | software |
| [0003](0003-resiliencia-timeout-retry-backoff.md) | Timeout, retry e backoff: retry só no gateway, timeout em todas as camadas | solução |
| [0004](0004-politica-de-fallback.md) | Fallback técnico em toda capacidade; fallback com modelo mini decidido por feature | solução |
| [0005](0005-governanca-chaves-orcamento-limites.md) | Cada aplicação usa uma chave própria do gateway, com teto de gasto mensal e limite de requisições | corporativa |
| [0006](0006-banco-do-gateway.md) | Adicionar um Postgres (`gateway-db`) exclusivo do gateway | solução |
| [0007](0007-modos-de-execucao.md) | Modo de execução de cada feature: síncrono (F1, F4), streaming SSE (F2) e Asynchronous Request-Reply (F3) | solução |
| [0008](0008-leitura-da-metrica.md) | Ler a métrica de acoplamento como guia, com `schemas` e `config` declarados estáveis por natureza | software |

Serviços além de `provider-fake`, `edge`, `app` e `gateway`: só o `gateway-db`, justificado no [0006](0006-banco-do-gateway.md).
