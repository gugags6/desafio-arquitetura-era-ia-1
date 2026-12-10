from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import classification, config, extraction, llm, report, suggestion
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)

app = FastAPI(title="Helpdesk")

# Ponto de composição: o único lugar que conhece o adaptador concreto do gateway.
gateway = llm.GatewayLLM(
    base_url=config.GATEWAY_URL,
    api_key=config.GATEWAY_API_KEY,
    timeout=config.GATEWAY_TIMEOUT_SECONDS,
    max_tokens=config.MAX_OUTPUT_TOKENS,
)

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


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, gateway)


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput) -> ReplySuggestion:
    return suggestion.suggest(ticket, gateway)


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, gateway)


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period, gateway)
