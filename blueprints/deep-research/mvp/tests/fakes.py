"""Test doubles: scripted Claude responses, so tests run offline with no API key."""

from __future__ import annotations

import copy
import json
import threading
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

RETRIEVED_AT = "2026-11-18T10:00:00Z"


# ---------- content blocks ----------

def text(value: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "text", "text": value}
    if citations is not None:
        block["citations"] = citations
    return block


def thinking(signature: str = "sig-abc") -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": signature}


def tool_use(tool_id: str, name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def search(tool_id: str, query: str) -> dict[str, Any]:
    return {"type": "server_tool_use", "id": tool_id, "name": "web_search", "input": {"query": query}}


def search_results(tool_id: str, results: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "type": "web_search_tool_result",
        "tool_use_id": tool_id,
        "content": [
            {"type": "web_search_result", "url": url, "title": title, "encrypted_content": f"enc-{i}",
             "page_age": "2 months ago"}
            for i, (url, title) in enumerate(results)
        ],
    }


def search_error(tool_id: str, code: str = "max_uses_exceeded") -> dict[str, Any]:
    return {"type": "web_search_tool_result", "tool_use_id": tool_id,
            "content": {"type": "web_search_tool_result_error", "error_code": code}}


def fetch(tool_id: str, url: str) -> dict[str, Any]:
    return {"type": "server_tool_use", "id": tool_id, "name": "web_fetch", "input": {"url": url}}


def fetch_result(tool_id: str, url: str, page_text: str, title: str = "A page") -> dict[str, Any]:
    return {
        "type": "web_fetch_tool_result",
        "tool_use_id": tool_id,
        "content": {
            "type": "web_fetch_result",
            "url": url,
            "retrieved_at": RETRIEVED_AT,
            "content": {
                "type": "document",
                "source": {"type": "text", "media_type": "text/plain", "data": page_text},
                "title": title,
            },
        },
    }


def fetch_pdf(tool_id: str, url: str, title: str = "A report") -> dict[str, Any]:
    return {
        "type": "web_fetch_tool_result",
        "tool_use_id": tool_id,
        "content": {
            "type": "web_fetch_result",
            "url": url,
            "retrieved_at": RETRIEVED_AT,
            "content": {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0xLjQK"},
                "title": title,
            },
        },
    }


def fetch_error(tool_id: str, code: str = "url_not_accessible") -> dict[str, Any]:
    return {"type": "web_fetch_tool_result", "tool_use_id": tool_id,
            "content": {"type": "web_fetch_tool_result_error", "error_code": code}}


def finding(claim: str, url: str, quote: str) -> dict[str, Any]:
    return {"claim": claim, "url": url, "quote": quote}


def submit(tool_id: str, findings: list[dict[str, Any]], summary: str = "A short summary.",
           gaps: str = "") -> dict[str, Any]:
    return tool_use(tool_id, "submit_findings", {"findings": findings, "summary": summary, "gaps": gaps})


def cite(source: str, cited_text: str, index: int = 0, title: str = "A page", start: int = 0) -> dict[str, Any]:
    return {
        "type": "search_result_location",
        "source": source,
        "title": title,
        "cited_text": cited_text,
        "search_result_index": index,
        "start_block_index": start,
        "end_block_index": start + 1,
    }


# ---------- messages ----------

def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    *,
    input_tokens: int = 1000,
    output_tokens: int = 100,
    searches: int = 0,
    fetches: int = 0,
    model: str = "claude-opus-5-5",
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return it."""
    usage: dict[str, Any] = {"input_tokens": input_tokens, "output_tokens": output_tokens}
    if searches or fetches:
        usage["server_tool_use"] = {"web_search_requests": searches, "web_fetch_requests": fetches}
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage,
        }
    )


def plan_message(sub_questions: list[str], title: str = "Report title", assumptions: str = "") -> BetaMessage:
    body = {
        "title": title,
        "assumptions": assumptions,
        "sub_questions": [{"question": q, "why": f"Covers {q.lower()}"} for q in sub_questions],
    }
    return message([thinking(), text(json.dumps(body))])


PAGE_URL = "https://example.org/report"
PAGE_TEXT = (
    "Solar Report 2026\n\nRooftop solar installations grew by 40 percent in 2025, "
    "according to the national energy agency. Costs fell for the third year in a row."
)
QUOTE = "Rooftop solar installations grew by 40 percent in 2025"


def worker_turn(
    url: str = PAGE_URL, page_text: str = PAGE_TEXT, quote: str = QUOTE, prefix: str = "a"
) -> BetaMessage:
    """One complete worker response: search, fetch one page, submit one finding from it."""
    return message(
        [
            thinking(f"sig-{prefix}"),
            search(f"srvtoolu_{prefix}1", "rooftop solar growth 2025"),
            search_results(f"srvtoolu_{prefix}1", [(url, "Solar Report 2026")]),
            fetch(f"srvtoolu_{prefix}2", url),
            fetch_result(f"srvtoolu_{prefix}2", url, page_text, title="Solar Report 2026"),
            submit(f"toolu_{prefix}3", [finding("Rooftop solar grew 40% in 2025.", url, quote)],
                   summary="Rooftop solar grew fast.", gaps="No data for 2026 yet."),
        ],
        "tool_use",
        input_tokens=20000,
        output_tokens=800,
        searches=1,
        fetches=1,
    )


def report_message(url: str = PAGE_URL, quote: str = QUOTE, stop_reason: str = "end_turn") -> BetaMessage:
    return message(
        [
            thinking("sig-writer"),
            text("# Solar in 2025\n\n## Key findings\n\n- "),
            text("Rooftop solar installations grew by 40 percent in 2025.", [cite(url, quote)]),
            text("\n\n## Limitations\n\nThere is no data for 2026 yet in these sources."),
        ],
        stop_reason,
        input_tokens=5000,
        output_tokens=1500,
    )


# ---------- client ----------

class _FakeStream:
    def __init__(self, response: Any):
        self.response = response

    def __enter__(self) -> _FakeStream:
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.response


class FakeClient:
    """Stands in for `anthropic.Anthropic()`.

    `beta.messages.create` (planner, workers) and `beta.messages.stream` (writer)
    return the scripted responses in order; an Exception in the list is raised
    instead. With `workers={sub_question: [responses]}`, worker requests are
    answered by sub-question instead, so parallel workers get the right script
    in any order. Every request is recorded as a deep copy.
    """

    def __init__(self, responses: list[Any] | None = None, *, workers: dict[str, list[Any]] | None = None):
        self.responses = list(responses or [])
        self.workers = {k: list(v) for k, v in (workers or {}).items()}
        self.requests: list[dict[str, Any]] = []
        self.streamed: list[bool] = []
        self._lock = threading.Lock()
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create, stream=self._stream))

    def _next(self, kwargs: dict[str, Any], streamed: bool) -> Any:
        with self._lock:
            self.requests.append(copy.deepcopy(kwargs))
            self.streamed.append(streamed)
            queue = self.responses
            if self.workers and kwargs.get("tools"):
                first = kwargs["messages"][0]["content"][0]["text"]
                matches = [k for k in self.workers if f"Your sub-question: {k}\n" in first]
                if not matches:
                    raise AssertionError(f"No worker script for this request: {first[:200]}")
                queue = self.workers[matches[0]]
            if not queue:
                raise AssertionError("The code made more API calls than the test scripted")
            return queue.pop(0)

    def _create(self, **kwargs: Any) -> Any:
        response = self._next(kwargs, streamed=False)
        if isinstance(response, Exception):
            raise response
        return response

    def _stream(self, **kwargs: Any) -> _FakeStream:
        return _FakeStream(self._next(kwargs, streamed=True))
