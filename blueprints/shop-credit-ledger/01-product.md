# 1. Product

## Who uses it

| User | Goal | Where they work |
|---|---|---|
| **Shopkeeper** (owner) | Record credit fast, know who owes what, get paid without awkward conversations | Behind the counter, on a low-to-mid range Android phone, mostly in WhatsApp |
| **Shop helper / family member** | Record entries when the owner is away | Same phone or their own, with fewer permissions |
| **Customer** | Know how much they owe, check it's correct | Receives a WhatsApp message; optionally opens a read-only link |
| **Distributor / wholesaler** (later) | The same problem one level up: shops buy stock on credit | Same product, different scale |

The primary user is the shopkeeper. Design every screen and message for someone serving a queue, with one hand free, and little patience for menus.

## Core features

### Shopkeeper
- Record credit and payments by text or voice note, in English or the shopkeeper's own language (for example Urdu)
- Several entries in one message ("Ahmed 200, Sana 350")
- Ask questions: "Show Ahmed's account", "Who still owes money?", "How much did we collect this week?"
- Confirm or reject large entries in one tap
- Correct a wrong entry ("the last entry was wrong") without erasing history
- Prepare reminders for one or all customers who owe, sent from their own WhatsApp
- Daily summary: new credit today, payments today, total outstanding

### Customer (full product)
- Read-only link showing their own entries and balance, in the customer's language
- "This entry is wrong" button that flags an entry for the shopkeeper

### Owner of several shops / staff (full product)
- Staff accounts that can add entries but not confirm large ones or correct entries
- Export to PDF / Excel, monthly statement per customer

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Shopkeeper | send "Bilal took 2 kg sugar, 380" | the entry is written without me opening any form |
| Shopkeeper | be asked "kaun sa Ahmed?" when I have two | money never lands on the wrong page |
| Shopkeeper | have big entries wait for my tap | a misheard "15,000" instead of "1,500" never reaches the ledger silently |
| Shopkeeper | fix a mistake and still see the original | I can explain the history to a customer who disputes it |
| Shopkeeper | send a polite reminder with the exact amount | I get paid without an awkward conversation |
| Customer | see my entries with dates | I can check the shop's numbers instead of arguing |
| Shop helper | add entries from my phone | the owner doesn't have to be in the shop |

## MVP vs full product

| Area | MVP (this repo) | Full product |
|---|---|---|
| Input | Web chat, text only | WhatsApp text and voice notes, web app |
| Customers | Fuzzy name match, add new | Plus phone numbers, photos, nicknames, merge duplicates |
| Rules | Max amount, no overpayment, duplicates, confirm above a threshold | Per-shop settings, credit limits per customer, staff permissions |
| Corrections | Reversal entries | Plus customer-raised disputes |
| Reminders | Draft + WhatsApp link, cooldown | Scheduled reminders with customer opt-in, templates per shop |
| Reports | Balances, customer history | Daily summary, aging (who hasn't paid in 30+ days), exports |
| Tenancy | One shop, no login | Many shops, phone-number login, staff roles |

## Market and positioning

- **Size:** Pakistan alone has millions of small retail shops (grocery stores, pharmacies, hardware and mobile shops). Bangladesh, India and Nepal have the same pattern. Most extend credit to regular customers.
- **Existing digital ledger apps** proved shopkeepers will move off paper when the app is free and simple. They mostly use forms and buttons.
- **Where this blueprint is different:** zero-form input in the shopkeeper's own language, voice-first, and correctness rules that make the record trustworthy in a dispute.
- **Hard parts:** very low willingness to pay, low-end devices and patchy internet, trust (it's their money and their customers' names), and informal messages with no standard spelling.

## Monetization

| Model | How it works | Watch out for |
|---|---|---|
| **Freemium** | Free ledger up to N messages a month; paid plan for voice notes, automatic reminders, staff accounts, exports | The free tier's LLM cost must be tiny (see [07-cost.md](07-cost.md)) |
| **Flat monthly fee** | Rs 300–1,000 per shop per month | Collecting small payments: JazzCash / Easypaisa, or bundle with a distributor |
| **Distributor-paid** | A wholesaler pays so all its retail shops get the app, and gets (consented) aggregate demand data | Privacy and consent must be explicit; never sell individual customer data |
| **Payments partner** | "Pay now" link in reminders through a wallet; revenue share on collected payments | Licensing and regulation; a partner, not you, should move money |

## Success metrics

| Metric | Why it matters | Target for a pilot |
|---|---|---|
| Entries recorded correctly without edits | The core promise | ≥ 98% of entries never reversed |
| Wrong-customer entries | The worst failure | 0 known cases |
| Messages per active shop per day | Real usage, not installs | ≥ 10 |
| Days to collect (time from credit to payment) | The business value for the shop | Lower than before the app |
| LLM cost per shop per month | Viability at local prices | Below 15% of what the shop pays |
