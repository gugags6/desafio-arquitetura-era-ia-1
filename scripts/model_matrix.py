"""Matriz large × mini do provider simulado, derivada do próprio código dele (somente leitura).

Executa offline as funções puras de provider-fake/app/tasks.py sobre os 5.000 tickets de
data/tickets.jsonl, com as fórmulas de tokens, latência e preço do provider (README dele):
tokens = ceil(chars/4); latência sem streaming = ttft + tokens de saída / tokens por segundo.
Nada é chamado pela rede e nada é alterado. Evidência do ADR de fallback (docs/adr/0004).

Uso: python scripts/model_matrix.py            (~1 min; só biblioteca padrão)
"""
import json, math, sys

sys.dont_write_bytecode = True  # não grava __pycache__ dentro de provider-fake/
from collections import Counter
from pathlib import Path

repo = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1])
sys.path.insert(0, f"{repo}/provider-fake/app")
import tasks  # noqa: E402  (apenas stdlib)

MODELS = {
    "gpt-fake-large": ("large", 0.8, 40, 2.50, 10.00),
    "gpt-fake-mini": ("mini", 0.3, 150, 0.15, 0.60),
    "claude-fake-large": ("large", 0.8, 40, 3.00, 15.00),
    "claude-fake-mini": ("mini", 0.3, 150, 0.80, 4.00),
}
tok = lambda s: math.ceil(len(s) / 4) if s else 0
tickets = [json.loads(l) for l in open(f"{repo}/data/tickets.jsonl", encoding="utf-8")]


def call(task, content, model):
    size, ttft, tps, pin, pout = MODELS[model]
    out = tasks.generate(task, content, size)
    i, o = tok(f"TASK: {task}\n{content}"), tok(out)
    return out, i, o, ttft + o / tps, (i * pin + o * pout) / 1e6


# --- tarefas por ticket: média sobre os 5000 tickets ---
for task in ("classify", "suggest", "extract"):
    print(f"\n== {task}")
    outs = {}
    for m in MODELS:
        agg = [call(task, t["text"], m) for t in tickets]
        outs[m] = [a[0] for a in agg]
        n = len(agg)
        print(f"  {m:18} in={sum(a[1] for a in agg)/n:6.1f} out={sum(a[2] for a in agg)/n:6.1f} "
              f"lat_avg={sum(a[3] for a in agg)/n:5.2f}s lat_max={max(a[3] for a in agg):5.2f}s "
              f"custo/ticket=${sum(a[4] for a in agg)/n:.6f} custo/5000=${sum(a[4] for a in agg):.4f}")
    same_l = sum(a == b for a, b in zip(outs["gpt-fake-large"], outs["claude-fake-large"]))
    same_lm = sum(a == b for a, b in zip(outs["gpt-fake-large"], outs["gpt-fake-mini"]))
    print(f"  large==large: {same_l}/5000   large==mini: {same_lm}/5000")
    if task == "extract":
        c = Counter()
        for L, M in zip(outs["gpt-fake-large"], outs["gpt-fake-mini"]):
            L, M = json.loads(L), json.loads(M)
            c["order_diff"] += L["order_number"] != M["order_number"]
            c["order_wrong_mini_nonnull"] += L["order_number"] != M["order_number"] and M["order_number"] is not None
            c["order_mini_null_large_not"] += M["order_number"] is None and L["order_number"] is not None
            c["large_has_product"] += L["product"] is not None
            c["mini_has_product"] += M["product"] is not None
            c["large_has_order"] += L["order_number"] is not None
        print("  ", dict(c))

# --- topics: mês inteiro em lotes de 150 (como o app faz) ---
print("\n== topics (mês inteiro, 34 lotes de 150, sequencial)")
res = {}
for m in MODELS:
    tot_i = tot_o = lat = cost = 0; maxi = 0; outs = []
    for k in range(0, 5000, 150):
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in tickets[k:k + 150])
        out, i, o, l, c = call("topics", content, m)
        tot_i += i; tot_o += o; lat += l; cost += c; maxi = max(maxi, i); outs.append(out)
    res[m] = outs
    print(f"  {m:18} in={tot_i} out={tot_o} max_in_lote={maxi} lat_seq={lat:6.1f}s "
          f"lat_lote_max={max(MODELS[m][1] + tok(x)/MODELS[m][2] for x in outs):.2f}s custo=${cost:.4f}")
print("  large==mini (todos os lotes):", res["gpt-fake-large"] == res["gpt-fake-mini"])

# --- exemplo do README ---
ex = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
print("\n== exemplo README")
for task in ("classify", "extract"):
    for m in ("gpt-fake-large", "gpt-fake-mini"):
        print(f"  {task} {m}: {call(task, ex, m)[0]}")
for m in ("claude-fake-large", "claude-fake-mini"):
    out = call("suggest", ex, m)
    print(f"  suggest {m}: chars={len(out[0])} out_tokens={out[2]} lat={out[3]:.2f}s")
