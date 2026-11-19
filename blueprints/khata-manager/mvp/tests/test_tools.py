"""Tools against a real (temporary) SQLite database with the seed data.

Seed balances: C-001 Ahmed Raza 1,150 · C-002 Ahmed (doodh wala) 800 · C-003 Sana Bibi 0 ·
C-004 Bilal Khan 5,000 · C-005 Hina Tariq 300 (no phone).
"""

import json

from app.tools import TOOL_DEFINITIONS


def run(executor, tool_name, /, **tool_input):
    return executor.run(tool_name, tool_input)


def record(executor, customer_id="C-005", kind="credit", amount=250, note="doodh", allow_duplicate=False):
    return run(
        executor, "record_entry", customer_id=customer_id, kind=kind, amount=amount, note=note,
        allow_duplicate=allow_duplicate,
    )


def test_seed_balances(db) -> None:
    balances = {c["id"]: c["balance"] for c in db.list_customers()}
    assert balances == {"C-001": 1150, "C-002": 800, "C-003": 0, "C-004": 5000, "C-005": 300}


def test_every_tool_is_strict() -> None:
    for tool in TOOL_DEFINITIONS:
        assert tool["strict"] is True
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


# ---------- find / add ----------


def test_find_customer_lists_both_ahmeds_and_asks(executor) -> None:
    outcome = run(executor, "find_customer", name="Ahmad")
    payload = json.loads(outcome.content.split(" More than one")[0])
    assert {m["customer_id"] for m in payload["matches"]} == {"C-001", "C-002"}
    assert "ask the shopkeeper which one" in outcome.content


def test_find_customer_no_match(executor) -> None:
    assert "new customer" in run(executor, "find_customer", name="Zainab").content


def test_add_customer(executor, db) -> None:
    outcome = run(executor, "add_customer", name="Zainab", label="", phone="")
    assert "C-006" in outcome.content
    assert db.get_customer("C-006")["name"] == "Zainab"


def test_add_customer_refuses_an_exact_duplicate(executor) -> None:
    outcome = run(executor, "add_customer", name="ahmed", label="Doodh Wala", phone="")
    assert outcome.is_error
    assert "C-002" in outcome.content


def test_add_customer_rejects_empty_names(executor) -> None:
    assert run(executor, "add_customer", name="  ", label="", phone="").is_error


# ---------- record_entry ----------


def test_credit_is_saved_with_the_new_balance(executor, db) -> None:
    outcome = record(executor)
    assert "saved for Hina Tariq" in outcome.content
    assert "New balance: Rs 550" in outcome.content
    assert db.balance("C-005") == 550
    [entry_id] = executor.entry_ids
    saved = db.get_entry(entry_id)
    assert saved["source_text"] == "test message"  # the original message is kept for audit
    assert saved["delta"] == 250


def test_payment_reduces_the_balance(executor, db) -> None:
    outcome = record(executor, customer_id="c-001", kind="payment", amount=150, note="")
    assert "New balance: Rs 1,000" in outcome.content
    assert db.balance("C-001") == 1000


def test_overpayment_is_not_saved(executor, db) -> None:
    outcome = record(executor, kind="payment", amount=400)
    assert outcome.content.startswith("NOT SAVED")
    assert db.balance("C-005") == 300
    assert executor.entry_ids == []


def test_large_entry_is_pending_and_not_in_the_balance(executor, db) -> None:
    outcome = record(executor, customer_id="C-003", amount=15_000)
    assert "PENDING" in outcome.content
    assert db.balance("C-003") == 0
    assert executor.pending_entry_ids == executor.entry_ids
    assert [e["id"] for e in db.list_pending()] == executor.entry_ids


def test_repeated_message_is_caught_then_allowed(executor, db) -> None:
    record(executor)
    second = record(executor)
    assert second.content.startswith("NOT SAVED") and "allow_duplicate" in second.content
    assert db.balance("C-005") == 550
    third = record(executor, allow_duplicate=True)
    assert "New balance: Rs 800" in third.content


def test_unknown_customer_is_a_tool_error(executor) -> None:
    outcome = record(executor, customer_id="C-999")
    assert outcome.is_error and "find_customer" in outcome.content


