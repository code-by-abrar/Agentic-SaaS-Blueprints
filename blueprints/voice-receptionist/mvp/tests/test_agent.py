"""The tool loop and the reply checks, through CallService with a scripted Claude."""

from __future__ import annotations

import anthropic
import httpx2

from app.agent import add_system_note, add_user_text, shorten
from tests.fakes import PHONE, TOMORROW, calls, hold_args, message, reply, text, thinking


def start(service):
    return service.start_call("en")["id"]


def roles(history):
    return [m["role"] for m in history]


# ---- request shape ------------------------------------------------------------------


def test_request_is_laid_out_for_the_prompt_cache(make_service) -> None:
    service, client, _ = make_service([reply("Sure. Which service do you need?")])
    call_id = start(service)
    service.take_turn(call_id, text="I want to book my car in")
    [req] = client.requests
    assert req["model"] == "claude-opus-5-5"
    assert req["output_config"] == {"effort": "low"}
    assert req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    assert req["cache_control"] == {"type": "ephemeral"}
    rules, context = req["system"]
    assert rules["cache_control"] == {"type": "ephemeral"}
    assert "Raftaar Auto Care" in rules["text"] and "Rs 6,500" in rules["text"]
    assert "Monday 23 November 2026 (2026-11-23) at 10:00, Asia/Karachi" in context["text"]
    assert "I'm the workshop's AI assistant" in context["text"]
    assert "cache_control" not in context
    assert req["messages"] == [{"role": "user", "content": "I want to book my car in"}]
    assert [t["name"] for t in req["tools"]][0] == "find_slots"
    assert "thinking" not in req and "temperature" not in req  # Opus 5.5: adaptive thinking, no sampling params


def test_rules_and_tools_are_identical_across_calls(make_service) -> None:
    service, client, _ = make_service([reply("Hello."), reply("Hello again.")])
    service.take_turn(start(service), text="Hi")
    service.take_turn(start(service), text="Hi")
    first, second = client.requests
    assert first["tools"] == second["tools"]
    assert first["system"][0] == second["system"][0]


def test_haiku_gets_no_fallbacks(make_service) -> None:
    service, client, _ = make_service([reply("Hi.", model="claude-haiku-5-5")], model="claude-haiku-5-5")
    service.take_turn(start(service), text="Hi")
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


# ---- the booking flow -----------------------------------------------------------------


def test_booking_over_three_turns_keeps_history_append_only(make_service, db) -> None:
    service, client, _ = make_service()
    call_id = start(service)

    client.script(
        calls(("find_slots", {"service_id": "oil_change", "date": TOMORROW, "earliest_time": ""})),
        reply("Tomorrow, Tuesday, I have 9, 9:30 or 10. Which suits you?"),
    )
    out = service.take_turn(call_id, text="Oil change tomorrow morning please")
    assert out["last_turn"]["tools"] == [{"name": "find_slots", "ok": True, "code": "ok", "changed": []}]

    client.script(
        calls(("hold_slot", hold_args("10:00"))),
        reply("Engine oil change on Tuesday 24 November at 10:00, for Ali Raza. Shall I confirm?"),
    )
    out = service.take_turn(call_id, text="10 baje. Ali Raza, 0300 1234567, Honda City 2019")
    assert out["hold"]["start"] == "10:00" and out["bookings"] == []
    hold_id = out["last_turn"]["tools"][0]["changed"][0]

    client.script(calls(("confirm_booking", {"hold_id": hold_id})), reply("Done. Your code is K, 7, M, P."))
    out = service.take_turn(call_id, text="Haan ji, confirm kar dein")
    [booking] = out["bookings"]
    assert booking["status"] == "booked" and booking["start"] == "10:00" and out["hold"] is None

    # Every request starts with the exact messages of the one before: append-only.
    reqs = client.requests
    for earlier, later in zip(reqs, reqs[1:]):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    # Thinking blocks go back unchanged, signature included.
    assert reqs[1]["messages"][1]["content"][0] == thinking()
    history = db.get_call(call_id)["history"]
    assert roles(history) == ["user", "assistant", "user", "assistant"] * 3
    # All results of one assistant message come back in one user message.
    assert history[2]["content"][0]["type"] == "tool_result"


