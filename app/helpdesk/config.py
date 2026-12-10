import os

# AI Gateway: a aplicação conhece só o endereço e a chave do próprio gateway.
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:4000")
GATEWAY_API_KEY = os.environ["GATEWAY_API_KEY"]
# Acima dos ~16 s da sugestão (síncrona na v2) e abaixo dos 30 s da borda.
GATEWAY_TIMEOUT_SECONDS = float(os.environ.get("GATEWAY_TIMEOUT_SECONDS", "25"))

MAX_OUTPUT_TOKENS = 2000

TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150
