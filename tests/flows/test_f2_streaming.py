"""F2 (sugestão de resposta): streaming SSE pela borda.

- Content-Type text/event-stream; trechos `data: {"chunk": ...}` e `event: end` no encerramento;
- primeiro trecho em até 1,5 s e antes da metade do tempo total;
- trechos chegam progressivamente (a borda não acumula a resposta);
- falha no meio do stream vira `event: error` dentro do próprio stream;
- falha antes do primeiro trecho vira erro HTTP explícito (nada foi enviado ainda).
"""

import json
from pathlib import Path

from flows_helpers import TICKET, calls, fail, stream_suggestion

GOLDEN = json.loads((Path(__file__).parents[1] / "characterization" / "golden" / "suggestion_TK-00042.json")
                    .read_text(encoding="utf-8"))["body"]["suggestion"]


def test_contrato_sse_com_evento_end():
    stream = stream_suggestion()
    assert stream.status == 200
    assert stream.headers["content-type"] == "text/event-stream"
    assert stream.headers["cache-control"] == "no-cache"
    *chunks, last = stream.events
    assert all(event == "message" and set(data) == {"chunk"} for event, data, _ in chunks)
    assert last[:2] == ("end", {"ticket_id": "TK-00042"})
    assert stream.text == GOLDEN
    assert [(c["model"], c["stream"], c["status"]) for c in calls()] == [("claude-fake-large", True, 200)]


def test_primeiro_trecho_em_ate_1_5s_e_antes_da_metade_do_total():
    stream = stream_suggestion()
    first_chunk_at = stream.chunks[0][1]
    assert first_chunk_at <= 1.5
    assert first_chunk_at < stream.total / 2


def test_trechos_chegam_progressivamente_sem_buffering():
    stream = stream_suggestion()
    times = [t for _, t in stream.chunks]
    # A geração leva ~16 s: se a borda acumulasse a resposta, tudo chegaria no mesmo instante.
    assert times[-1] - times[0] >= 10
    seconds_with_arrivals = {int(t) for t in times}
    assert len(seconds_with_arrivals) >= 10


def test_falha_no_meio_do_stream_vira_evento_error():
    fail("anthropic", "midstream_error")
    stream = stream_suggestion()
    assert stream.status == 200
    assert stream.headers["content-type"] == "text/event-stream"
    *chunks, last = stream.events
    assert chunks, "parte do texto chega antes da falha"
    assert all(event == "message" for event, _, _ in chunks)
    assert last[:2] == ("error", {"ticket_id": "TK-00042", "message": "A geração foi interrompida"})
    assert GOLDEN.startswith(stream.text) and len(stream.text) < len(GOLDEN)
    assert stream.total < 15


def test_primario_travado_segue_pelo_fallback_sem_504():
    fail("anthropic", "timeout")
    stream = stream_suggestion()
    assert stream.status == 200
    assert stream.events[-1][:2] == ("end", {"ticket_id": "TK-00042"})
    assert stream.text == GOLDEN  # os dois large são equivalentes
    assert stream.chunks[0][1] <= 6  # stream_timeout de 4 s no primário, depois o fallback técnico
    assert [(c["model"], c["status"]) for c in calls()] == [("claude-fake-large", 504), ("gpt-fake-large", 200)]


def test_falha_antes_do_primeiro_trecho_e_erro_explicito():
    fail("openai", "error_500")
    fail("anthropic", "error_500")
    stream = stream_suggestion(TICKET)
    assert stream.status == 503
    assert stream.headers["content-type"] == "application/json"
    assert stream.body == {"detail": "Capacidade de IA indisponível (reply-suggestion: gateway respondeu 500)"}
    assert stream.total <= 15
