"""Tools the ledger agent can call, and the code that runs them.

The model's job: understand the shopkeeper's message (in English or
another language), pick the right customer, and call a tool with a whole-rupee amount.
The code's job: every rule about money (see ledger.py) and every number
shown back to the shopkeeper. The model never adds up balances itself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import Settings
from .db import Database, parse_iso, utcnow
from .ledger import (
    check_new_entry,
    check_reminder,
    check_reversal,
    match_customers,
    normalize_name,
    reminder_text,
    rupees,
    whatsapp_link,
)

ENTRY_KINDS = ["credit", "payment"]

# `strict: True` makes the API guarantee that every tool input matches its schema.
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "find_customer",
        "description": (
            "Find customers in the ledger by name. Spelling can vary (Ahmad / Ahmed). Returns every match with "
            "its customer_id, label and current balance. Call this before any other tool that needs a customer_id."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Name as the shopkeeper wrote it, e.g. 'Ahmed'"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_customer",
        "description": (
            "Add a new customer to the ledger. Only call this after find_customer found no match AND the "
            "shopkeeper confirmed this is a new customer."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "label": {
                    "type": "string",
                    "description": "Short detail to tell people apart, e.g. 'milkman' or 'street 3'. Empty if none.",
                },
                "phone": {"type": "string", "description": "Mobile number if the shopkeeper gave one, else empty"},
            },
            "required": ["name", "label", "phone"],
            "additionalProperties": False,
        },
    },
    {
        "name": "record_entry",
        "description": (
            "Write one entry in a customer's ledger. kind='credit' when the shop gave goods or cash on credit "
            "(the customer now owes more). kind='payment' when the customer paid money back. The ledger rules "
            "are applied automatically; the result says whether the entry was saved, saved as pending, or not "
            "saved and why."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_id": {"type": "string", "description": "From find_customer, e.g. C-001"},
                "kind": {"type": "string", "enum": ENTRY_KINDS},
                "amount": {"type": "integer", "description": "Whole rupees, e.g. 1500 for 'fifteen hundred'"},
                "note": {"type": "string", "description": "What was given or why, in a few words. Empty if none."},
                "allow_duplicate": {
                    "type": "boolean",
                    "description": "false, unless the shopkeeper confirmed a repeated entry is really a second one",
                },
            },
            "required": ["customer_id", "kind", "amount", "note", "allow_duplicate"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_customer_ledger",
        "description": "A customer's current balance and their latest entries (with entry IDs and dates).",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": {"type": "string"}},
            "required": ["customer_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_balances",
        "description": "Every customer who owes money, biggest balance first, with the total owed to the shop.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "reverse_entry",
        "description": (
            "Undo a wrong entry by adding a correction (reversal) entry. Entries are never edited or deleted. "
            "Use get_customer_ledger first to find the entry_id, and only reverse when the shopkeeper says an "
            "entry was a mistake."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string", "description": "e.g. E-1A2B3C"},
                "reason": {"type": "string", "description": "Why, in a few words"},
            },
            "required": ["entry_id", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "prepare_reminder",
        "description": (
            "Prepare a polite payment reminder for a customer who owes money. The message text and amount are "
            "generated by the system and shown to the shopkeeper with a WhatsApp button; nothing is sent "
            "automatically."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": {"type": "string"}},
            "required": ["customer_id"],
            "additionalProperties": False,
        },
    },
]


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Reminder:
    customer_id: str
    customer_name: str
    text: str
    whatsapp_url: str | None


@dataclass
class ToolExecutor:
    """Runs tool calls for one shopkeeper message and remembers what changed."""

    db: Database
    settings: Settings
    conversation_id: str
    source_text: str = ""
    now: datetime = field(default_factory=utcnow)
    entry_ids: list[str] = field(default_factory=list)
    pending_entry_ids: list[str] = field(default_factory=list)
    reminders: list[Reminder] = field(default_factory=list)

    def run(self, name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolOutcome(f"Unknown tool: {name}", is_error=True)
        try:
            return handler(**tool_input)
        except (TypeError, ValueError) as exc:
            # Bad input: tell the model what went wrong so it can retry or ask the shopkeeper.
            return ToolOutcome(f"Invalid input for {name}: {exc}", is_error=True)

    # ---------- helpers ----------

    def _customer(self, customer_id: str) -> dict[str, Any]:
        customer = self.db.get_customer(customer_id.strip().upper())
        if customer is None:
            raise ValueError(f"no customer with id {customer_id!r}. Use find_customer to get the id")
        return customer

    def _local(self, iso_value: str) -> str:
        return parse_iso(iso_value).astimezone(self.settings.local_tz).strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _display(customer: dict[str, Any]) -> str:
        return f"{customer['name']} ({customer['label']})" if customer.get("label") else customer["name"]

    # ---------- tools ----------

    def _tool_find_customer(self, name: str) -> ToolOutcome:
        matches = match_customers(name, self.db.list_customers())
        if not matches:
            return ToolOutcome(f"No customer matches {name!r}. Ask the shopkeeper if this is a new customer.")
        result = [
            {"customer_id": c["id"], "name": c["name"], "label": c["label"], "balance": c["balance"]}
            for c in matches[:5]
        ]
        note = " More than one match: ask the shopkeeper which one before writing anything." if len(result) > 1 else ""
        return ToolOutcome(json.dumps({"matches": result}) + note)

    def _tool_add_customer(self, name: str, label: str, phone: str) -> ToolOutcome:
        name, label, phone = name.strip(), label.strip(), phone.strip()
        if not normalize_name(name):
            raise ValueError("name must contain letters")
        if len(name) > 60 or len(label) > 60:
            raise ValueError("name and label must be 60 characters or fewer")
        wanted = normalize_name(f"{name} {label}")
        for c in self.db.list_customers():
            if normalize_name(f"{c['name']} {c['label']}") == wanted:
                return ToolOutcome(
                    f"{self._display(c)} already exists as {c['id']}. Use that customer, or add a label "
                    "that tells the two apart.",
                    is_error=True,
                )
        customer_id = self.db.create_customer(name, label, phone)
        return ToolOutcome(f"Customer {customer_id} added: {name}{f' ({label})' if label else ''}.")

    def _tool_record_entry(
        self, customer_id: str, kind: str, amount: int, note: str, allow_duplicate: bool
    ) -> ToolOutcome:
        customer = self._customer(customer_id)
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValueError("amount must be a whole number of rupees")
        balance = self.db.balance(customer["id"])
        decision = check_new_entry(
            kind=kind,
            amount=amount,
            balance=balance,
            recent_entries=self.db.entries_for(customer["id"], limit=20),
            now=self.now,
            confirm_above=self.settings.confirm_above,
            max_entry=self.settings.max_entry,
            duplicate_window_minutes=self.settings.duplicate_window_minutes,
            allow_duplicate=allow_duplicate,
        )
        who = self._display(customer)
        if decision.kind in ("rejected", "needs_confirmation"):
            return ToolOutcome(f"NOT SAVED for {who}: {decision.message}")

        delta = amount if kind == "credit" else -amount
        entry_id = self.db.create_entry(
            customer_id=customer["id"],
            kind=kind,
            amount=amount,
            delta=delta,
            note=note.strip()[:200],
            status=decision.kind,
            source_text=self.source_text[:500],
            conversation_id=self.conversation_id,
        )
        self.entry_ids.append(entry_id)
        label = "Credit" if kind == "credit" else "Payment"
        if decision.kind == "pending":
            self.pending_entry_ids.append(entry_id)
            return ToolOutcome(
                f"{label} of {rupees(amount)} for {who} is entry {entry_id}. {decision.message} "
                f"Balance stays {rupees(balance)} for now."
            )
        return ToolOutcome(
            f"{label} of {rupees(amount)} saved for {who} (entry {entry_id}). "
            f"New balance: {rupees(balance + delta)}."
        )

    def _tool_get_customer_ledger(self, customer_id: str) -> ToolOutcome:
        customer = self._customer(customer_id)
        entries = self.db.entries_for(customer["id"], limit=10)
        return ToolOutcome(
            json.dumps(
                {
                    "customer": self._display(customer),
                    "customer_id": customer["id"],
                    "balance": self.db.balance(customer["id"]),
                    "latest_entries": [
                        {
                            "entry_id": e["id"],
                            "date": self._local(e["created_at"]),
                            "kind": e["kind"],
                            "amount": e["amount"],
                            "note": e["note"],
                            "status": e["status"],
                            **({"reverses": e["reverses_entry_id"]} if e["reverses_entry_id"] else {}),
                        }
                        for e in entries
                    ],
                }
            )
        )

    def _tool_list_balances(self) -> ToolOutcome:
        owing = [c for c in self.db.list_customers() if c["balance"] > 0]
        if not owing:
            return ToolOutcome("Nobody owes the shop anything right now.")
        rows = []
        for c in owing:
            last = c["last_payment_at"]
            days = (self.now - parse_iso(last)).days if last else None
            rows.append(
                {
                    "customer_id": c["id"],
                    "customer": self._display(c),
                    "balance": c["balance"],
                    "days_since_last_payment": days,
                }
            )
        total = sum(c["balance"] for c in owing)
        return ToolOutcome(json.dumps({"customers": rows, "total_owed": total}))

    def _tool_reverse_entry(self, entry_id: str, reason: str) -> ToolOutcome:
        entry = self.db.get_entry(entry_id.strip().upper())
        balance = self.db.balance(entry["customer_id"]) if entry else 0
        decision = check_reversal(
            entry, already_reversed=bool(entry) and self.db.is_reversed(entry["id"]), balance=balance
        )
        if not decision.allowed:
            return ToolOutcome(f"NOT REVERSED: {decision.message}")
        status = "pending" if entry["amount"] > self.settings.confirm_above else "confirmed"
        reversal_id = self.db.create_entry(
            customer_id=entry["customer_id"],
            kind="reversal",
            amount=entry["amount"],
            delta=-entry["delta"],
            note=f"Correction of {entry['id']}: {reason.strip()[:150]}",
            status=status,
            source_text=self.source_text[:500],
            conversation_id=self.conversation_id,
            reverses_entry_id=entry["id"],
        )
        self.entry_ids.append(reversal_id)
        if status == "pending":
            self.pending_entry_ids.append(reversal_id)
            return ToolOutcome(
                f"Correction {reversal_id} for {entry['id']} saved as PENDING (above "
                f"{rupees(self.settings.confirm_above)}); the shopkeeper must Confirm it. "
                f"Balance stays {rupees(balance)} for now."
            )
        return ToolOutcome(
            f"Entry {entry['id']} ({entry['kind']} {rupees(entry['amount'])}) reversed by {reversal_id}. "
            f"New balance: {rupees(balance - entry['delta'])}."
        )

    def _tool_prepare_reminder(self, customer_id: str) -> ToolOutcome:
        customer = self._customer(customer_id)
        balance = self.db.balance(customer["id"])
        decision = check_reminder(
            balance=balance,
            last_reminder=self.db.last_reminder(customer["id"]),
            now=self.now,
            cooldown_days=self.settings.reminder_cooldown_days,
        )
        if not decision.allowed:
            return ToolOutcome(f"No reminder prepared: {decision.message}")
        text = reminder_text(shop_name=self.settings.shop_name, customer_name=customer["name"], balance=balance)
        self.db.create_reminder(customer["id"], balance, text)
        link = whatsapp_link(customer["phone"], text)
        self.reminders.append(Reminder(customer["id"], self._display(customer), text, link))
        where = "with a WhatsApp button" if link else "(no phone number saved, so the shopkeeper copies it)"
        return ToolOutcome(
            f"Reminder for {self._display(customer)} ({rupees(balance)}) is shown to the shopkeeper {where}. "
            "It is not sent until they press send. Do not repeat the message text in your reply."
        )
