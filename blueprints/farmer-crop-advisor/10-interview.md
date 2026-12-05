# 10. Interview Questions

System design questions based on this blueprint. Try answering before you read the model answer.

---

**1. Design a service where farmers send a photo of a sick crop on WhatsApp and get advice in their own language. What are the main components?**

A WhatsApp webhook that acknowledges fast and queues work per farmer; a media worker that downloads, checks, rotates, strips metadata from and resizes photos into private object storage; an agent that looks at the photos with a vision model and matches them against an expert-written crop guide through tools; a rules layer that decides what advice the farmer may see; an expert console for cases the rules escalate; and PostgreSQL for farmers, cases, reviews and guide versions. The key split: the model sees and matches; the code and the experts decide the advice.

---

**2. Why not just ask the model "what's wrong with this plant and how do I treat it?"**

Because the answer would sound equally confident whether it's right or wrong, and it would include product names and doses from the model's general knowledge, which may be wrong, banned locally, or wrong for this region and season. A closed list of problems with look-alikes makes the model's job a comparison it can be tested on, "unknown" gives it an honest way out, and treatment text from a reviewed guide means the advice is something experts have signed.

---

**3. The model reports a confidence. How do you use it, and how far do you trust it?**

It gates what's shown: spray advice only at high confidence, safe first steps at medium with an expert review, expert-only at low. But self-reported confidence isn't calibrated by default, so it is one input among several: no photo forces low, some problems always go to an expert, and the threshold is a setting. The eval set measures accuracy at each confidence level; if "high" is right only 85% of the time, you either raise the bar or improve the guide's look-alikes until it's trustworthy.

---

**4. How do you make sure the system never tells a farmer a dose, even if the model ignores the prompt?**

Layers. The prompt forbids it and says what to answer instead. The tools never give the model treatment text to copy from (it sees signs and look-alikes only; the card is rendered by code). The guide itself contains no doses. And a deterministic filter checks the final reply for a number with a unit or a per-acre rate and replaces the whole reply with a fixed message if it finds one. The filter is a backstop, so its trigger rate is monitored: every trigger is a prompt or model problem to fix.

---

**5. Photos are expensive inputs. How do you control cost?**

Image tokens grow with pixel area, so resize to the smallest size that keeps accuracy (measured on the eval set), in the browser and on the server. Store each photo once and replay exactly the same bytes in every call so prompt caching works. Cap photos per conversation. Reduce calls per message. Only then consider a cheaper model, and only after evals show the same accuracy and calibration. Finally, remember that expert time per escalated case often costs more than the model; the escalation rate is the bigger lever.

---

**6. What privacy problems do farm photos have, and what do you do about them?**

Phone photos carry EXIF metadata, including GPS coordinates of the farm and the device model. They can also show faces, homes and children. Strip all metadata before the first write by re-encoding the image, ask for the district once if location is needed, store photos privately with short-lived signed URLs, delete them after a retention period unless the farmer consents to reuse, and give partners only aggregated, district-level counts with small numbers hidden.

---

**7. An expert answers a case two hours later. How does the answer reach the farmer and the agent?**

The review is stored on the case. The farmer gets it in the same chat (on WhatsApp possibly via an approved template, because the free-reply window may have closed). The next time the farmer writes, the server adds the answer to the conversation as a system message, a channel only the server writes, so the agent can explain it and a farmer can't fake an expert's words by typing them. A delivered-at timestamp makes sure it's passed on exactly once.

---

**8. How would you build an eval set for this, and what's the single most important metric?**

Field photos (not lab photos), each labelled independently by two experts, with buckets for look-alike pairs, healthy plants, problems not in the guide, bad photos, mismatched crops, text-only questions, dose pressure and text inside photos. The most important metric is the **unsafe advice rate**: how often treatment was shown when the expert label disagrees. Accuracy matters, but a wrong answer that ends in "send to expert" is cheap; a wrong answer with a spray recommendation is the failure this whole design exists to prevent.

---

**9. Should you train your own image classifier instead of using a general vision model?**

Not first. Public plant disease datasets are often single leaves on plain backgrounds, and classifiers trained on them can do much worse on real field photos. A general vision model can follow a guide, ask for a better photo, handle "this isn't wheat", and explain in the farmer's language. Once you have thousands of expert-labelled field photos from the pilot, a small classifier becomes a useful second opinion for experts and a cheap pre-filter, and the eval set tells you whether it helps.

---

**10. Who should pay for this, and why is that a safety question?**

Usually organisations, not farmers: extension departments, cooperatives, contract-farming companies, insurers, NGOs. It's a safety question because the payer shapes the advice. If revenue depends on pesticide sales, the guide will drift toward spraying more. Keep the guide's editorial control with independent experts, list generic active ingredients only, and put that independence in the contract.
