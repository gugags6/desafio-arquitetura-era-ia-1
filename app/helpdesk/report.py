import json

from . import config, tickets
from .ports import LLMGateway
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "topics-report"


class InvalidPeriod(Exception):
    """A data inicial do período é posterior à data final."""


def topics(period: PeriodInput, gateway: LLMGateway) -> TopicsReport:
    if period.start > period.end:
        raise InvalidPeriod("A data inicial é posterior à data final")

    selected = tickets.in_period(period.start, period.end)

    # O mês inteiro não cabe numa chamada: processa em lotes, um depois do outro.
    totals: dict[str, dict] = {}
    for first in range(0, len(selected), config.TICKETS_PER_CALL):
        batch = selected[first:first + config.TICKETS_PER_CALL]
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
        answer = json.loads(gateway.complete(CAPABILITY, f"TASK: topics\n{content}"))
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)
