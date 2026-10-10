# Conversa: startup brief for analysis

_Written 2026-10-06. Covers what Conversa is, what is already built, the plan,
the market as currently understood, and open questions. Sections marked
**[verify]** are estimates or recalled figures that need checking against
current sources; everything else is measured or factual about the product._

---

## 1. One-line summary

Conversa builds AI voice receptionists for clinics. An AI agent answers the
clinic's phone 24/7 in natural speech, books, reschedules and cancels
appointments, takes prescription-refill requests, answers FAQs (timings, fees,
location, insurance), and hands off to staff when needed. Every call is logged
with a transcript, outcome and stage codes for the clinic to review.

Business model for now: **done-for-you service.** Conversa builds and runs a
custom agent for each clinic. There is no self-serve platform for customers.
Pricing is custom, set after a demo call, with no public price list.

---

## 2. The problem

- Clinics miss a large share of inbound calls: at lunch, after hours, on Sundays,
  during rush hours, and when the receptionist is with a walk-in patient. A
  missed call often means a lost booking, because the patient calls the next
  clinic. **[verify: published missed-call rates for clinics/dental offices]**
- Front-desk staff spend much of the day on repetitive calls (timings, "is the
  doctor in today", booking and rescheduling) instead of patients in front of them.
- In India, receptionist turnover is high, phone etiquette is inconsistent, and
  patients call in Hindi, English, Hinglish and regional languages.
- In the US, front-desk labour is expensive ($35–45k/yr per receptionist
  **[verify]**). Hold times and voicemail drive patients away, and no-shows cost
  practices money.

---

## 3. Target customers

**Beachhead: India, private clinics with high call volume**, sold in person:
- dental clinics and chains
- diagnostic labs (home sample-collection bookings)
- IVF/fertility
- dermatology/cosmetic
- physiotherapy
- pediatrics
- multi-specialty polyclinics

The buyer is usually the doctor-owner or practice manager, and decisions take
days, not months.

**Expansion: the US**, with Indian case studies in hand:
- dental, med-spa/aesthetics, and primary or urgent care;
- sold as after-hours and overflow answering first, so it doesn't threaten
  front-desk jobs;
- requires HIPAA compliance: BAAs with Conversa and every model vendor.

---

## 4. What exists today (built and working)

### 4.1 The voice agent ("Ava")
A real-time voice pipeline. The caller speaks, and the agent understands,
decides, acts in the clinic's systems and speaks back. It works in the browser
(WebRTC demo on the website) and is architected for phone lines (Twilio /
Plivo / Telnyx / Exotel via the Pipecat runner); a phone number is not yet connected.

| Layer | Current choice (free tier) | Alternatives already wired in |
|---|---|---|
| Speech-to-text (STT) | Deepgram Flux (streaming STT with built-in end-of-turn detection) | Sarvam Saaras (Indian languages), Deepgram Nova-3 Medical |
| Language model (LLM) | gpt-oss-120b (open model) via Ollama Cloud free tier | Groq (paid, faster), Claude Haiku 4.5 / Sonnet, GPT-4.1, Gemini |
| Text-to-speech (TTS) | Sarvam Bulbul v3, Indian-English voice | Deepgram Flux/Aura, Cartesia Sonic, ElevenLabs, Inworld |
| Framework | Pipecat 1.12 (open-source voice-agent framework), Python | |
| Database | PostgreSQL on Neon (moving to MongoDB Atlas, Mumbai) | |
| Website and dashboard | Next.js 16, Tailwind | |

Every model is a swappable cloud API, chosen per clinic, with no code changes.

**What the agent can do (tools it calls):**
- **Identity:**
  - Verify the patient by date of birth plus name or registered mobile number.
  - Register new patients.
- **Scheduling:**
  - Check availability, offering two options at a time.
  - Book, reschedule and cancel.
- **Requests and handoffs:**
  - Request a prescription refill (sent to the provider, never promised).
  - Hand off to human staff as a callback request, with an urgency flag.
  - End the call politely.
- **Clinic information:** answers FAQs only from the clinic's configured facts:
  hours, address, parking, insurance and new-patient notes.

**Safety rails enforced in code, not just in the prompt:**
- **Identity and records:**
  - Nothing patient-specific is read or changed before identity is verified.
  - The agent can only verify names or numbers the caller actually said; it can't invent identities.
  - Registration is idempotent: no duplicate patient charts.
- **Booking:**
  - It can only book a slot it actually offered on this call, and only after the caller picks that slot in their own words (a consent guard).
  - The database makes double-booking a doctor's slot impossible, even with simultaneous calls.
  - Cancelling requires the caller to have asked to cancel.
- **Conversation:**
  - Emergency script: tells the caller to call 911/112 (or a crisis line), and flags it urgent.
  - No medical advice, diagnosis or dosage talk.
  - Replies are capped at one question and about 35 words, so it never monologues.
  - Leaked tool-call text or junk is never spoken.
  - Background noise and filler sounds are ignored.
- **Data exposure:** the browser only learns which tool ran, never patient data.

**Measured performance (2026-10-06, free tier, laptop in India):**
- Median response time (end of caller speech to agent voice), measured by the
  pipeline: about 2.6–2.8 s. Breakdown:
  - STT end-of-turn: about 0.9 s;
  - LLM first token: about 1.5 s;
  - TTS first audio: about 0.3–0.5 s.

  Paid fast LLMs (Groq, Claude Haiku) are expected to bring this to about
  1.2–1.6 s **[verify by test]**. Best-in-class products advertise under 1 s.
- Speech-recognition accuracy on Indian-accented English test clips: about
  11–12% word error rate. Uncommon Indian names are the weak spot, so the agent
  verifies identity by mobile number plus date of birth instead of spelling.
- A real 66-second booking call used:
  - 66 s of STT audio;
  - 441 TTS characters;
  - about 16,400 LLM prompt tokens, about 12,500 of them cached;
  - about 250 LLM output tokens.

  These figures are the basis for unit economics (section 7).

### 4.2 Call reports
One record per call:
- channel and caller number, and the matched patient;
- outcome (booked, rescheduled, cancelled, refill, transferred, info or abandoned);
- stage codes in order (connected, verified, slots_offered, booked, ended_by_agent and so on);
- full timestamped transcript, actions taken, and per-stage latency;
- token and character usage, estimated cost, and which models served the call.

### 4.3 Website
- Landing page with: hero, problem, how it works, capabilities, safety, technology,
  ROI calculator, call replay, FAQ, and a "book a demo" form.
- **Live in-browser demo:** visitors talk to the agent by voice right on the page.
- Demo requests are stored, and notification and confirmation emails go out via
  Gmail SMTP.
- Pricing section: being replaced with "custom pricing after a demo".

### 4.4 Engineering status
- 32 automated tests, plus a 22-check live smoke test that includes a real voice
  call end to end.
- Code in a private GitHub repo.
- Built by a solo/very small team **[founder to fill in: team, background, location]**.

---

## 5. What is being built next

1. **Conversa Studio** (internal agent builder, inspired by Gnani's Inya). Each
   new clinic becomes configuration, not code:
   - templates (clinic front desk, India/US);
   - clinic facts: doctors, timings and visit types;
   - choice of STT, LLM and TTS per agent, with cost and latency shown;
   - voice, language, greeting, prompt add-ons, interruption and turn-taking
     settings, and which tools are enabled;
   - phone-number mapping;
   - versioned configs, a test-call button, and per-agent call logs.

   It is used by the Conversa team to serve many clinics fast. A self-serve
   version may follow later, for agencies.
2. **Multi-tenant client portal** with role-based access:
   - platform admin (Conversa);
   - clinic admin: sees their calls and bookings, edits hours, doctors and greeting;
   - clinic staff: view only.
3. **Integrations a live pilot needs:**
   - Indian phone numbers (Exotel/Plivo);
   - Google Calendar sync;
   - WhatsApp booking confirmations and reminders to patients and the receptionist;
   - later, Practo or clinic management software, and US EHR/PMS systems
     (Dentrix, Open Dental, athena) via FHIR or partners.
4. **Languages:** Hindi and Hinglish first (Sarvam), then regional languages.
5. **Outbound calls:** reminders, no-show recovery, recalls and follow-ups.
6. **Hosting:** a production deploy with a paid low-latency LLM.

---

## 6. Business model and pricing hypotheses

- **India:** a free 7-day pilot on overflow and after-hours calls, then a monthly
  subscription with a usage component. Market rates seen:
  - ₹2–12 per minute;
  - starter plans around ₹800–2,000/month plus usage **[verify]**;
  - hypothesis: ₹5,000–15,000/month per clinic.
- **US:** $250–1,200/month per location is the observed range for AI
  receptionists **[verify]**.
- **Setup fee** for custom agent configuration and integrations: optional.
- **Expansion revenue:** more locations, outbound campaigns, more languages,
  integrations.

---

## 7. Unit economics inputs (to be modelled)

Per call, from the measured 66-second call above, with a 3–4 minute average
call assumed for a booking **[verify with pilot data]**:

| Cost item | Basis | Estimate **[verify current prices]** |
|---|---|---|
| STT (Deepgram Flux) | per audio minute | ~$0.005–0.008/min |
| LLM, paid Groq gpt-oss-120b | ~16k input tokens (mostly cacheable) + ~250 output per minute | ~$0.002–0.004/min |
| LLM, Claude Haiku 4.5 ($1 / $5 per M tokens, prompt caching) | same | ~$0.005–0.015/min |
| TTS (Sarvam Bulbul v3) | ~400–600 characters/min | **[verify]** |
| Telephony India (Exotel/Plivo) | per minute | ~₹0.4–1.0/min **[verify]** |
| Hosting | small VM, shared across clinics | ~$20–60/month |

The question to answer is gross margin per clinic at ₹5,000–15,000/month,
at 500, 1,500 and 3,000 call-minutes/month.

---

## 8. Competitive landscape (as currently understood, **[verify all]**)

**India, voice-AI platforms and agencies:**
- Gnani.ai (the Inya.ai agent platform; enterprise BFSI focus)
- Sarvam AI (Indian-language models; Samvaad agents)
- Bolna (YC-backed voice-agent platform)
- Ringg AI
- Haptik, Yellow.ai (enterprise conversational AI)
- Exotel, Ozonetel, MyOperator (telephony vendors adding voice bots)

**India, clinic-focused:**
- Tatkal Doctor (reported 400+ clinics)
- ConnectAI (connectai.care)
- caller.digital
- Practo's clinic software (adjacent: owns many clinics' booking flows)

**US, healthcare voice AI (well-funded and crowded):**
- Assort Health (reported ~$102M raised)
- Hello Patient (reported $22.5M)
- Hippocratic AI (clinical and nursing agents)
- Hyro, Syllable, Notable, Luma Health
- Weave (dental communications)
- Arini and many dental "AI receptionist" products

**Horizontal voice-agent infrastructure** (a possible threat and a possible supplier):
- Vapi, Retell AI, Bland, Synthflow
- ElevenLabs Agents, LiveKit Agents, Pipecat

**Conversa's intended edge:**
1. Healthcare-specific workflows and safety rails, not a generic bot.
2. India-first: Hinglish/Hindi, mobile-number identity, WhatsApp, and India pricing.
3. Done-for-you setup in a day, using Studio templates.
4. Transparent call reports with outcome and stage codes per call.
5. Model-agnostic, so the best or cheapest STT, LLM and TTS can be picked per
   clinic, and costs fall as models get cheaper.

---

## 9. Risks and open questions

- **Crowded market:** why would a clinic pick Conversa over Tatkal Doctor or
  ConnectAI, or a telephony vendor's bundled bot?
- **Moat:** built on third-party models and an open-source framework. Lasting
  advantage must come from distribution, workflows, integrations, data, or brand
  in a niche.
- **Speech accuracy** on Indian names, noisy clinic phone lines and code-mixed
  speech. **Latency** on cheap models.
- **India's willingness to pay**, and whether a ₹ price can cover per-minute model
  and telephony costs at a healthy margin.
- **Integrations:** clinics' bookings live in paper registers, Practo, custom
  software or WhatsApp. Without sync, value drops.
- **Compliance:**
  - India: the DPDP Act (consent, data residency expectations);
  - US: HIPAA BAAs needed with every vendor, so free tiers can't touch real US
    patient data;
  - recording-consent laws.
- **Clinical safety and liability:** wrong bookings, missed emergencies.
- **Founder bandwidth:** sales plus delivery plus engineering in a done-for-you model.
- **Platform risk:** dependence on free tiers (Ollama Cloud, Deepgram credit).

---

## 10. Go-to-market plan (current)

1. **This week:** walk into 10–20 high-volume clinics in your city. Demo live on
   a phone or laptop, using an agent configured with *their* clinic name, doctors
   and timings. Offer a free 7-day after-hours/overflow pilot with explicit success
   metrics: calls answered, bookings made, missed calls recovered.
2. **Weeks 2–6:** convert pilots to paid. Collect case studies: answered-call
   rate, bookings per week, and staff hours saved.
3. **Months 2–6:** focus on one or two specialties (dental, diagnostics, IVF).
   Build referral loops through doctor communities, dental associations,
   distributors and clinic-software vendors.
4. **Months 6+:** US niche (dental or med-spa), led with case studies and
   HIPAA-ready vendors.

---

## 11. Prompt to paste into Claude with this document

> You are a startup analyst and strategist. Using the brief above and your own
> research (cite sources and flag anything uncertain), produce an end-to-end
> analysis of Conversa as a startup, with visual charts. Cover:
>
> 1. **Market sizing:** TAM / SAM / SOM for India and the US (number of clinics by
>    specialty, call volumes, spend on reception and answering services), with a
>    chart and stated assumptions.
> 2. **Competitor research:**
>    - a feature and pricing matrix of the competitors in section 8, plus any I missed;
>    - a positioning map (axes: healthcare specialization vs. self-serve/done-for-you,
>      and price);
>    - each competitor's funding, traction and weaknesses.
> 3. **Customer analysis:** ideal customer profile by specialty, pain intensity,
>    willingness to pay, and buying process in India vs the US. Make a scoring
>    chart of which specialty to target first.
> 4. **Unit economics:**
>    - cost per minute and per call for the stacks in section 7 (check current prices);
>    - gross margin at different price points and volumes (charts);
>    - break-even number of clinics.
> 5. **Pricing strategy:** recommended packages for India and the US, with
>    sensitivity analysis.
> 6. **Financial projection:** 24-month conservative / base / aggressive scenarios
>    (clinics, MRR, burn, team).
> 7. **Probability of success:**
>    - an honest assessment, with the key assumptions that must hold;
>    - leading indicators to watch;
>    - a risk heat map (likelihood × impact) with mitigations.
> 8. **Moat and defensibility:** what could make this defensible in 2–3 years.
> 9. **Go-to-market:** a 90-day plan with weekly targets, a funnel chart (visits →
>    demos → pilots → paid), and channel comparison.
> 10. **Strategic options:** stay a clinic-focused service, become a platform
>     (Inya-like), go vertical in one specialty, or pivot. Compare them with a
>     decision matrix and give a clear recommendation.
>
> Be blunt. Where the data is uncertain, give ranges and say how to validate them
> cheaply in the next 2 weeks.