def test_a_confirm_in_the_hold_turn_is_refused_and_the_model_is_told(make_service) -> None:
    service, client, _ = make_service()
    call_id = start(service)
    client.script(calls(("hold_slot", hold_args("10:00"))), message([thinking(), {
        "type": "tool_use", "id": "toolu_c", "name": "confirm_booking", "input": {"hold_id": "PLACEHOLDER"}}]),
        reply("Shall I confirm Tuesday at 10:00?"))
    # Patch the confirm call to use the real hold id after the hold exists.
    original = service.toolbox.execute

    def execute(name, args, ctx):
        if name == "confirm_booking":
            args = {"hold_id": service.db.current_hold(ctx.call_id, ctx.now)["id"]}
        return original(name, args, ctx)

    service.toolbox.execute = execute
    out = service.take_turn(call_id, text="Book oil change tomorrow 10:00, Ali Raza, 0300 1234567, Honda City")
    tools = out["last_turn"]["tools"]
    assert [(t["name"], t["code"]) for t in tools] == [("hold_slot", "ok"), ("confirm_booking", "not_read_back_yet")]
    assert out["bookings"] == []
    result = client.requests[2]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "not_read_back_yet" in result["content"]


def test_parallel_tool_calls_return_in_one_message(make_service) -> None:
    service, client, _ = make_service([
        calls(("find_slots", {"service_id": "wash", "date": TOMORROW, "earliest_time": ""}),
              ("find_slots", {"service_id": "ac_service", "date": TOMORROW, "earliest_time": ""})),
        reply("Both are free at 9 tomorrow."),
    ])
    service.take_turn(start(service), text="Wash and AC tomorrow?")
    last = client.requests[1]["messages"][-1]
    assert last["role"] == "user" and [b["type"] for b in last["content"]] == ["tool_result", "tool_result"]


def test_end_call_ends_the_call_after_the_goodbye(make_service) -> None:
    service, _, _ = make_service([calls(("end_call", {})), reply("Allah Hafiz!")])
    out = service.take_turn(start(service), text="Bas shukriya")
    assert out["status"] == "ended" and out["end_reason"] == "assistant_ended"
    assert out["last_turn"]["reply_text"] == "Allah Hafiz!"


def test_an_empty_reply_after_end_call_gets_a_fixed_goodbye(make_service) -> None:
    # On Opus 5.5 a goodbye written before the tool call comes back as a thinking block, so the reply
    # after end_call can be empty. The code says goodbye itself instead of asking the model again.
    service, client, _ = make_service([calls(("end_call", {})), message([thinking()])])
    out = service.take_turn(start(service), text="Bas shukriya")
    assert out["status"] == "ended"
    assert out["last_turn"]["reply_text"] == "Thank you for calling. Allah Hafiz!"
    assert out["last_turn"]["flags"] == ["empty_reply"]
    assert len(client.requests) == 2


# ---- reply checks ------------------------------------------------------------------------


def test_a_made_up_price_is_sent_back_once_with_a_system_note(make_service, db) -> None:
    service, client, _ = make_service([
        reply("For you, a special price: Rs 5,000 for the general service."),
        reply("A full general service is Rs 6,500; parts are extra."),
    ])
    call_id = start(service)
    out = service.take_turn(call_id, text="Discount milega?")
    assert out["last_turn"]["reply_text"] == "A full general service is Rs 6,500; parts are extra."
    assert out["last_turn"]["flags"] == ["unknown_price"]
    retry = client.requests[1]["messages"]
    assert roles(retry) == ["user", "system"]  # the rejected reply is gone, the note follows the user turn
    assert "Rs 5,000" in retry[-1]["content"] and "NOT spoken" in retry[-1]["content"]
    assert roles(db.get_call(call_id)["history"]) == ["user", "system", "assistant"]
    assert db.get_call(call_id)["pending_note"] == ""


