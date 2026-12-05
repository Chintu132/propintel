"""Question flow for POST /api/ask: live-mode checks, session limit, history, agent run, storage."""
import asyncio
import json
import os
import re
import time
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from app import ops, proposals as queue
from app.agent import Agent, Usage, build_system_prompt
from app.analytics import BY_ID, AnalyticsError, Unavailable
from app.budget import AIConfig, Budget, BudgetUnavailable
from app.model_client import ModelFailure, open_model

DETAIL_KEYS = ("findings", "contributors", "summary", "portfolio", "trend", "unit_mix", "expirations",
               "make_ready_queue", "property", "total_groups", "note")
EMPTY_USAGE = {"model_calls": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def env_model_configured():
    return (os.getenv("PROPINTEL_ENABLE_LIVE_MODEL") == "1" and bool(os.getenv("PROPINTEL_OPENAI_API_KEY", "").strip())
            and bool(os.getenv("PROPINTEL_OPENAI_MODEL", "").strip()))


def public_evidence(result):
    """What the browser gets for one tool result: rows, metric definitions and a few extra parts."""
    out = {"evidence_id": result["evidence_id"], "function": result["function"], "args": result.get("args"),
           "rows": result.get("rows", []), "definitions": result.get("metric_definitions", [])}
    details = {k: result[k] for k in DETAIL_KEYS if k in result}
    if details:
        out["details"] = details
    return out


def _jsonb(value):
    return Jsonb(value, dumps=lambda o: json.dumps(o, default=str))


class AskService:
    def __init__(self, settings, analytics, config=None, model_factory=open_model, model_configured=env_model_configured,
                 clock=None):
        self.settings = settings
        self.analytics = analytics
        self.config = AIConfig.from_env() if config is None else config
        self.model_factory = model_factory
        self.model_configured = model_configured
        kwargs = {} if clock is None else {"clock": clock}
        self.budget = Budget(settings.writer_dsn, self.config, **kwargs)
        self._prompt = None
        self._catalog = None

    # ------------------------------------------------------------------ status
    def live_enabled(self):
        return bool(self.settings.writer_dsn and self.settings.reader_dsn and self.config.ready and self.model_configured())

    def status(self):
        if not self.live_enabled():
            return {"live": False, "budget": "off", "reason": "not_configured"}
        try:
            band = self.budget.band()
        except BudgetUnavailable:
            return {"live": False, "budget": "off", "reason": "unavailable"}
        return {"live": True, "budget": band, "reason": None}

    # ------------------------------------------------------------------ helpers
    def _connect(self):
        if not self.settings.writer_dsn:
            raise BudgetUnavailable("Database is not configured")
        return psycopg.connect(self.settings.writer_dsn, connect_timeout=3, options="-c statement_timeout=3000")

    def _history(self, session_id):
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT question, answer_markdown, steps FROM app.ai_turns WHERE session_id = %s "
                    "AND status = 'answered' ORDER BY created_at DESC LIMIT 3", (session_id,)).fetchall()
        except (psycopg.Error, BudgetUnavailable):
            return []
        history = []
        for question, answer, steps in reversed(rows):
            tools = [{"fn": s["tool"], "args": s.get("args"), "evidence_id": s.get("evidence_id")}
                     for s in steps if isinstance(s, dict) and s.get("status") == "ok"]
            history.append({"question": question, "answer": answer, "tools": tools})
        return history

    def _store(self, trace_id, session_id, question, result, evidence, chart, follow_ups):
        """Save the turn, then its proposals. Returns the saved proposals (with ids); empty if they couldn't be saved."""
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO app.ai_turns (trace_id, session_id, question, status, answer_markdown, evidence, "
                    "chart, follow_ups, steps, usage) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (trace_id, session_id, question, "answered" if result.status == "answered" else "tables_only",
                     result.answer_markdown, _jsonb(evidence), _jsonb(chart), _jsonb(follow_ups),
                     _jsonb(result.steps), _jsonb(result.usage.as_dict())))
                if not result.proposals:
                    return []
                try:
                    # A savepoint, so a problem with the queue never loses the answered turn.
                    with conn.transaction():
                        return queue.insert(conn, trace_id, session_id, result.proposals)
                except psycopg.Error:
                    return []
        except (psycopg.Error, BudgetUnavailable):
            return None

    def _record(self, started, status, usage, steps=(), trace_id=None, error=None, proposals=0):
        tools = [s["tool"] for s in steps if isinstance(s, dict) and s.get("tool")]
        latency = (time.monotonic() - started) * 1000
        return ops.record_run(self.settings.writer_dsn, status, latency, usage, tools, trace_id, error, proposals)

    async def _system_prompt(self):
        if self._prompt is None:
            self._prompt = build_system_prompt(await self._load_catalog())
        return self._prompt

    async def _load_catalog(self):
        if self._catalog is None:
            self._catalog = await asyncio.to_thread(self.analytics.catalog)
        return self._catalog

    def _suggestions(self, question):
        """Deterministic analyses that match the question, as links to the API."""
        text = question.lower()
        catalog = self._catalog
        if catalog is None:
            try:
                catalog = self._catalog = self.analytics.catalog()
            except (Unavailable, AnalyticsError):
                catalog = None
        latest = catalog["latest_month"] if catalog else None
        out = []
        if catalog:
            for p in catalog["rows"]:
                if p["name"].lower() in text:
                    out.append({"label": f"Open the {p['name']} profile", "path": f"/api/property/{p['id']}"})
                    if re.search(r"why|drop|chang|fell|rise|driv|gain|declin", text):
                        out.append({"label": f"What changed at {p['name']} (last 3 months)", "path": (
                            f"/api/what-changed?from_month={_months_back(latest, 3)}&to_month={latest}"
                            f"&level=property&ids={p['id']}")})
                    break
        if re.search(r"attention|watch|flag|risk|problem", text) or not out:
            out.append({"label": "Communities needing attention this month", "path": "/api/watchlist"})
        if re.search(r"rank|worst|best|highest|lowest|top|bottom", text) or len(out) < 2:
            metric = ("delinquency_pct" if "delinq" in text else "avg_turn_days" if "turn" in text
                      else "renewal_conversion_3m_pct" if "renew" in text else "occupancy_pct")
            label = BY_ID[metric].label.lower()
            out.append({"label": f"Rank communities by {label}, weakest first",
                        "path": f"/api/rank?metric_id={metric}&order=worst&limit=5"})
        return out[:4]

    def _unavailable(self, mode, message, question, evidence=None):
        return {"mode": mode, "status": None, "answer_markdown": message, "message": message, "evidence": evidence or [],
                "chart": None, "follow_ups": [], "usage": dict(EMPTY_USAGE), "trace_id": None, "proposals": [],
                "suggestions": self._suggestions(question)}

    # ------------------------------------------------------------------ the question
    async def ask(self, session_id: UUID, question: str):
        if not self.live_enabled():
            return self._unavailable(
                "unavailable", "The live AI analyst is switched off for this deployment. The ranking, trend, "
                "what-changed and watchlist analyses below use the same data and need no AI.", question)
        try:
            if await asyncio.to_thread(self.budget.band) == "used up":
                return self._unavailable(
                    "budget_exhausted", "The AI analyst has used its budget for now and resets on a UTC day and "
                    "month boundary. The deterministic analyses below still work.", question)
            if not await asyncio.to_thread(self.budget.take_question, session_id):
                return self._unavailable(
                    "session_limit", f"You have used today's {self.config.session_questions} AI questions for this "
                    "session. The deterministic analyses below still work.", question)
        except BudgetUnavailable:
            return self._unavailable("unavailable", "The AI analyst is temporarily unavailable. The deterministic "
                                     "analyses below still work.", question)
        started = time.monotonic()
        try:
            history = await asyncio.to_thread(self._history, session_id)
            prompt = await self._system_prompt()
            async with self.model_factory() as model:
                catalog = await self._load_catalog()
                result = await Agent(self.analytics, model, self.budget, prompt, catalog).ask(question, history)
        except (ModelFailure, Unavailable, AnalyticsError, BudgetUnavailable) as error:
            await asyncio.to_thread(self._record, started, "failed", Usage(), error=type(error).__name__)
            await self._give_back(session_id)
            return self._unavailable("unavailable", "The AI analyst could not be reached just now. The deterministic "
                                     "analyses below still work.", question)
        evidence = [public_evidence(r) for r in result.evidence]
        usage = result.usage.as_dict()
        if result.status in ("answered", "tables_only"):
            trace_id = uuid4()
            saved = await asyncio.to_thread(self._store, trace_id, session_id, question, result, evidence,
                                            result.chart, result.follow_ups)
            await asyncio.to_thread(self._record, started, result.status, result.usage, result.steps,
                                    trace_id if saved is not None else None,
                                    proposals=len(saved or []))
            answer_text = result.answer_markdown
            if result.proposals and not saved:
                answer_text += ("\n\n_Note: the proposed follow-ups could not be queued, so nothing is waiting "
                                "for approval._")
            # "answered" means every number in the text passed the grounding check; "tables_only" means
            # the text was dropped and only the exact tool results are shown.
            return {"mode": "live", "status": result.status, "answer_markdown": answer_text, "message": None,
                    "evidence": evidence, "chart": result.chart, "follow_ups": result.follow_ups, "usage": usage,
                    "trace_id": str(trace_id) if saved is not None else None, "proposals": saved or [],
                    "suggestions": []}
        await asyncio.to_thread(self._record, started, result.status, result.usage, result.steps,
                                error=result.message)
        await self._give_back(session_id)
        if result.status == "budget_exhausted":
            payload = self._unavailable("budget_exhausted", "The AI analyst has used its budget for now. Here is the "
                                        "data it gathered; the deterministic analyses below still work.",
                                        question, evidence)
        else:
            payload = self._unavailable("unavailable", "The AI analyst could not finish this question. The "
                                        "deterministic analyses below still work.", question, evidence)
        payload["usage"] = usage
        return payload

    async def _give_back(self, session_id):
        try:
            await asyncio.to_thread(self.budget.give_back_question, session_id)
        except BudgetUnavailable:
            pass


def _months_back(month, count):
    year, mon = (int(x) for x in month.split("-"))
    index = year * 12 + (mon - 1) - count
    return f"{index // 12:04d}-{index % 12 + 1:02d}"
