import os

# AI Gateway: a aplicação conhece só o endereço e a chave do próprio gateway.
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:4000")
GATEWAY_API_KEY = os.environ["GATEWAY_API_KEY"]

# Timeouts da aplicação, sempre acima do pior caso da cadeia do gateway (gateway/config.yaml),
# para o erro explícito do gateway chegar primeiro, e abaixo dos 30 s da borda.
# F1 e F4 (síncronas): pior caso do gateway 12 s (3 destinos × 4 s); resposta em até 15 s.
SYNC_TIMEOUT_SECONDS = 13.0
# F2 (streaming): espera máxima pelo primeiro trecho e entre trechos (gateway: 3 × 4 s até o 1º trecho).
STREAM_TIMEOUT_SECONDS = 14.0
# F3 (em segundo plano, fora da borda): cada lote; pior caso do gateway 45 s (3 destinos × 15 s).
REPORT_CALL_TIMEOUT_SECONDS = 50.0

MAX_OUTPUT_TOKENS = 2000

TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150  # o maior lote do mês tem 6.729 tokens de entrada; o contexto é de 8.000

# F3 assíncrona: lotes em paralelo por relatório e relatórios em andamento ao mesmo tempo.
REPORT_PARALLEL_CALLS = 12
REPORTS_RUNNING = 2
REPORT_RETRY_AFTER_SECONDS = 5