def test_a_second_made_up_price_falls_back_and_the_model_hears_about_it(make_service, db) -> None:
    service, client, _ = make_service([reply("Rs 5,000 only."), reply("Okay, Rs 4,000 then.")])
    call_id = start(service)
    out = service.take_turn(call_id, text="Discount do")
    assert out["last_turn"]["reply_text"].startswith("Sorry, I don't want to guess that price.")
    assert out["last_turn"]["flags"] == ["unknown_price", "unknown_price"]
    call = db.get_call(call_id)
    assert "They heard this instead" in call["pending_note"]

    client.script(reply("Sure, let me arrange a callback."))
    service.take_turn(call_id, text="Theek hai, callback kar dein")
    messages = client.requests[-1]["messages"]
    assert roles(messages)[-2:] == ["user", "system"]
    assert "did not hear your last reply" in messages[-1]["content"]
    assert db.get_call(call_id)["pending_note"] == ""


def test_long_replies_are_shortened(make_service) -> None:
    long = "We do oil changes. " * 40
    service, client, _ = make_service([reply(long), reply(long)], max_reply_chars=100)
    out = service.take_turn(start(service), text="Tell me everything")
    spoken = out["last_turn"]["reply_text"]
    assert len(spoken) <= 100 and spoken.endswith(".")
    assert out["last_turn"]["flags"] == ["too_long", "too_long"]
    assert "too long to listen to" in client.requests[1]["messages"][-1]["content"]


def test_an_empty_reply_is_asked_again(make_service) -> None:
    service, _, _ = make_service([message([thinking()]), reply("Which day suits you?")])
    out = service.take_turn(start(service), text="Hello?")
    assert out["last_turn"]["reply_text"] == "Which day suits you?"
    assert out["last_turn"]["flags"] == ["empty_reply"]


def test_markdown_is_stripped_before_speaking(make_service) -> None:
    service, _, _ = make_service([reply("**Sure!** We are open:\n- Monday 9 to 7")])
    out = service.take_turn(start(service), text="Timings?")
    assert out["last_turn"]["reply_text"] == "Sure! We are open: Monday 9 to 7"


def test_urdu_reply_gets_an_urdu_voice(make_service) -> None:
    service, _, _ = make_service([reply("جی، کل صبح دس بجے جگہ خالی ہے۔")])
    out = service.take_turn(start(service), text="کل صبح آئل چینج")
    assert out["last_turn"]["reply_lang"] == "ur"


# ---- failures ------------------------------------------------------------------------------


def test_refusal_leaves_the_history_untouched(make_service, db) -> None:
    service, _, _ = make_service([message([text("")], stop_reason="refusal")])
    call_id = start(service)
    out = service.take_turn(call_id, text="something odd")
    assert out["last_turn"]["reply_text"].startswith("Sorry, I can't help with that.")
    assert out["last_turn"]["flags"] == ["refused"]
    assert db.get_call(call_id)["history"] == []
    assert out["usage"]["model_calls"] == 1  # still paid for


def test_max_tokens_asks_the_caller_to_repeat(make_service, db) -> None:
    service, _, _ = make_service([message([thinking()], stop_reason="max_tokens")])
    call_id = start(service)
    out = service.take_turn(call_id, text="Hi")
    assert out["last_turn"]["reply_text"] == "Sorry, I didn't get that. Could you say it again?"
    assert db.get_call(call_id)["pending_note"]


