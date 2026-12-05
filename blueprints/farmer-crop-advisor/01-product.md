# 1. Product

## Who uses it

| User | Who they are | What they need |
|---|---|---|
| **Farmer** (main user) | Small farmer, often 1–12 acres, smartphone with WhatsApp, may read slowly or not at all | "What is wrong with my crop, and what do I do today?" in simple words, quickly, without travelling |
| **Agriculture expert** | Plant protection officer, agronomist or trained field assistant employed by the service or its partner | A queue of cases with good photos and context, so they can answer many farmers a day |
| **Guide editor** | Senior agronomist | A way to write, review and date the crop guide per region and season, and to see where it's missing entries |
| **Partner organisation** (full product) | Extension department, cooperative, contract-farming company, insurer, NGO | Reach farmers at low cost, see district-level trends, prove impact |

## Core features

### Farmer

- Send a photo (or several) of the problem, with or without a message or voice note
- Get a short reply in their own language: what the problem probably is, how sure the system is, and what to do first
- See an advice card: first steps, treatment (when allowed), spray safety rules
- Get told clearly when the case has gone to an expert, and receive the expert's answer in the same chat
- Ask follow-up questions ("How many days until I spray again?", "The next field has it too")
- Be asked for a better photo with simple instructions when the photo isn't good enough

### Expert

- A queue of cases waiting for review, oldest and most urgent first
- Each case: photos, the farmer's words, crop, the model's diagnosis, its confidence and the signs it says it saw, and the card the farmer already got
- Answer in a few lines; correct the diagnosis (full product), which also becomes eval data
- See their own workload and response times (full product)

### Guide editor (full product)

- Edit guide entries with review dates and the region and season each applies to
- See the cases marked "unknown" and the most-corrected diagnoses: that is where the guide needs work

### Partner organisation (full product)

- District-level counts of confirmed problems by week, for early outbreak warnings. Aggregated only; never an individual farmer's data

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Farmer | send a photo of my wheat leaves and get an answer in my own language | I know what's wrong without going to the city |
| Farmer | be told honestly when the system isn't sure | I don't spray the wrong thing |
| Farmer | get the expert's answer in the same chat | I don't have to explain everything again |
| Farmer | be told what to do today that is safe, even before the expert answers | I don't lose days waiting |
| Expert | see what the model saw and how sure it was | I can check its reasoning in seconds and correct it |
| Expert | have unsure cases come to me automatically | I spend my time where judgement is needed |
| Guide editor | see which problems are often marked unknown | I know which guide entries to write next |
| Partner | see that leaf rust cases are rising in two districts | we can send field teams before it spreads |

## MVP vs full product

| Feature | MVP | Full product |
|---|---|---|
| Channel | Web page with photo upload | WhatsApp (photos, voice notes), web for experts |
| Languages | English text, plus the farmer's own language (for example Urdu) | Plus voice notes in Urdu and regional languages (Punjabi, Sindhi, Saraiki, Pashto) |
| Crop guide | 6 crops, 11 problems, sample text, **not expert-reviewed** | Written and signed off by experts, per region and season, versioned, with review dates |
| Diagnosis | Claude vision + tools | Same, plus evals on labelled photos before every change |
| Expert review | One open queue, no accounts | Expert accounts, assignment, response-time targets, corrections that feed evals |
| Advice rules | Confidence threshold, `refer_always`, dose filter | Same, plus per-region rules (banned products, seasons) |
| Photos | SQLite, local | Object storage, encrypted, retention limits |
| Outbreak view | — | District-level weekly counts for partners |
| Accounts, multi-tenant | — | Farmers by phone number; one tenant per partner organisation |

## Market and positioning

- **The gap is reach and trust, not technology.** Photo-based crop disease apps exist, and research on plant disease classification is old and plentiful. What's missing in many places is advice in the farmer's own language and channel, with a human expert behind it, independent of whoever sells the spray.
- **WhatsApp-first** removes the app-install barrier.
- **Honest uncertainty** is the differentiator: "I'm not sure, an expert is checking" builds more trust over a season than a confident wrong answer.

## Who pays

Most small farmers won't pay a subscription for advice. Realistic payers:

| Payer | Why they pay | Watch out for |
|---|---|---|
| Provincial agriculture / extension departments | Reach more farmers with the same staff; early outbreak data | Slow procurement; must work with their experts and guidelines |
| Contract-farming companies (sugar mills, seed, dairy, tobacco) | Healthier crops from their growers mean better supply | Advice must stay independent of what they sell |
| Cooperatives and farmer organisations | Service to members | Small budgets |
| Crop insurers | Fewer losses; photo records of crop condition | Privacy: a farmer's photos must not be used against their claim without consent |
| NGOs and development programmes | Impact on income and pesticide use | Grant cycles end; plan for after |

**Avoid** being paid per product sold, or letting a pesticide company choose which products appear in the guide. Once advice drifts toward selling more spray, farmers stop trusting it, and the safety case for the product falls apart.

## Success metrics

| Metric | Why |
|---|---|
| Expert-agreed diagnoses (sampled) | The only real measure of quality |
| Unsafe advice rate: treatment shown when the expert disagrees | Must be close to zero; the most important safety metric |
| Share of cases sent to experts | Too high: expensive and slow. Too low: check it isn't overconfident |
| Expert response time (median, 90th percentile) | Farmers can't wait a week |
| Repeat use across seasons | Trust |
| Farmer-reported outcome ("problem kam hua?") a week later | Impact, noisy but useful |
| Cost per resolved case (model + expert time) | Viability ([07-cost.md](07-cost.md)) |
