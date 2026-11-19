import anthropic
import httpx
import pytest

from app.agent import HANDOFF_TEXT, REFUSAL_TEXT
from tests.fakes import citation, message, text, thinking, tool_use


def _tool_results(request: dict) -> list[dict]:
    last = request["messages"][-1]
    assert last["role"] == "user"
    return last["content"]


def test_answers_from_knowledge_base_with_citations(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([tool_use("toolu_1", "search_knowledge_base", {"query": "return window"})], "tool_use"),
            message(
                [
                    text("You can return most items within 30 days of delivery.", [
                        citation(
                            "kb://returns-and-refunds#return-window",
                            "Returns and Refunds > Return window",
                            "You can return most items within 30 days of delivery.",
                        )
                    ])
                ]
            ),
        ]
    )
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "What is your return policy?")

    assert reply.text == "You can return most items within 30 days of delivery."
    assert [c.source for c in reply.citations] == ["kb://returns-and-refunds#return-window"]
    assert reply.ticket_ids == [] and not reply.escalated
    assert reply.usage["input_tokens"] == 200

    # The second request carries the search results as citable blocks inside ONE tool_result.
    results = _tool_results(client.requests[1])
    assert len(results) == 1
    assert results[0]["tool_use_id"] == "toolu_1"
    assert results[0]["content"][0]["type"] == "search_result"


def test_request_settings(make_agent, db) -> None:
    agent, client = make_agent([message([text("Hi!")])])
    agent.reply(db.create_conversation(), "hello")
    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert "Acme Store" in request["system"]
    assert "temperature" not in request  # removed from the API


def test_models_without_fallback_support_do_not_send_it(make_agent, db) -> None:
    agent, client = make_agent([message([text("Hi!")])], model="claude-haiku-5-5")
    agent.reply(db.create_conversation(), "hello")
    assert "fallbacks" not in client.requests[0]
    assert "betas" not in client.requests[0]


def test_all_parallel_tool_results_go_in_one_message(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message(
                [
                    tool_use("toolu_a", "search_knowledge_base", {"query": "express shipping"}),
                    tool_use("toolu_b", "get_order_status", {"order_id": "ACM-10002", "email": "sara@example.com"}),
                ],
                "tool_use",
            ),
            message([text("Your order has shipped.")]),
        ]
    )
    agent.reply(db.create_conversation(), "Where is ACM-10002? sara@example.com. And how fast is express?")
    results = _tool_results(client.requests[1])
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]


def test_tool_errors_are_sent_back_to_the_model(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([tool_use("toolu_1", "get_order_status", {"order_id": "1234", "email": "a@b.co"})], "tool_use"),
            message([text("Could you check the order ID? It looks like ACM-10234.")]),
        ]
    )
    agent.reply(db.create_conversation(), "Order 1234")
    result = _tool_results(client.requests[1])[0]
    assert result["is_error"] is True


def test_large_refund_escalates_to_a_human(make_agent, db) -> None:
    agent, _ = make_agent(
        [
            message(
                [tool_use("toolu_1", "request_refund", {"order_id": "ACM-10004", "email": "omar@example.com", "reason": "Faulty"})],
                "tool_use",
            ),
            message([text("I've sent your refund to our team for review.")]),
        ]
    )
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "Refund ACM-10004 please, omar@example.com, it's faulty")
    assert reply.escalated
    assert db.list_tickets()[0]["category"] == "refund"


def test_refusal_hands_off_and_keeps_history_valid(make_agent, db) -> None:
    agent, _ = make_agent([message([], "refusal")])
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "something the model declines")
    assert reply.text == REFUSAL_TEXT
    assert reply.stop_reason == "refusal"
    assert len(reply.ticket_ids) == 1
    stored = db.load_messages(conversation_id)
    assert stored[-1]["role"] == "assistant" and stored[-1]["content"]


def test_max_turns_hands_off(make_agent, db) -> None:
    loop = message([tool_use("toolu_x", "search_knowledge_base", {"query": "refund"})], "tool_use")
    agent, client = make_agent([loop, loop], max_turns=2)
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "help")
    assert reply.text == HANDOFF_TEXT
    assert reply.stop_reason == "max_turns"
    assert len(client.requests) == 2
    stored = db.load_messages(conversation_id)
    roles = [m["role"] for m in stored]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]


def test_history_is_append_only_and_thinking_blocks_survive(make_agent, db) -> None:
    first_turn = message([thinking("sig-123"), text("Hello! How can I help?")])
    agent, client = make_agent([first_turn, message([text("Sure.")])])
    conversation_id = db.create_conversation()
    agent.reply(conversation_id, "hi")
    agent.reply(conversation_id, "I have a question")

    second_request = client.requests[1]["messages"]
    assert second_request[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-123"}
    assert [m["role"] for m in second_request] == ["user", "assistant", "user"]
    # What was sent first is still byte-for-byte the start of what is sent next.
    assert second_request[:2] == db.load_messages(conversation_id)[:2]


def test_api_failure_stores_nothing(make_agent, db) -> None:
    error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    agent, _ = make_agent([error])
    conversation_id = db.create_conversation()
    with pytest.raises(anthropic.APIConnectionError):
        agent.reply(conversation_id, "hello")
    assert db.load_messages(conversation_id) == []
