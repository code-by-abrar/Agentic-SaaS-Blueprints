"""Calls: start, take one caller turn at a time, end. Also the front-desk views.

One caller turn, in order:
    1. speech-to-text on this machine (skipped when the caller types)
    2. ReceptionAgent.run_turn: Claude + tools + reply checks
    3. save the history, the turn record and the cost; end the call if Claude called end_call

Turns of one call run one at a time (a per-call lock), so a double-click can't
send two turns into the same history.
"""

from __future__ import annotations

import logging
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any

from .agent import ReceptionAgent, TurnFailed, call_context, fallback, greeting
from .business import Business
from .config import AUDIO_EXTENSIONS, Settings
from .db import Database, from_iso
from .llm import AgentError, Usage, describe_api_error
from .rules import local_phone, reply_language
from .tools import ToolBox, TurnContext, day_label
from .transcribe import SpeechToText, TranscriptionError

logger = logging.getLogger("reception")

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CallService:
    def __init__(self, client_factory: Callable[[], Any], settings: Settings, db: Database, business: Business,
                 stt: SpeechToText, clock: Clock | None = None):
        self.client_factory = client_factory
        self.settings = settings
        self.db = db
        self.business = business
        self.stt = stt
        self.now = clock or utc_now
        self.toolbox = ToolBox(db, business, settings)
        self._agent: ReceptionAgent | None = None
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.stt_hint = f"{business.name}. " + ", ".join(s.name for s in business.services.values()) + "."

    @property
    def agent(self) -> ReceptionAgent:
        # Created on first use, so the app starts (and the front desk works) without an API key.
        if self._agent is None:
            self._agent = ReceptionAgent(self.client_factory(), self.settings, self.business, self.toolbox)
        return self._agent

    def _lock(self, call_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(call_id, threading.Lock())

    # ---- calls -----------------------------------------------------------------

    def start_call(self, language: str) -> dict[str, Any]:
        now = self.now()
        call_id = self.db.create_call(language, now)
        text = greeting(self.business, language if language in ("en", "ur") else "en")
        # The greeting is fixed text from the code: no model call, no wait, no cost, and the
        # AI disclosure is always said.
        self.db.add_turn(call_id, {"turn_no": 0, "source": "greeting", "reply_text": text,
                                   "reply_lang": reply_language(text)}, now)
        return self.detail(call_id)

    def end_call(self, call_id: str, reason: str = "caller_hung_up") -> dict[str, Any]:
        if self.db.get_call(call_id) is None:
            raise AgentError("not_found", "Unknown call", status=404)
        with self._lock(call_id):
            self.db.end_call(call_id, reason, self.now())
        return self.detail(call_id)

    def take_turn(self, call_id: str, *, text: str | None = None, audio: tuple[str, IO[bytes]] | None = None
                  ) -> dict[str, Any]:
        lock = self._lock(call_id)
        if not lock.acquire(blocking=False):
            raise AgentError("busy", "The previous turn is still being answered.", status=409)
        try:
            return self._take_turn(call_id, text=text, audio=audio)
        finally:
            lock.release()

    def _take_turn(self, call_id: str, *, text: str | None, audio: tuple[str, IO[bytes]] | None) -> dict[str, Any]:
        call = self.db.get_call(call_id)
        if call is None:
            raise AgentError("not_found", "Unknown call", status=404)
        if call["status"] != "active":
            raise AgentError("call_ended", "This call has ended. Start a new call.", status=409)
        if call["turns"] >= self.settings.max_turns:
            self.db.end_call(call_id, "turn_limit", self.now())
            raise AgentError("turn_limit", "This call reached its turn limit (RECEPTION_MAX_TURNS) and was ended.",
                             status=409)

        source, stt_ms = "text", None
        if audio is not None:
            source = "voice"
            started = time.perf_counter()
            text = self._transcribe(call, *audio)
            stt_ms = round((time.perf_counter() - started) * 1000)
        caller_text = " ".join((text or "").split())
        if not caller_text:
            raise AgentError("empty", "Say or type something first.", status=422)
        if len(caller_text) > self.settings.max_caller_chars:
            raise AgentError("too_long", f"Keep each turn under {self.settings.max_caller_chars} characters.",
                             status=422)

        now = self.now()
        turn_no = call["turns"] + 1
        ctx = TurnContext(call_id=call_id, turn_no=turn_no, now=now)
        language = call["language"]
        context = call_context(self.business, from_iso(call["started_at"]), language, self._greeting_text(call_id))
        usage = Usage.from_dict(call["usage"]) if call["usage"] else Usage()

        started = time.perf_counter()
        warning = ""
        try:
            result = self.agent.run_turn(call["history"], caller_text, context=context, ctx=ctx,
                                         language=language, pending_note=call["pending_note"])
            reply, history, turn_usage = result.reply, result.history, result.usage
            tools, flags, note, ends = result.tools, result.flags, result.note_for_next_turn, result.ends_call
        except TurnFailed as failed:
            # Keep what the turn already did (a hold, a booking) in the history, and tell
            # the model next turn that the caller heard an apology instead of a reply.
            described = describe_api_error(failed.cause)
            if described is None:
                logger.error("Unexpected error in a turn", exc_info=failed.cause)
            warning = described[1] if described else "Something went wrong. Details are in the server log."
            reply = fallback("trouble", language)
            history, turn_usage, tools = failed.messages, failed.usage, failed.tools
            flags = [*failed.flags, "api_error"]
            note = f"The caller did not hear a reply to their last turn because of a technical problem. They heard: \"{reply}\""
            ends = False
        llm_ms = round((time.perf_counter() - started) * 1000)

        usage.merge(turn_usage)
        self.db.save_call_state(call_id, turns=turn_no, history=history, usage=usage.to_dict(), pending_note=note)
        self.db.add_turn(call_id, {
            "turn_no": turn_no, "caller_text": caller_text, "source": source, "reply_text": reply,
            "reply_lang": reply_language(reply), "stt_ms": stt_ms, "llm_ms": llm_ms, "tools": tools,
            "flags": flags, "usage": turn_usage.to_dict(),
        }, self.now())
        if ends:
            self.db.end_call(call_id, "assistant_ended", self.now())

        detail = self.detail(call_id)
        detail["last_turn"] = detail["turns"][-1]
        detail["warning"] = warning
        return detail

    def _greeting_text(self, call_id: str) -> str:
        turns = self.db.list_turns(call_id)
        return turns[0]["reply_text"] if turns else ""

    def _transcribe(self, call: dict[str, Any], filename: str, source: IO[bytes]) -> str:
        suffix = Path(filename or "clip.webm").suffix.lower() or ".webm"
        if suffix not in AUDIO_EXTENSIONS:
            raise AgentError("bad_audio", f"Unsupported audio type {suffix}.", status=415)
        self.settings.upload_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.settings.upload_dir, suffix=suffix, delete=False) as out:
            path = Path(out.name)
            size = 0
            while chunk := source.read(64 * 1024):
                size += len(chunk)
                if size > self.settings.max_upload_bytes:
                    break
                out.write(chunk)
        try:
            if size > self.settings.max_upload_bytes:
                raise AgentError("too_large", "That recording is too large.", status=413)
            language = call["language"] if call["language"] in ("en", "ur") else None
            heard = self.stt.transcribe(path, language=language, max_seconds=self.settings.max_audio_seconds,
                                        hint=self.stt_hint)
            return heard.text
        except TranscriptionError as exc:
            raise AgentError("stt_failed", str(exc), status=422) from exc
        finally:
            # Privacy: the clip is deleted as soon as it is transcribed, unless RECEPTION_KEEP_AUDIO is on.
            if not self.settings.keep_audio:
                path.unlink(missing_ok=True)

    # ---- views -----------------------------------------------------------------

    def present_booking(self, row: dict[str, Any]) -> dict[str, Any]:
        service = self.business.services.get(row["service_id"])
        start = self.business.local(from_iso(row["start_at"]))
        end = self.business.local(from_iso(row["end_at"]))
        data = {
            "service": service.name if service else row["service_id"],
            "service_id": row["service_id"],
            "date": start.date().isoformat(),
            "day": day_label(start.date()),
            "start": f"{start:%H:%M}",
            "end": f"{end:%H:%M}",
            "customer_name": row["customer_name"],
            "phone": local_phone(row["phone"]),
            "car": row["car"],
        }
        for key in ("code", "status", "price", "call_id", "id", "expires_at"):
            if key in row:
                data[key] = row[key]
        return data

    def detail(self, call_id: str) -> dict[str, Any]:
        call = self.db.get_call(call_id)
        if call is None:
            raise AgentError("not_found", "Unknown call", status=404)
        hold = self.db.current_hold(call_id, self.now()) if call["status"] == "active" else None
        return {
            "id": call["id"],
            "status": call["status"],
            "end_reason": call["end_reason"],
            "language": call["language"],
            "started_at": call["started_at"],
            "ended_at": call["ended_at"],
            "usage": call["usage"],
            "turns": self.db.list_turns(call_id),
            "hold": self.present_booking(hold) if hold else None,
            "bookings": [self.present_booking(b) for b in self.db.call_bookings(call_id)],
            "callbacks": [self._present_callback(c) for c in self.db.call_callbacks(call_id)],
        }

    def _present_callback(self, row: dict[str, Any]) -> dict[str, Any]:
        data = dict(row)
        data["phone"] = local_phone(row["phone"]) if row["phone"] else ""
        return data

    def day_sheet(self, day: date) -> dict[str, Any]:
        start = self.business.at(day, datetime.min.time())
        rows = self.db.bookings_between(start, start + timedelta(days=1))
        return {
            "date": day.isoformat(),
            "day": day_label(day),
            "bays": self.business.bays,
            "open": [f"{a:%H:%M}-{b:%H:%M}" for a, b in self.business.open_intervals(day)],
            "bookings": [self.present_booking(r) for r in rows],
        }

    def callbacks(self, status: str | None) -> list[dict[str, Any]]:
        return [self._present_callback(c) for c in self.db.list_callbacks(status)]

    def today(self) -> date:
        return self.business.local(self.now()).date()
