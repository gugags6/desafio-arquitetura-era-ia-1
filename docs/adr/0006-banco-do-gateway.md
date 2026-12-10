# 0006. Adicionar um Postgres (`gateway-db`) exclusivo do gateway

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

A governança ([0005](0005-governanca-chaves-orcamento-limites.md)) exige chaves virtuais com orçamento e limite de requisições. Na v2, o LiteLLM rodava sem banco: nessa configuração ele só aceitava a master key, e uma chave diferente era recusada com `400` e a mensagem "No connected db". Toda chave adicional, e com ela todo orçamento e limite por chave, dependia de um banco. A restrição do desafio exige um ADR, a partir de um requisito, para todo serviço além de `provider-fake`, `edge`, `app` e `gateway`.

## Problema

Onde guardar as chaves virtuais, seus limites e o gasto acumulado de cada uma, sem passo manual e sem mudar a aplicação?

## Opções consideradas

1. **Sem banco, só a master key.** Não atende o requisito: não há chave com orçamento nem chave com limite de requisições separada da chave de administração.
2. **Banco gerenciado ou externo.** Viola a restrição de o fluxo do avaliador não depender de serviço externo além das imagens públicas.
3. **Postgres em container no compose**, imagem pública `postgres:16-alpine`, usado só pelo gateway. O LiteLLM documenta o Postgres como banco das chaves virtuais (via Prisma); outros bancos não foram testados.
4. **Embutir o banco no container do gateway.** Fugiria do modelo da imagem oficial e misturaria dois processos com ciclos de vida diferentes.

## Decisão

Opção 3: serviço `gateway-db` com `postgres:16-alpine`.

- Só na rede `backend`, sem porta publicada no host; a `app` não o alcança.
- O `gateway` recebe `DATABASE_URL=postgresql://litellm:litellm@gateway-db:5432/litellm` e só sobe depois do healthcheck `pg_isready` do banco.
- As chaves são criadas pelo `gateway/bootstrap_keys.py`, dentro do próprio container do gateway: não há serviço de bootstrap separado.
- Sem volume nomeado: o estado vive no container do banco.

## Justificativa

- O requisito "pelo menos uma chave com orçamento e uma com limite de requisições, recusadas antes do provider" só é atendido pelo LiteLLM com chaves virtuais, e elas exigem o banco.
- Um banco exclusivo do gateway mantém o estado de governança junto do único serviço que o usa.
- A persistência das chaves entre recriações do ambiente não é necessária: o bootstrap recria as chaves a partir de `gateway/keys.json` em toda subida.

## Consequências

Positivas:

- Chaves virtuais, orçamento e limite por chave funcionando com `docker compose up`, sem passo manual.
- A aplicação não muda: continua usando só `GATEWAY_URL` e `GATEWAY_API_KEY`.

Negativas:

- Mais um serviço para subir e vigiar. O gateway passa a depender do banco: sem ele, não sobe.
- Sem volume nomeado, o gasto acumulado por chave se perde quando o container do banco é recriado (por exemplo, num `docker compose down`). Num ambiente real, isso zeraria os orçamentos do período; aqui é aceitável porque o fluxo é de avaliação local.
- A subida fica mais longa: o gateway espera o banco, roda `prisma migrate deploy` (171 migrações do LiteLLM v1.102.1 numa base vazia) e só fica saudável depois que o bootstrap cria a chave da app.

## Evidências observadas

- Na v2 (sem banco), uma chave diferente da master key foi recusada com `400` e "No connected db" (2026-12-10).
- Com o banco, `tests/gateway/test_governance.py::test_chaves_criadas_na_subida_com_os_limites_declarados` confirma, via `/key/info`, as 3 chaves de `gateway/keys.json` com os limites declarados, e os testes de orçamento e limite passam (24/24 na suíte `tests/gateway`, 2026-12-10).
- `docker compose config` mostra `gateway-db` só na rede `backend`, sem `ports`.
- Log do gateway: `Datasource "client": PostgreSQL database "litellm", schema "public" at "gateway-db:5432"` e `171 migrations found in prisma/migrations`.
