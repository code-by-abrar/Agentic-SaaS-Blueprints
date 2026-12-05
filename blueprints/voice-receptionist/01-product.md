# 1. Product

## Who uses it

| User | What they need | What the product gives them |
|---|---|---|
| Owner of a small service business (car workshop, salon, tutor, repair shop) | Fewer missed calls without hiring a full-time receptionist | Every call answered, bookings made into the real schedule, the rest turned into callbacks |
| Front-desk staff | Fewer interruptions, and a clear list of who to call back | A day sheet of bookings and a callback list with the reason in one sentence |
| Caller (a customer) | A quick answer and a booking, in their own language | Urdu, English or a mix; the details read back before anything is booked; a short code to quote later |
| Mechanic or service staff (full product) | To know what's coming in today | The day sheet per bay, with car model and service |
| Business admin (full product) | Control over hours, prices, rules and data | Edit services, hours, holidays and policies; set retention; see call recordings only if the business chose to keep them |

## Core features

### For callers

- **Answered at any hour.** The phone is picked up on the first ring, including during prayer breaks, lunch and after closing.
- **Ask about services, prices, hours and policies.** Answers come only from the business's own facts. A price that isn't on the list is never spoken.
- **Book a service.** The receptionist asks for the service and day, offers a few free times, takes name, phone number and car, reads it all back, and books only after the caller says yes.
- **Check, move or cancel a booking** with the booking code and phone number. Moving is cancel plus a new booking, each read back first.
- **Ask for a person.** Complaints, parts prices, a car already in the workshop: the receptionist takes a message and someone calls back.
- **Speak naturally.** Urdu, English, Roman Urdu or all three in one sentence. Phone numbers in any format ("zero three double zero…", "+92 300…").

### For the business

- **Front desk screen:** today's bookings by time, upcoming days, and open callbacks with a "done" button.
- **Call log:** every call with its transcript, the tools the receptionist used, what each turn cost and how long it took.
- **Business file:** services, durations, prices, opening hours with breaks, closed dates, number of bays, notice time, booking window and policies. Change the file, and the receptionist changes with it.
- **Full product:** confirmation SMS or WhatsApp message after each booking, reminders the day before, a phone number per location, staff app, analytics (answered calls, bookings, callbacks, missed revenue).

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Caller | book an oil change for tomorrow morning in my own language | I don't have to wait until the workshop is free to pick up |
| Caller | hear my booking read back before it is confirmed | a misheard time or number gets fixed before it becomes a booking |
| Caller | cancel with my code and phone number | nobody else can cancel my booking by guessing a code |
| Caller | be told honestly that parts prices need a mechanic | I'm not promised a price that changes when I arrive |
| Owner | have the receptionist refuse to double-book | three bays never get four cars |
| Owner | change prices in one file | the receptionist never quotes last month's price |
| Front desk | see callbacks with a one-sentence reason | I know who to call first and what about |
| Owner | see the cost of each call | I know what the AI costs me per booking |

## MVP vs full product

| Area | MVP (in `mvp/`) | Full product |
|---|---|---|
| Channel | Browser: hold-to-talk or typing | Phone number (SIP trunk or telephony provider), WhatsApp voice notes, browser widget |
| Speech-to-text | faster-whisper on CPU, one clip per turn | Streaming speech-to-text with end-of-speech detection |
| Voice | The browser's built-in text-to-speech | Streaming text-to-speech with natural Urdu and English voices |
| Turn taking | Push to talk; the voice stops when the caller presses the button | Full duplex: the caller can interrupt at any time (barge-in) |
| Bookings | One business file, bays as capacity | Staff and equipment as resources, per-staff hours, multiple locations, deposits |
| Confirmations | The code is read out and shown on screen | SMS or WhatsApp confirmation and reminders |
| Front desk | Day sheet, callbacks, call log | Staff app, calendar sync (Google Calendar), analytics, roles |
| Accounts | None (local only) | Businesses, staff logins, billing, audit log |

## Out of scope, by design

| Not included | Why |
|---|---|
| Taking payments on the call | Reading card numbers to an AI over a phone line is a security and compliance problem of its own. Payment happens at the workshop, or by a link sent after the call |
| Medical, legal or emergency calls | A clinic receptionist handles patient information and urgent symptoms; that needs its own design (see the Clinic Assistant blueprint). An emergency needs a human or emergency services, not a booking bot |
| Outbound sales calls | Cold-calling people with an AI voice is unwelcome, and in many countries regulated. This product answers calls; it doesn't make marketing calls |
| Diagnosing car problems | "Is it the gearbox?" over the phone leads to wrong promises. The receptionist books an inspection or a callback |
| Negotiating prices and discounts | Prices come from the business file only. A discount is a decision for a person |
| Pretending to be human | The greeting always says it is an AI. Many callers prefer knowing, and some laws require it |

## Market and positioning

- **Who pays:** small service businesses with more calls than staff. Workshops, salons, tutors, labs, repair shops, small hotels. In Pakistan, many of them take bookings on a personal mobile phone today.
- **Alternatives:** a human receptionist (the gold standard, but a full salary), a call centre answering service, voicemail (most callers hang up), a WhatsApp booking link (works for some customers, not for those who just call), and AI voice agent platforms, which are powerful but generic and priced for larger companies.
- **Where this design wins:** booking rules that can't be talked around, prices that can't be invented, mixed Urdu and English, and a front-desk screen built for one small team.
- **Where it doesn't:** large businesses with complex scheduling systems, or anyone who needs the call to be indistinguishable from a person.

## Monetization

| Plan | For | Includes |
|---|---|---|
| Starter | One location, low call volume | A monthly quota of calls, browser widget and one phone number, day sheet and callbacks |
| Business | Busy locations | A larger quota, SMS/WhatsApp confirmations, reminders, calendar sync, call recordings (opt-in) |
| Per-call price above the quota | Seasonal peaks | Charged per answered call |

Set plan prices only after measuring your own cost per call ([07-cost.md](07-cost.md)): on the most capable model, a busy workshop can cost more in tokens than a small-business plan brings in. Telephony is charged per minute by the provider, on top of the model cost.

## Success metrics

| Metric | Target to aim for | How to measure |
|---|---|---|
| Calls answered | 100% (none missed) | Calls received vs answered, from the phone provider |
| Booking accuracy | Every booking matches what the caller confirmed | Weekly sample: replay transcripts and compare to bookings; complaints about wrong bookings |
| Double bookings | Zero | A database check: bookings overlapping beyond bay count |
| Invented prices spoken | Zero | Reply-check logs plus a weekly transcript sample |
| Calls resolved without a person | Rising over time | Calls that ended with a booking, cancellation or answer, not a callback |
| Reply latency | Under ~1.5 seconds to first audio (full product) | Per-turn timings: speech-to-text, model, first audio |
| Callbacks handled the same day | Over 90% | Callback created vs marked done |
| Cost per call | Below the plan's margin | The cost shown per call, summed per month |
