"""F3 (relatório de tópicos): Asynchronous Request-Reply pela borda.

- POST responde 202 em até 1 s, com Location e Retry-After;
- a URL de status responde 200 com pending/running (com progresso) ou failed (com motivo);
- em done, 303 See Other para a URL do resultado;
- o relatório do mês cobre os 5.000 tickets, produzido por chamadas `topics` em /admin/calls;
- uma tarefa que não consegue terminar chega a failed em até 60 s.
"""

import re

from flows_helpers import DAY, MONTH, calls, fail, follow_report, get, submit_report, wait_provider_quiet

STATUS_URL = re.compile(r"^/reports/topics/status/([0-9a-f]{32})$")


def test_relatorio_do_mes_inteiro():
    report = follow_report(MONTH)

    # pedido aceito em até 1 s, com os headers do padrão
    assert report.accepted.status_code == 202
    assert report.accepted_in <= 1
    job_id = STATUS_URL.match(report.accepted.headers["location"]).group(1)
    assert int(report.accepted.headers["retry-after"]) > 0

    # enquanto não termina: pending ou running, com progresso sobre os 5.000 tickets
    assert report.states and all(s["state"] in ("pending", "running") for s in report.states)
    progress = [s["progress"] for s in report.states if "progress" in s]
    assert progress and all(re.fullmatch(r"\d+/5000", p) for p in progress)

    # done: 303 para o resultado
    assert report.final_status.status_code == 303
    assert report.final_status.headers["location"] == f"/reports/topics/{job_id}"
    result = get(report.final_status.headers["location"])
    assert result.status_code == 200
    body = result.json()
    assert (body["start"], body["end"], body["total_tickets"]) == ("2026-08-01", "2026-08-31", 5000)
    assert sum(t["count"] for t in body["topics"]) == 5000

    # 34 lotes de até 150 tickets, cada um uma chamada `topics` bem-sucedida
    topics_calls = [c for c in calls() if c["task"] == "topics"]
    assert len(topics_calls) == 34
    assert all(c["status"] == 200 for c in topics_calls)


def test_dois_providers_fora_failed_com_motivo_em_ate_60s():
    fail("openai", "error_500")
    fail("anthropic", "error_500")
    report = follow_report(MONTH, wait_seconds=60)
    assert report.accepted_in <= 1
    assert report.final_status.status_code == 200
    assert report.final_status.json() == {"state": "failed", "reason": "topics-report: gateway respondeu 500"}
    assert report.final_in <= 60
    # o resultado de uma tarefa que falhou não existe
    job_url = report.accepted.headers["location"].replace("/status", "")
    assert get(job_url).status_code == 409
    wait_provider_quiet()  # lotes já em andamento terminam antes do próximo teste


def test_dois_providers_travados_failed_em_ate_60s():
    fail("openai", "timeout")
    fail("anthropic", "timeout")
    report = follow_report(DAY, wait_seconds=60)
    assert report.final_status.status_code == 200
    assert report.final_status.json()["state"] == "failed"
    assert report.final_status.json()["reason"].startswith("topics-report:")
    assert report.final_in <= 60


def test_resultado_antes_de_concluir_responde_409_e_status_desconhecido_404():
    accepted, _ = submit_report(DAY)
    job_url = accepted.headers["location"].replace("/status", "")
    early = get(job_url)
    assert early.status_code == 409
    assert early.json() == {"detail": "Relatório ainda não concluído", "status": accepted.headers["location"]}
    assert get("/reports/topics/status/desconhecido").status_code == 404
    assert get("/reports/topics/desconhecido").status_code == 404
    wait_provider_quiet()


def test_periodo_invalido_recusado_no_pedido_sem_criar_tarefa():
    response, elapsed = submit_report({"start": "2026-08-31", "end": "2026-08-01"})
    assert response.status_code == 422
    assert response.json() == {"detail": "A data inicial é posterior à data final"}
    assert "location" not in response.headers
    assert calls() == []
