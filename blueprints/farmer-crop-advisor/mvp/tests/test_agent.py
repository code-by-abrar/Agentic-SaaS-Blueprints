"""The agent loop with scripted Claude responses (no network, no API key)."""

import base64

import anthropic
import httpx2
import pytest

from app.agent import DOSE_BLOCKED_TEXT, GAVE_UP_TEXT, PHOTO_ONLY_TEXT, REFUSAL_TEXT
from tests.fakes import message, text, thinking, tool_use

DIAGNOSIS = {"crop": "wheat", "problem_id": "wheat-yellow-rust", "confidence": "high", "observed_signs": "yellow stripes"}


def diagnosis_script(final: str = "This is yellow rust. See the steps below.") -> list:
    return [
        message([thinking(), tool_use("t1", "get_crop_guide", {"crop": "wheat"})], "tool_use"),
        message([tool_use("t2", "record_diagnosis", DIAGNOSIS)], "tool_use"),
        message([text(final)]),
    ]


def test_photo_message_becomes_a_diagnosis_card(make_agent, db, add_photo) -> None:
    agent, client = make_agent(diagnosis_script())
    conversation_id = db.create_conversation()
    photo_id = add_photo(conversation_id)

    reply = agent.reply(conversation_id, "wheat leaves", [photo_id])

    assert reply.text.startswith("This is yellow rust")
    [card] = reply.cards
    assert card["problem_id"] == "wheat-yellow-rust" and card["status"] == "advised"
    assert reply.usage["input_tokens"] == 300
    assert len(client.requests) == 3


def test_photo_is_sent_as_a_real_image_block_before_the_text(make_agent, db, add_photo) -> None:
    agent, client = make_agent([message([text("Yes?")])])
    conversation_id = db.create_conversation()
    photo_id = add_photo(conversation_id)
    agent.reply(conversation_id, "what is this?", [photo_id])

    image, words = client.requests[0]["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["type"] == "base64"
    assert image["source"]["media_type"] == "image/jpeg"
    assert base64.standard_b64decode(image["source"]["data"]) == db.get_photo(photo_id)["data"]
    assert words == {"type": "text", "text": "what is this?"}


def test_history_stores_photo_references_and_replays_the_same_bytes(make_agent, db, add_photo) -> None:
    agent, client = make_agent([message([text("Which crop is it?")]), message([text("Okay.")])])
    conversation_id = db.create_conversation()
    photo_id = add_photo(conversation_id)
    agent.reply(conversation_id, "", [photo_id])
    agent.reply(conversation_id, "wheat")

    stored = db.load_messages(conversation_id)
    assert stored[0]["content"][0] == {"type": "image", "photo_id": photo_id}
    assert stored[0]["content"][1] == {"type": "text", "text": PHOTO_ONLY_TEXT}

    first, second = client.requests[0]["messages"], client.requests[1]["messages"]
    assert second[: len(first)] == first  # the photo is replayed byte for byte
    assert second[0]["content"][0]["source"]["data"] == first[0]["content"][0]["source"]["data"]


def test_request_shape(make_agent, db) -> None:
    agent, client = make_agent([message([text("Please send a photo.")])])
    agent.reply(db.create_conversation(), "salam")

    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "high"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert "Crop Helper" in request["system"]
    assert {t["name"] for t in request["tools"]} == {"get_crop_guide", "record_diagnosis", "request_expert"}
    for removed in ("thinking", "temperature", "tool_choice"):
        assert removed not in request


def test_models_without_fallbacks_get_no_fallback_params(make_agent, db) -> None:
    agent, client = make_agent([message([text("Yes?")])], model="claude-haiku-5-5")
    agent.reply(db.create_conversation(), "salam")
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


def test_tool_errors_are_flagged_for_the_model(make_agent, db, add_photo) -> None:
    bad = dict(DIAGNOSIS, problem_id="rice-blast")
    agent, client = make_agent(
        [message([tool_use("t1", "record_diagnosis", bad)], "tool_use"), message([text("Let me look again.")])]
    )
    conversation_id = db.create_conversation()
    agent.reply(conversation_id, "wheat", [add_photo(conversation_id)])
    [result] = client.requests[1]["messages"][-1]["content"]
    assert result["is_error"] is True and result["tool_use_id"] == "t1"


def test_parallel_tool_results_go_back_in_one_user_turn(make_agent, db, add_photo) -> None:
    calls = [
        tool_use("t1", "record_diagnosis", DIAGNOSIS),
        tool_use("t2", "record_diagnosis", dict(DIAGNOSIS, problem_id="aphids", confidence="medium")),
    ]
    agent, client = make_agent([message(calls, "tool_use"), message([text("There are two problems.")])])
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "wheat", [add_photo(conversation_id)])

    results = client.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert len(reply.cards) == 2


