# 8. Roadmap

## Phases

| Phase | Goal | Scope | Rough time (solo) |
|---|---|---|---|
| 0. MVP (in `mvp/`) | Prove notes with checked action items are useful | Upload audio or a transcript, CPU transcription, one notes call, checks, review, Markdown export | 1–2 weeks |
| 1. Private beta | A few real teams use it every week | Login and workspaces, PostgreSQL, object storage, a job queue, email recap, per-meeting access, retention settings | 4–6 weeks |
| 2. Integrations | Fit into how teams already work | Calendar connection (attendees and dates filled in automatically), platform transcript import, task tracker sync for accepted items, "my action items" across meetings | 4–6 weeks |
| 3. Meeting bot and speakers | Hands-free online meetings with names | A bot that joins calls and announces itself, per-participant audio or diarization, speaker-to-person mapping | 6–8 weeks |
| 4. Memory across meetings | Answers, not just notes | Search, questions across meetings with citations, follow-up drafts, recurring-task tracking | 4–6 weeks |

## What to cut

When time is short, cut in this order, and keep the checks and the review step to the end:

| Cut first | Why it can wait |
|---|---|
| Meeting bot | Uploads and platform transcripts cover most needs at first; a bot is a large, fragile integration |
| Speaker diarization | The attendee list plus names spoken aloud is good enough to start |
| PDF and DOCX exports | Markdown and email cover it |
| Question answering across meetings | Needs a search index and its own evals |
| Mobile recording app | People can record with the phone's own app and upload |

**Never cut:** consent at upload, audio deletion, the quote and owner checks, and human review before sharing. They are what makes the notes trustworthy, and they cost little to build.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | A sample transcript and a real 30-minute recording both produce notes; every action item links to the right segment; tests pass offline |
| Beta ready | Login, access per meeting, retention job, eval set of 30+ meetings with precision over 70% and recall over 80% for action items |
| Integrations | A meeting on the calendar gets its date and attendees filled in automatically; accepted items show up in the task tracker within a minute |
| Bot | The bot joins, announces itself, leaves when asked, and names speakers correctly in 90% of segments on the eval set |
| Memory | Answers to "when did we decide…" link to the right meeting and segment in 9 of 10 eval questions |

## Build it yourself

A four-week plan for building your own version, for example as a final year project. Each week ends with something you can demo.

### Week 1: Transcripts and segments

- Set up FastAPI, SQLite (or PostgreSQL) and a simple upload page.
- Parse `.vtt`, `.srt` and plain-text transcripts into segments with IDs, times and speakers. Merge tiny cues from the same speaker.
- Add faster-whisper for audio. Run it in a background thread and show progress.
- Write unit tests for the parsers with real exported files (Teams and Zoom write different formats).
- **Demo:** upload a recording, watch it turn into a numbered transcript.

### Week 2: Notes with structured output

- Write the notes prompt and a JSON schema for summary, topics, decisions, action items and open questions.
- Call Claude with structured output and streaming. Validate the result with Pydantic.
- Handle every stop reason: refusal, cut-off output, invalid JSON.
- Record tokens and cost per meeting.
- **Demo:** the same transcript now shows a summary and a list of action items.

### Week 3: Checks and review

- Check each quote against its cited segments (ignore case and punctuation; allow an ellipsis; look at neighbouring segments).
- Restrict owners to attendees and speakers; resolve and validate due dates against the meeting date.
- Build the review screen: accept, edit, reject, add. Keep the AI's original next to every edit.
- Retry failed jobs from the last finished step.
- **Demo:** a transcript with a planted fake task and an unknown owner; show both flagged.

### Week 4: Export, privacy and evals

- Markdown export of the minutes (only accepted items as action items).
- Consent checkbox, audio deletion after transcription, delete-meeting.
- Build a small eval set: 10 meetings with hand-written "gold" action items. Measure precision, recall and owner accuracy.
- Deploy with Docker on one server.
- **Demo:** the full flow on a real meeting, plus your eval numbers before and after one prompt change.

### Extensions (to make it a strong final year project)

1. **Speaker diarization:** add a diarization model, let the user map "Speaker 1" to a name once, and measure how much owner accuracy improves.
2. **Urdu evaluation:** build a test set of Urdu and Roman Urdu meetings, compare Whisper model sizes (word error rate and speed), and compare note quality across Claude models.
3. **Ask across meetings:** index segments for search, then answer questions with citations to meetings and segments. Evaluate with a set of questions with known answers.
4. **Task tracker sync:** push accepted items to a task tracker through its API, and pull "done" status back so the next meeting's notes can say what is still open.
5. **Long-meeting splitting:** split transcripts over two hours by topic, write notes per part in parallel, merge them, and show on your eval set whether recall improves.
6. **Live notes:** stream audio during the meeting, transcribe in chunks, and update a draft of the notes every few minutes.