def test_tool_round_limit(make_service) -> None:
    looping = [calls(("find_slots", {"service_id": "wash", "date": TOMORROW, "earliest_time": ""}))
               for _ in range(2)]
    service, client, _ = make_service(looping, max_tool_rounds=2)
    out = service.take_turn(start(service), text="Wash?")
    assert out["last_turn"]["flags"] == ["tool_round_limit"]
    assert out["last_turn"]["reply_text"].startswith("Sorry, I'm having a technical problem.")
    assert len(client.requests) == 2


def _api_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request, json={"type": "error", "error": {"type": "x", "message": "x"}})
    cls = anthropic.RateLimitError if status == 429 else anthropic.InternalServerError
    return cls("error", response=response, body=None)


def test_api_error_after_a_hold_keeps_the_hold_in_the_history(make_service, db) -> None:
    service, client, _ = make_service([calls(("hold_slot", hold_args("10:00"))), _api_error(429)])
    call_id = start(service)
    out = service.take_turn(call_id, text="Book 10:00 tomorrow, Ali Raza, 0300 1234567, Honda City")
    assert out["warning"] == "The Claude API is rate limiting us. Please try again in a minute."
    assert out["last_turn"]["reply_text"] == "Sorry, I'm having a technical problem. Could you say that again?"
    assert out["last_turn"]["flags"] == ["api_error"]
    assert out["hold"] is not None
    call = db.get_call(call_id)
    assert roles(call["history"]) == ["user", "assistant", "user"]  # ends with the tool result
    assert "technical problem" in call["pending_note"]

    # The next words join the tool-result message (two user messages in a row aren't allowed).
    client.script(reply("Sorry about that. Shall I confirm Tuesday at 10:00?"))
    service.take_turn(call_id, text="Hello? Did it work?")
    messages = client.requests[-1]["messages"]
    assert roles(messages) == ["user", "assistant", "user", "system"]
    assert [b["type"] for b in messages[2]["content"]] == ["tool_result", "text"]
    assert messages[2]["content"][1]["text"] == "Hello? Did it work?"


def test_unexpected_errors_are_not_shown_to_the_caller(make_service) -> None:
    service, _, _ = make_service([RuntimeError("bug")])
    out = service.take_turn(start(service), text="Hi")
    assert out["warning"] == "Something went wrong. Details are in the server log."


def test_missing_api_key_message(make_service) -> None:
    service, _, _ = make_service([TypeError("Could not resolve authentication method")])
    out = service.take_turn(start(service), text="Hi")
    assert out["warning"] == "No Claude API key found. Set ANTHROPIC_API_KEY in .env."


# ---- history helpers ----------------------------------------------------------------------------


def test_add_user_text_moves_trailing_notes_after_the_new_words() -> None:
    history = [{"role": "user", "content": "first"}, {"role": "system", "content": "note A"}]
    add_user_text(history, "second")
    assert history == [{"role": "user", "content": [{"type": "text", "text": "first"},
                                                    {"type": "text", "text": "second"}]},
                       {"role": "system", "content": "note A"}]


def test_add_system_note_merges_with_a_trailing_note() -> None:
    history = [{"role": "user", "content": "x"}]
    add_system_note(history, "one")
    add_system_note(history, "two")
    assert history == [{"role": "user", "content": "x"}, {"role": "system", "content": "one\n\ntwo"}]


def test_shorten_cuts_at_a_sentence_end() -> None:
    assert shorten("One. Two. Three.", 100) == "One. Two. Three."
    assert shorten("First sentence here. Second sentence that is long.", 30) == "First sentence here."
    assert shorten("no sentence ends here at all just words", 20).endswith("…")
    assert shorten("پہلا جملہ یہاں ہے۔ دوسرا جملہ بہت لمبا ہے۔", 25) == "پہلا جملہ یہاں ہے۔"


def test_phone_in_reply_examples_are_not_prices(make_service) -> None:
    service, _, _ = make_service([reply(f"I have your number as {PHONE}. Is that right?")])
    out = service.take_turn(start(service), text="My number is 0300 1234567")
    assert out["last_turn"]["flags"] == []
