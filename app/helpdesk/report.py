import json
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from . import config, tickets
from .ports import LLMGateway
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "topics-report"


class InvalidPeriod(Exception):
    """A data inicial do período é posterior à data final."""


def validate(period: PeriodInput) -> None:
    if period.start > period.end:
        raise InvalidPeriod("A data inicial é posterior à data final")


def topics(period: PeriodInput, gateway: LLMGateway, parallel_calls: int = 1,
           on_progress: Callable[[int, int], None] = lambda processed, total: None) -> TopicsReport:
    """Relatório de tópicos do período, em lotes de TICKETS_PER_CALL (o mês não cabe numa chamada).

    Até `parallel_calls` lotes ficam em andamento ao mesmo tempo. A agregação segue a ordem
    dos lotes, então o resultado não depende da ordem em que eles terminam. O primeiro lote
    que falha encerra o relatório: os lotes ainda não iniciados são descartados.
    """
    validate(period)
    selected = tickets.in_period(period.start, period.end)
    batches = [selected[first:first + config.TICKETS_PER_CALL]
               for first in range(0, len(selected), config.TICKETS_PER_CALL)]
    on_progress(0, len(selected))

    answers: list[dict | None] = [None] * len(batches)
    processed = 0
    pool = ThreadPoolExecutor(max_workers=parallel_calls, thread_name_prefix="topics-batch")
    try:
        futures = {pool.submit(_topics_of, batch, gateway): index for index, batch in enumerate(batches)}
        for future in as_completed(futures):
            index = futures[future]
            answers[index] = future.result()
            processed += len(batches[index])
            on_progress(processed, len(selected))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    totals: dict[str, dict] = {}
    for answer in answers:
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)


def _topics_of(batch: list[dict], gateway: LLMGateway) -> dict:
    content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
    return json.loads(gateway.complete(CAPABILITY, f"TASK: topics\n{content}"))


# ---------------------------------------------------------------- execução assíncrona


@dataclass
class ReportJob:
    """Estado de um pedido de relatório: pending -> running -> done | failed."""

    id: str
    period: PeriodInput
    state: str = "pending"
    processed: int = 0
    total: int | None = None  # conhecido depois de ler os tickets do período
    reason: str | None = None
    report: TopicsReport | None = None


class ReportJobs:
    """Relatórios gerados em segundo plano (Asynchronous Request-Reply), com estado em memória.

    Cada chamada ao gateway tem timeout e o primeiro erro encerra o relatório, então todo
    pedido termina em `done` ou `failed`; nenhum fica preso em `running`.
    """

    def __init__(self, gateway: LLMGateway, running_reports: int, parallel_calls: int):
        self._gateway = gateway
        self._parallel_calls = parallel_calls
        self._executor = ThreadPoolExecutor(max_workers=running_reports, thread_name_prefix="report")
        self._jobs: dict[str, ReportJob] = {}
        self._lock = threading.Lock()

    def start(self, period: PeriodInput) -> ReportJob:
        validate(period)  # período inválido é recusado já no pedido, sem criar tarefa
        job = ReportJob(id=uuid.uuid4().hex, period=period)
        with self._lock:
            self._jobs[job.id] = job
        self._executor.submit(self._run, job)
        return job

    def get(self, job_id: str) -> ReportJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _run(self, job: ReportJob) -> None:
        job.state = "running"

        def progress(processed: int, total: int) -> None:
            job.processed, job.total = processed, total

        try:
            job.report = topics(job.period, self._gateway, self._parallel_calls, progress)
            job.state = "done"
        except Exception as exc:  # qualquer falha vira estado visível ao cliente, com o motivo
            job.reason = str(exc) or type(exc).__name__
            job.state = "failed"