def expert_reviewed_conversation(make_agent, db, add_photo, **overrides):
    """A low-confidence case that an expert has answered. Returns (agent, client, conversation_id, case_id)."""
    agent, client = make_agent(
        [
            message([tool_use("t1", "record_diagnosis", dict(DIAGNOSIS, confidence="low"))], "tool_use"),
            message([text("An expert is reviewing it.")]),
            message([text("The expert says it is rust.")]),
            message([text("OK.")]),
        ],
        **overrides,
    )
    conversation_id = db.create_conversation()
    first = agent.reply(conversation_id, "wheat", [add_photo(conversation_id)])
    case_id = first.cards[0]["case_id"]
    assert db.review_case(case_id, "It is yellow rust; spray as the label says.")
    return agent, client, conversation_id, case_id


def test_expert_answer_arrives_as_a_system_message_exactly_once(make_agent, db, add_photo) -> None:
    agent, client, conversation_id, case_id = expert_reviewed_conversation(make_agent, db, add_photo)

    agent.reply(conversation_id, "what did the expert say?")
    *_, user, system = client.requests[2]["messages"]
    assert user == {"role": "user", "content": [{"type": "text", "text": "what did the expert say?"}]}
    assert system["role"] == "system"
    assert system["content"].startswith(f"Answer from the agriculture expert who reviewed case {case_id}")
    assert "yellow rust" in system["content"]

    agent.reply(conversation_id, "thanks")
    roles = [m["role"] for m in client.requests[3]["messages"]]
    assert roles.count("system") == 1  # kept in history, not delivered again
    assert roles[-1] == "user"
    # A system message is always followed by an assistant turn in the stored history.
    stored = db.load_messages(conversation_id)
    index = [m["role"] for m in stored].index("system")
    assert stored[index + 1]["role"] == "assistant"


def test_expert_answer_falls_back_to_a_text_block_on_models_without_system_messages(
    make_agent, db, add_photo
) -> None:
    agent, client, conversation_id, case_id = expert_reviewed_conversation(
        make_agent, db, add_photo, model="claude-sonnet-5"
    )
    agent.reply(conversation_id, "what did the expert say?")
    last = client.requests[2]["messages"][-1]
    assert last["role"] == "user"
    note, words = last["content"]
    assert case_id in note["text"] and words["text"] == "what did the expert say?"


def test_a_dose_written_by_the_model_never_reaches_the_farmer(make_agent, db) -> None:
    dose_reply = "Spray propiconazole at 200 ml per acre."
    agent, _ = make_agent([message([text(dose_reply)])])
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "how much spray should I use?")

    assert reply.text == DOSE_BLOCKED_TEXT and reply.stop_reason == "dose_blocked"
    # The stored history keeps the model's own blocks unchanged.
    assert db.load_messages(conversation_id)[1]["content"] == [{"type": "text", "text": dose_reply}]


def test_refusal_gets_a_fixed_reply_and_the_conversation_continues(make_agent, db) -> None:
    agent, client = make_agent([message([], "refusal"), message([text("Sure, send a photo.")])])
    conversation_id = db.create_conversation()

    first = agent.reply(conversation_id, "something declined")
    assert first.text == REFUSAL_TEXT and first.stop_reason == "refusal"

    agent.reply(conversation_id, "okay")
    replayed = client.requests[1]["messages"]
    assert replayed[1] == {"role": "assistant", "content": [{"type": "text", "text": REFUSAL_TEXT}]}


def test_turn_limit_stops_the_loop(make_agent, db) -> None:
    loop = [message([tool_use(f"t{i}", "get_crop_guide", {"crop": "wheat"})], "tool_use") for i in range(3)]
    agent, client = make_agent(loop, max_turns=3)
    reply = agent.reply(db.create_conversation(), "wheat")

    assert reply.stop_reason == "max_turns" and reply.text == GAVE_UP_TEXT
    assert len(client.requests) == 3


def test_thinking_is_replayed_unchanged(make_agent, db) -> None:
    agent, client = make_agent(
        [
            message([thinking("sig-1"), tool_use("t1", "get_crop_guide", {"crop": "tomato"})], "tool_use"),
            message([text("Please send a photo.")]),
            message([text("OK.")]),
        ]
    )
    conversation_id = db.create_conversation()
    agent.reply(conversation_id, "tomato leaves")
    agent.reply(conversation_id, "acha")

    earlier, latest = client.requests[1]["messages"], client.requests[2]["messages"]
    assert latest[: len(earlier)] == earlier
    assert earlier[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-1"}


def test_api_failure_saves_no_conversation_turn(make_agent, db, add_photo) -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    agent, _ = make_agent([error])
    conversation_id = db.create_conversation()
    with pytest.raises(anthropic.APIConnectionError):
        agent.reply(conversation_id, "wheat", [add_photo(conversation_id)])
    assert db.load_messages(conversation_id) == []
