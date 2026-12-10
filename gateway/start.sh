#!/bin/sh
# Sobe o LiteLLM Proxy e, em paralelo, cria as chaves virtuais (sem passo manual).
python /gateway/bootstrap_keys.py &
exec docker/prod_entrypoint.sh --config /gateway/config.yaml --port 4000
