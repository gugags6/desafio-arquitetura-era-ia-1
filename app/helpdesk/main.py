import json
from collections.abc import Iterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse

from . import classification, config, extraction, llm, report, suggestion
from .ports import GatewayError
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport

app = FastAPI(title="Helpdesk")


# Ponto de composição: o único lugar que conhece o adaptador concreto do gateway.
# Um adaptador por modo de execução, cada um com o timeout que o modo exige (config.py).
def gateway(timeout: float) -> llm.GatewayLLM:
    return llm.GatewayLLM(base_url=config.GATEWAY_URL, api_key=config.GATEWAY_API_KEY,
                          timeout=timeout, max_tokens=config.MAX_OUTPUT_TOKENS)


sync_gateway = gateway(config.SYNC_TIMEOUT_SECONDS)
stream_gateway = gateway(config.STREAM_TIMEOUT_SECONDS)
reports = report.ReportJobs(gateway(config.REPORT_CALL_TIMEOUT_SECONDS),
                            running_reports=config.REPORTS_RUNNING,
                            parallel_calls=config.REPORT_PARALLEL_CALLS)

# Erros de domínio -> HTTP, com os mesmos status e corpos da aplicação original.
DOMAIN_ERRORS = {
    classification.InvalidClassification: 502,
    extraction.InvalidOrderNumber: 502,
    report.InvalidPeriod: 422,
}


def domain_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=DOMAIN_ERRORS[type(exc)], content={"detail": str(exc)})


for error in DOMAIN_ERRORS:
    app.add_exception_handler(error, domain_error)


@app.exception_handler(GatewayError)
def gateway_unavailable(request: Request, exc: GatewayError) -> JSONResponse:
    # Falha explícita: o gateway esgotou a cadeia da capacidade (ou recusou o pedido).
    return JSONResponse(status_code=503, content={"detail": f"Capacidade de IA indisponível ({exc})"})


@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------- F1 e F4: síncronas


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, sync_gateway)


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, sync_gateway)


# ---------------------------------------------------------------- F2: streaming (SSE)

SSE_HEADERS = {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",  # a borda (nginx) repassa cada trecho em vez de acumular a resposta
}


def sse(data: dict, event: str | None = None) -> str:
    return (f"event: {event}\n" if event else "") + f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def suggestion_events(ticket_id: str, first: str | None, rest: Iterator[str]) -> Iterator[str]:
    try:
        if first is not None:
            yield sse({"chunk": first})
            for chunk in rest:
                yield sse({"chunk": chunk})
    except GatewayError:
        # O status 200 já foi enviado: a falha vai no próprio stream, que termina aqui.
        yield sse({"ticket_id": ticket_id, "message": "A geração foi interrompida"}, event="error")
        return
    yield sse({"ticket_id": ticket_id}, event="end")


@app.post("/tickets/reply-suggestion", response_class=StreamingResponse)
def suggest_reply(ticket: TicketInput) -> Response:
    chunks = suggestion.suggest(ticket, stream_gateway)
    # Espera o primeiro trecho antes de responder: se o gateway não conseguir começar
    # (cadeia esgotada), nada foi enviado ainda e o erro é um 503 explícito.
    first = next(chunks, None)
    return StreamingResponse(suggestion_events(ticket.ticket_id, first, chunks), headers=SSE_HEADERS)


# ---------------------------------------------------------------- F3: Asynchronous Request-Reply


def status_url(job_id: str) -> str:
    return f"/reports/topics/status/{job_id}"


def not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Relatório não encontrado"})


@app.post("/reports/topics", status_code=202)
def request_topics_report(period: PeriodInput) -> Response:
    job = reports.start(period)
    return JSONResponse(status_code=202, content={"state": job.state},
                        headers={"Location": status_url(job.id),
                                 "Retry-After": str(config.REPORT_RETRY_AFTER_SECONDS)})


@app.get("/reports/topics/status/{job_id}")
def topics_report_status(job_id: str) -> Response:
    job = reports.get(job_id)
    if job is None:
        return not_found()
    if job.state == "done":
        return RedirectResponse(f"/reports/topics/{job_id}", status_code=303)
    if job.state == "failed":
        return JSONResponse(content={"state": "failed", "reason": job.reason})
    body = {"state": job.state}
    if job.total is not None:
        body["progress"] = f"{job.processed}/{job.total}"
    return JSONResponse(content=body, headers={"Retry-After": str(config.REPORT_RETRY_AFTER_SECONDS)})


@app.get("/reports/topics/{job_id}", response_model=TopicsReport)
def topics_report_result(job_id: str) -> Response | TopicsReport:
    job = reports.get(job_id)
    if job is None:
        return not_found()
    if job.state != "done":
        return JSONResponse(status_code=409, content={"detail": "Relatório ainda não concluído",
                                                      "status": status_url(job_id)})
    return job.report