def test_non_integer_amount_is_a_tool_error(executor) -> None:
    assert record(executor, amount=12.5).is_error
    assert record(executor, amount=True).is_error


def test_unknown_tool(executor) -> None:
    assert executor.run("delete_everything", {}).is_error


def test_missing_arguments_are_a_tool_error(executor) -> None:
    assert executor.run("record_entry", {"customer_id": "C-005"}).is_error


# ---------- reading ----------


def test_customer_khata_shows_entries_in_local_time(executor) -> None:
    payload = json.loads(run(executor, "get_customer_khata", customer_id="C-001").content)
    assert payload["balance"] == 1150
    assert len(payload["latest_entries"]) == 3
    assert payload["latest_entries"][0]["note"] == "ghee 1 kg"  # newest first
    assert len(payload["latest_entries"][0]["date"]) == 16  # "YYYY-MM-DD HH:MM"


def test_list_balances_skips_customers_who_owe_nothing(executor) -> None:
    payload = json.loads(run(executor, "list_balances").content)
    assert [c["customer_id"] for c in payload["customers"]] == ["C-004", "C-001", "C-002", "C-005"]
    assert payload["total_owed"] == 7250
    bilal = payload["customers"][0]
    assert bilal["days_since_last_payment"] is None
    assert payload["customers"][1]["days_since_last_payment"] == 5


# ---------- reverse_entry ----------


def test_wrong_entry_is_reversed_not_deleted(executor, db) -> None:
    record(executor, amount=2500)
    [entry_id] = executor.entry_ids
    outcome = run(executor, "reverse_entry", entry_id=entry_id, reason="galti se 2500 likha")
    assert "New balance: Rs 300" in outcome.content
    entries = db.entries_for("C-005")
    assert len(entries) == 3  # original, the wrong one, and the correction
    assert entries[0]["kind"] == "reversal" and entries[0]["reverses_entry_id"] == entry_id
    assert db.get_entry(entry_id)["status"] == "confirmed"  # the original row is untouched


def test_entry_cannot_be_reversed_twice(executor) -> None:
    record(executor)
    entry_id = executor.entry_ids[0]
    run(executor, "reverse_entry", entry_id=entry_id, reason="ghalat")
    assert run(executor, "reverse_entry", entry_id=entry_id, reason="ghalat").content.startswith("NOT REVERSED")


def test_reversing_an_unknown_entry(executor) -> None:
    assert run(executor, "reverse_entry", entry_id="E-NOPE00", reason="x").content.startswith("NOT REVERSED")


def test_large_reversal_needs_confirmation(executor, db) -> None:
    entry_id = record(executor, customer_id="C-003", amount=12_000) and executor.entry_ids[0]
    db.set_pending_status(entry_id, "confirmed")
    outcome = run(executor, "reverse_entry", entry_id=entry_id, reason="ghalat customer")
    assert "PENDING" in outcome.content
    assert db.balance("C-003") == 12_000


# ---------- reminders ----------


def test_reminder_with_whatsapp_link(executor, db) -> None:
    outcome = run(executor, "prepare_reminder", customer_id="C-004")
    assert "WhatsApp button" in outcome.content
    [reminder] = executor.reminders
    assert "Rs 5,000" in reminder.text
    assert reminder.whatsapp_url.startswith("https://wa.me/923990000104?text=")
    assert db.last_reminder("C-004")["balance"] == 5000


def test_second_reminder_is_blocked_by_the_cooldown(executor) -> None:
    run(executor, "prepare_reminder", customer_id="C-004")
    outcome = run(executor, "prepare_reminder", customer_id="C-004")
    assert outcome.content.startswith("No reminder prepared")
    assert len(executor.reminders) == 1


def test_no_reminder_when_nothing_is_owed(executor) -> None:
    assert run(executor, "prepare_reminder", customer_id="C-003").content.startswith("No reminder prepared")


def test_reminder_without_a_phone_number(executor) -> None:
    run(executor, "prepare_reminder", customer_id="C-005")
    assert executor.reminders[0].whatsapp_url is None
