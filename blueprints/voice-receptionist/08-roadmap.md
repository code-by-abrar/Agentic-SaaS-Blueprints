# 8. Roadmap

## Phases

| Phase | Goal | Scope | Rough time (solo) |
|---|---|---|---|
| 0. MVP (in `mvp/`) | Prove that an AI receptionist can book into a real schedule without wrong bookings | Browser call (hold to talk or type), CPU speech-to-text, Claude tool loop, booking rules in code, read-back rule, reply checks, front desk tab | 2–3 weeks |
| 1. Pilot with one business | One real workshop uses the browser widget on its website every day | Login for the front desk, PostgreSQL, an admin page for the business file, SMS or WhatsApp confirmations, staff booking and cancelling by hand, retention jobs | 4–6 weeks |
| 2. Phone line | Callers dial the business's number | Telephony provider or SIP trunk, voice gateway, streaming speech-to-text and text-to-speech, barge-in, per-sentence reply checks, forwarding to a person on failure | 6–8 weeks |
| 3. Real schedules | Businesses whose capacity is people, not bays | Staff as resources with their own hours and services, several locations, reminders the day before, calendar sync, deposits by payment link after the call | 4–6 weeks |
| 4. Insights and repeat callers | Owners see what the receptionist is worth | Answered vs missed calls, bookings and callbacks per day, busy hours; recognising returning callers by number (with consent); WhatsApp voice notes | 2–3 weeks |

## What to cut

When time is short, cut in this order, and keep the booking rules and the checks to the end:

| Cut first | Why it can wait |
|---|---|
| Analytics | The call log and the day sheet answer most questions at first |
| Calendar sync | The front desk screen is the schedule for a small business |
| Staff as resources | Bays as capacity covers workshops, car washes and many salons |
| WhatsApp voice notes | A second channel with its own audio formats; phone calls come first |
| Barge-in | Turn taking without interruptions works, and is far simpler. Add it once replies are already short |
| Languages beyond Urdu and English | Each language needs its own eval set and voice |

**Never cut:** the read-back rule, the capacity check inside a transaction, the price check, the AI disclosure in the greeting, and forwarding to a person when the phone service fails. They are what makes the receptionist safe to put in front of customers, and each is small to build.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | 20 scripted calls pass (bookings, cancellations, questions, callbacks, in three languages); no booking ever happens without a later "yes"; two calls holding the last bay at the same moment never produce two bookings; tests pass offline |
| Pilot | Two weeks with a real business: every booking in the weekly transcript sample matches what the caller confirmed; no invented price spoken; callbacks handled the same day |
| Phone line | First audio within about 1.5 seconds of the caller stopping, on most turns; the caller can interrupt; a stopped service forwards calls to the business within seconds |
| Real schedules | A salon with four staff, each with different hours and services, is booked correctly in the eval set, including "with Sana, not anyone else" |
| Insights | The owner can see last week's answered calls, bookings and callbacks, and the cost per booking |

## Build it yourself

A four-week plan for building your own version, for example as a final year project. Each week ends with something you can demo.

### Week 1: Business rules and free slots

- Write a business file: services with durations and prices, opening hours with a break, closed dates, bays, notice time, booking window.
- Compute free start times for a service on a day, in code. Count capacity as bookings running at the same moment (`max_overlap`), not bookings starting at the same time.
- Use the IANA time zone database for every date and time; compute weekday names in code.
- Unit tests: the Friday prayer break, a 2-hour service that doesn't fit before closing, a full day, a closed day, "too soon" for today.
- **Demo:** print tomorrow's free times for each service, then fill the bays and print them again.

### Week 2: Tools and the read-back rule

- SQLite tables for calls, holds, bookings and callbacks. Holds count against capacity until they expire.
- Write the tools as plain functions: `find_slots`, `hold_slot`, `confirm_booking`, `find_booking`, `cancel_booking`, `request_callback`, `end_call`. Return JSON with `ok`, and an error code and a message on refusal.
- Check capacity again inside a write transaction when holding.
- Enforce the rules: confirm only in a later caller turn than the hold; cancel only after a look-up in an earlier turn; look-ups need the matching phone number.
- **Demo:** a test script that holds and confirms in the same turn (refused), then in the next turn (booked). Then two threads holding the last bay at once: one wins.

### Week 3: The agent loop

- Call Claude with the tools (`strict: true`) and a system prompt with the business facts. Loop while the response asks for tools; send all tool results back in one user message.
- Keep the history append-only, thinking blocks included. Put code-to-model notes in `role: "system"` messages.
- Lay out the request for prompt caching; check `cache_read_input_tokens` on every request.
- Add the reply checks: prices not on the list, replies too long to listen to, empty replies.
- **Demo:** book by typing, in Roman Urdu. Show the cache reads growing turn by turn, and a reply with an invented discount being sent back.

### Week 4: Voice, front desk and evals

- Hold-to-talk in the browser (`MediaRecorder`), faster-whisper on the server with the business name as a spelling hint, `speechSynthesis` for the reply.
- A front desk page: today's bookings, callbacks with a "done" button, the call log with transcripts and cost per call.
- Build 20 scripted calls with expected database outcomes and run them on the real model; record booking accuracy, refused tool calls and cost per call.
- Deploy with Docker on one server.
- **Demo:** book by voice in Urdu, then show the booking on the front desk and your eval results before and after one prompt change.

### Extensions (to make it a strong final year project)

1. **A real phone number:** connect a telephony provider, stream the audio over a WebSocket, and measure the time from the end of the caller's speech to the first audio, step by step.
2. **Barge-in and streaming:** stream the reply sentence by sentence into text-to-speech, run the price check per sentence, and stop playback when the caller starts talking.
3. **Model and effort study:** run the same scripted calls on Opus 5.5, Sonnet 5.5 and Haiku 5.5 at `low` and `medium`. Compare booking accuracy, refused tool calls, latency and cost per call, and recommend one per plan.
4. **Urdu speech evaluation:** record phone numbers, names and times in Urdu and Roman Urdu; compare Whisper model sizes on digit accuracy and word error rate.
5. **Simulated callers:** let a cheap model play callers with goal cards ("move my Friday booking to Saturday, you don't remember the code"), and score the results from the database.
6. **Load test:** 100 simulated calls asking for the same few slots at once. Prove there is never a double booking, and measure how long holds wait for the lock.
