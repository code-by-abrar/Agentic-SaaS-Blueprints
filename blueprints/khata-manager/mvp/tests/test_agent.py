"""The agent loop with scripted Claude responses (no network, no API key)."""

import anthropic
import httpx2
import pytest

from app.agent import GAVE_UP_TEXT, REFUSAL_TEXT
from tests.fakes import message, text, thinking, tool_use


def _tool_results(request: dict) -> list[dict]:
    last = request["messages"][-1]
    assert last["role"] == "user"
    return last["content"]


def test_roman_urdu_message_becomes_a_ledger_entry(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([thinking(), tool_use("t1", "find_customer", {"name": "Hina"})], "tool_use"),
            message(
                [
                    tool_use(
                        "t2",
                        "record_entry",
                        {"customer_id": "C-005", "kind": "credit", "amount": 250, "note": "doodh",
                         "allow_duplicate": False},
                    )
                ],
                "tool_use",
            ),
            message([text("Hina Tariq ke khate mein Rs 250 likh diye. Naya balance Rs 550.")]),
        ]
    )
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "Hina ko 250 ka doodh diya")

    assert reply.text.startswith("Hina Tariq ke khate mein Rs 250")
    assert len(reply.entry_ids) == 1 and reply.pending_entry_ids == []
    assert db.balance("C-005") == 550
    assert "New balance: Rs 550" in _tool_results(client.requests[2])[0]["content"]
    assert reply.usage["input_tokens"] == 300


def test_request_shape(make_agent, db) -> None:
    agent, client = make_agent([message([text("Ji?")])])
    agent.reply(db.create_conversation(), "salam")

    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["fallbacks"] == "default"
    assert "Bismillah General Store" in request["system"]
    for removed in ("thinking", "temperature", "tool_choice"):
        assert removed not in request


def test_models_without_fallbacks_get_no_fallback_params(make_agent, db) -> None:
    agent, client = make_agent([message([text("Ji?")])], model="claude-haiku-5-5")
    agent.reply(db.create_conversation(), "salam")
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


def test_several_entries_in_one_message_go_back_in_one_user_turn(make_agent, db) -> None:
    calls = [
        tool_use("t1", "record_entry", {"customer_id": "C-001", "kind": "credit", "amount": 200, "note": "",
                                        "allow_duplicate": False}),
        tool_use("t2", "record_entry", {"customer_id": "C-005", "kind": "credit", "amount": 350, "note": "",
                                        "allow_duplicate": False}),
    ]
    agent, client = make_agent([message(calls, "tool_use"), message([text("Dono likh diye.")])])
    reply = agent.reply(db.create_conversation(), "Ahmed Raza ko 200, Hina ko 350")

    results = _tool_results(client.requests[1])
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert len(reply.entry_ids) == 2


def test_large_entry_is_reported_as_pending(make_agent, db) -> None:
    agent, _ = make_agent(
        [
            message([tool_use("t1", "record_entry", {"customer_id": "C-003", "kind": "credit", "amount": 15000,
                                                     "note": "rashan", "allow_duplicate": False})], "tool_use"),
            message([text("Rs 15,000 ki entry aap ki tasdeeq ke liye ruki hui hai.")]),
        ]
    )
    reply = agent.reply(db.create_conversation(), "Sana ko 15000 ka rashan udhaar diya")
    assert reply.pending_entry_ids == reply.entry_ids
    assert db.balance("C-003") == 0


def test_tool_errors_are_flagged_for_the_model(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([tool_use("t1", "record_entry", {"customer_id": "C-999", "kind": "credit", "amount": 10,
                                                     "note": "", "allow_duplicate": False})], "tool_use"),
            message([text("Ye customer nahi mila.")]),
        ]
    )
    agent.reply(db.create_conversation(), "C-999 ko 10")
    [result] = _tool_results(client.requests[1])
    assert result["is_error"] is True


def test_reminder_reaches_the_reply(make_agent, db) -> None:
    agent, _ = make_agent(
        [
            message([tool_use("t1", "prepare_reminder", {"customer_id": "C-004"})], "tool_use"),
            message([text("Bilal Khan ke liye reminder tayyar hai.")]),
        ]
    )
    reply = agent.reply(db.create_conversation(), "Bilal ko yaad dila do")
    [reminder] = reply.reminders
    assert reminder.customer_id == "C-004" and "Rs 5,000" in reminder.text


def test_refusal_gets_a_fixed_reply_and_the_conversation_continues(make_agent, db) -> None:
    agent, client = make_agent([message([], "refusal"), message([text("Ji, batayein.")])])
    conversation_id = db.create_conversation()

    first = agent.reply(conversation_id, "something declined")
    assert first.text == REFUSAL_TEXT and first.stop_reason == "refusal"

    agent.reply(conversation_id, "theek hai")
    replayed = client.requests[1]["messages"]
    assert replayed[1] == {"role": "assistant", "content": [{"type": "text", "text": REFUSAL_TEXT}]}


def test_turn_limit_stops_the_loop(make_agent, db) -> None:
    loop = [message([tool_use(f"t{i}", "list_balances", {})], "tool_use") for i in range(3)]
    agent, client = make_agent(loop, max_turns=3)
    reply = agent.reply(db.create_conversation(), "hisaab")

    assert reply.stop_reason == "max_turns" and reply.text == GAVE_UP_TEXT
    assert len(client.requests) == 3


def test_history_is_append_only_and_thinking_is_replayed_unchanged(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([thinking("sig-1"), tool_use("t1", "list_balances", {})], "tool_use"),
            message([text("Kul Rs 7,250 baqi hain.")]),
            message([text("Ji.")]),
        ]
    )
    conversation_id = db.create_conversation()
    agent.reply(conversation_id, "kis kis ka udhaar baqi hai?")
    agent.reply(conversation_id, "shukriya")

    earlier = client.requests[1]["messages"]
    latest = client.requests[2]["messages"]
    assert latest[: len(earlier)] == earlier
    assert earlier[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-1"}


def test_api_failure_saves_no_conversation_turn(make_agent, db) -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    agent, _ = make_agent([error])
    conversation_id = db.create_conversation()
    with pytest.raises(anthropic.APIConnectionError):
        agent.reply(conversation_id, "Hina ko 100")
    assert db.load_messages(conversation_id) == []
