# 8. Roadmap

## Phases

| Phase | Goal | Scope | Length |
|---|---|---|---|
| 0. Prototype | Show the loop works on real photos | This MVP, your own photos, one or two crops | 1–2 weeks |
| 1. Guide + eval set | Know how good it is before any farmer sees it | Expert-written guide for 2–3 crops in one region; 300+ labelled field photos; eval runner | 4–8 weeks |
| 2. Closed pilot | Learn from real farmers with experts reviewing **every** case | WhatsApp, one partner, one district, one season; experts see all cases, not just escalations | One season |
| 3. Expert-gated launch | Experts review only what the rules send them | Confidence gating as designed; response-time targets; outbreak templates | 2–3 months |
| 4. Scale | More crops, regions, languages, partners | Guide editor tools, multi-tenant, voice notes in regional languages, partner dashboards | Ongoing |

The order matters: **the eval set comes before the pilot**. Without it, you can't tell whether a prompt or model change made advice safer or more dangerous.

## What to cut

| Tempting | Cut it because |
|---|---|
| "Diagnose anything" | A closed list with "unknown" is safer and measurable. Add crops when experts have written them |
| Product recommendations with brands and doses | Liability, conflicts of interest, local rules. Generic active ingredients plus "follow the label" |
| Your own image classifier on day one | Public lab-style datasets often don't match field photos. Collect your own labelled photos first |
| Yield prediction, market prices, loans | Different products. Do one thing well |
| A native app | Farmers are on WhatsApp already |
| Automatic outbreak alerts to farmers | Only after experts have confirmed cases; a false alarm sends a district spraying |

## Milestones and exit criteria

| Milestone | Exit criteria |
|---|---|
| Prototype done | Works end to end with real photos; tests pass offline |
| Eval set ready | ≥ 300 field photos labelled by two experts; agreement between the experts measured |
| Ready for pilot | Unsafe-advice rate on the eval set reviewed and accepted by an agronomist; "high" confidence right ≥ 95% of the time; bad photos get a re-take request |
| Pilot done | Expert agreement on sampled live cases at or above the eval number; median expert response time within target; farmers came back |
| Expert-gated launch | Escalation rate and cost per case within budget, without a drop in safety metrics |

## Build it yourself

A four-week plan for a final year project or portfolio. Keep the MVP's split: **the model sees, the code advises.**

### Week 1: Photos and the guide, no AI

- FastAPI app with a photo upload endpoint: check format, refuse broken files, rotate, strip EXIF, resize, store
- Write a small guide for **one crop** with 4–5 problems (signs, look-alikes, first steps, treatment, flags). If you can, ask a teacher from an agriculture university to review it
- A page that uploads a photo and shows it back, cleaned
- Tests: GPS is removed, sizes are capped, non-images are refused

### Week 2: The agent

- Agent loop with photos as image blocks, `get_crop_guide` and `record_diagnosis`
- `decide()` as a pure function, with a test for every rule
- Advice card on the page
- Try 20 of your own photos; write down every mistake

### Week 3: Safety and the expert

- Confidence gating, `refer_always`, the dose filter on replies
- Expert queue page and review endpoint; the answer flows back into the chat
- Photo references in stored history so follow-ups replay the same bytes
- Tests for the expert flow and for "no photo means low confidence"

### Week 4: Evals and deploy

- Collect 50–100 labelled photos (your own, or a dataset whose license allows it; record the license)
- Eval runner: accuracy per problem, accuracy per confidence level, unsafe-advice rate
- Try two image sizes and two models; write up the trade-off
- Deploy to a small VPS behind a login; write the README with your results

### Extensions (to make it a strong final year project)

1. **Urdu voice notes**: speech-to-text, and measure how much the spoken context improves diagnosis
2. **Photo quality pre-check** in code (blur and brightness), with a re-take message before any model call
3. **Second opinion**: a small classifier trained on your labelled field photos, shown to experts next to the model's answer, and an analysis of when the two disagree
4. **District outbreak dashboard** from expert-confirmed cases, with small counts hidden
5. **WhatsApp channel** with message grouping and approved templates for late expert answers
6. **Calibration study**: plot accuracy against reported confidence and tune `KISAN_CHEMICAL_MIN_CONFIDENCE` from data
7. **Regional languages** (Punjabi, Sindhi, Saraiki, Pashto) for replies and voice
