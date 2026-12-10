"""Cria (ou atualiza) as chaves virtuais de gateway/keys.json assim que o proxy fica pronto.

Roda em segundo plano dentro do container do gateway (ver start.sh). Idempotente: se a
chave já existe no banco, só reaplica os limites. Usa a master key, que nunca sai do gateway.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:4000"
MASTER = os.environ["LITELLM_MASTER_KEY"]
LIMITS = ("models", "max_budget", "budget_duration", "rpm_limit")


def call(path: str, body: dict | None = None) -> tuple[int, str]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {MASTER}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()
    except OSError as err:
        return 0, str(err)


def upsert(spec: dict) -> None:
    value = os.environ[spec["key_env"]]
    limits = {k: spec[k] for k in LIMITS if k in spec}
    status, body = call("/key/generate", {"key": value, "key_alias": spec["key_alias"], **limits})
    if status == 200:
        print(f"[bootstrap] chave criada: {spec['key_alias']}", flush=True)
        return
    status, body = call("/key/update", {"key": value, **limits})
    if status != 200:
        raise RuntimeError(f"{spec['key_alias']}: {status} {body[:300]}")
    print(f"[bootstrap] chave atualizada: {spec['key_alias']}", flush=True)


def main() -> int:
    specs = json.load(open(os.path.join(os.path.dirname(__file__), "keys.json"), encoding="utf-8"))["keys"]
    deadline = time.time() + 180
    pending = list(specs)
    while pending and time.time() < deadline:
        try:
            upsert(pending[0])
            pending.pop(0)
        except RuntimeError as err:  # proxy ou banco ainda subindo
            print(f"[bootstrap] aguardando: {err}", flush=True)
            time.sleep(2)
    if pending:
        print(f"[bootstrap] FALHOU: {[s['key_alias'] for s in pending]}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    # espera o proxy responder antes da primeira tentativa
    for _ in range(90):
        if call("/health/liveliness")[0] == 200:
            break
        time.sleep(2)
    raise SystemExit(main())
