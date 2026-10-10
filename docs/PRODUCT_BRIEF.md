# Conversa: startup brief for analysis

_Written 2026-10-10. Covers what Conversa is, what is built, the plan, the market
as currently understood, and open questions. Items marked **[verify]** are
estimates or recalled figures that must be checked against current sources;
everything else is measured or factual about the product._

---

## 1. One-line summary

Conversa is a platform for building real-time voice agents. A builder picks the
speech-to-text, LLM and text-to-speech providers, writes the prompt, tunes
interruptions and turn-taking, connects their APIs as webhook tools, test-calls
the agent in the browser, and reviews every call with its transcript, latency
per stage and cost. Agents answer in the browser today and on phone numbers via
Twilio.

The product thesis: most voice agents feel broken because of **timing**
(talking over people, answering too slowly, hanging on "mm-hmm"), not because of
what they say. Conversa makes timing a first-class, visible, tunable part of
building an agent, and is honest about where each millisecond goes.

Business model for now: **custom pricing after a demo**, typically with
hands-on help building the first agent. No public price list yet.

---

## 2. The problem

- Building a good voice agent means stitching together three or more vendors
  (STT, LLM, TTS, telephony) and getting real-time behaviour right:
  end-of-turn detection, barge-in, backchannels, silence handling and latency.
  Developer frameworks (Pipecat, LiveKit Agents) make this possible but are
  code-heavy; hosted platforms make it easy but often hide the knobs that
  decide whether a call feels natural. **[verify: which platforms expose
  min-words interruption, end-of-turn mode, VAD tuning]**
- Teams can't see why a call felt slow or awkward. Per-stage latency and cost
  per call are rarely shown side by side.
- Indian-language callers (Hindi, Hinglish) are poorly served by many US-first
  platforms; Indian-language STT/TTS (Sarvam) exists but is not always offered.
  **[verify]**
- Provider choice matters for cost and quality, and the best choice changes
  every few months. Lock-in to one vendor's models is a real cost.

---

## 3. Who it is for

1. **Agencies and consultants** building voice agents for many small and
   mid-size clients (support lines, booking, lead qualification). They need
   templates, fast iteration, per-client agents and call logs to show clients.
2. **Businesses with a phone-heavy workflow** that want an agent without hiring
   a voice-AI team: e-commerce and SaaS support, salons and consultancies,
   restaurants, real estate, education, logistics. **[verify which verticals
   convert best]**
3. **Developers** who want hosted infrastructure with full control: choose any
   provider, see the rendered prompt, wire tools as webhooks, get post-call data
   into their own system.

Beachhead hypothesis: India-based agencies and SMBs (Hindi/English, price
sensitive, reachable in person), then global developers and agencies through
content and a self-serve tier.

---

## 4. What exists today (built and working)

### 4.1 The platform

| Piece | What it does |
|---|---|
| **Agent config** | One versioned JSON document per agent: persona, prompt with `{{variables}}`, knowledge, first message, STT / LLM / TTS choice and settings, turn-taking, call rules, webhook tools, post-call webhook. |
| **Runtime** | One generic Pipecat 1.12 pipeline built from the config for every call: WebRTC in the browser, Twilio for phone numbers. |
| **Studio** | Web app to create agents from templates, edit every setting, preview the rendered prompt, view version history, and test-call with live transcript, tool cards and per-turn latency. |
| **Call log** | One record per call: agent and version, outcome, stage codes, transcript, latency per stage (end of turn, LLM first token, TTS first audio), token/character usage, estimated cost, which providers served it. |
| **Tools** | Webhook tools (JSON Schema parameters, URL, headers, timeout), a built-in `end_call`, and built-in demo endpoints (availability, booking, lead capture, reservations). |
| **Post-call webhook** | Sends the full call report to the customer's system after each call. |
| **API** | REST API for agents, versions, templates, provider catalog, calls and stats, protected by an admin token. |
| **Website** | Landing page with a live in-browser demo agent that explains the product and books a demo slot through tool calls; a "book a demo" form with email notifications. |

**Providers wired in:**
- STT: Deepgram Flux (built-in end-of-turn detection), Deepgram Nova-3, Sarvam (Indian languages).
- LLM: gpt-oss-120b on Ollama Cloud (free), Groq, OpenAI, Anthropic, Google.
- TTS: Sarvam Bulbul v3, Deepgram Aura-2 and Flux TTS, Cartesia, ElevenLabs, Inworld.
- Any provider without a key falls back to a mock, so the whole product can be
  tried with no keys.

**Turn-taking controls exposed per agent:** barge-in on/off, minimum words to
interrupt (ignores "mm-hmm"), mute during the first message or tool calls,
end-of-turn mode (auto / STT-native / Pipecat Smart Turn v3 / silence timeout),
Flux end-of-turn threshold and timeout, Silero VAD confidence and timings.

**Templates:** blank, customer support, appointment booking, lead
qualification, restaurant reservations.

### 4.2 Measured performance

- Free default stack (Deepgram Flux → gpt-oss-120b on Ollama Cloud → Sarvam
  Bulbul v3), real calls from India: replies start **about 2 seconds** after the
  caller stops speaking. The free LLM's first token is the largest share
  (about 1–1.5 s).
- Paid low-latency LLMs are expected to bring this to roughly 1.2–1.6 s
  **[verify by test]**. Best-in-class platforms advertise under 1 s
  **[verify]**.
- STT accuracy on Indian-accented English test clips: about 11–12% word error
  rate with Deepgram Flux; uncommon Indian names are the weak spot.
- A real 66-second test call used 66 s of STT audio, about 440 TTS characters,
  about 16,400 LLM prompt tokens (about 12,500 cached) and about 250 output
  tokens. This is the basis for the unit economics in section 7.

### 4.3 Engineering status

- Backend test suite (agents, versions, API, demo tools, turn-taking mapping,
  prompt rendering, tools, sanitizer, call records) plus a live smoke test that
  places a real WebRTC call.
- Code in a private GitHub repo.
- Built by a solo/very small team **[founder to fill in: team, background, location]**.

---

## 5. What is being built next

1. **Organizations and roles**: multi-tenant accounts (owner, builder,
   viewer), per-organization agents, calls and provider keys.
2. **Self-serve onboarding**: sign up, pick a template, test-call in minutes,
   usage-based billing.
3. **Telephony**: Indian numbers (Exotel, Plivo), Telnyx, SIP; outbound calls
   and campaigns (reminders, surveys, follow-ups).
4. **Evaluation**: scripted test calls and regression checks run on every
   config change; side-by-side comparison of two versions or two stacks.
5. **Integrations**: Google Calendar, CRMs (HubSpot, Zoho), WhatsApp
   follow-ups, warm transfer to a human.
6. **Latency**: a production deployment near Indian users with paid
   low-latency models; speculative LLM generation where it is safe.
7. **Languages**: Hindi and Hinglish templates first, then other Indian languages.

---

## 6. Business model and pricing hypotheses

- **Usage-based**: per call-minute, with provider costs passed through or
  bundled, plus a platform fee. Market rates seen for hosted voice-agent
  platforms: roughly $0.05–0.15/min all-in, or a platform fee of a few cents per
  minute plus provider costs **[verify current pricing for each competitor]**.
- **India**: ₹2–12 per minute is the observed range for voice bots **[verify]**.
- **Agency plan**: monthly fee for multiple client workspaces plus usage.
- **Bring your own keys**: lower platform fee when the customer pays providers
  directly.
- **Services**: paid setup for custom agents and integrations in the early
  months, to learn and fund development.

---

## 7. Unit economics inputs (to be modelled)

Per minute, from the measured call above **[verify current prices]**:

| Cost item | Basis | Estimate |
|---|---|---|
| STT (Deepgram Flux) | per audio minute | ~$0.005–0.008/min |
| LLM, paid Groq gpt-oss-120b | ~16k input tokens (mostly cacheable) + ~250 output per minute | ~$0.002–0.004/min |
| LLM, Claude Haiku 4.5 ($1 / $5 per M tokens, prompt caching) | same | ~$0.005–0.015/min |
| TTS (Sarvam Bulbul v3) | ~400–600 characters/min | **[verify]** |
| TTS (Cartesia / ElevenLabs) | same | **[verify]** |
| Telephony (Twilio US / Exotel or Plivo India) | per minute | **[verify]** |
| Hosting | CPU instances running pipelines (Smart Turn and VAD run on CPU) | **[verify concurrent calls per vCPU]** |

Questions: gross margin per minute at $0.05, $0.08 and $0.12/min; break-even
monthly minutes; how much BYO-key customers are worth.

---

## 8. Competitive landscape (as currently understood, **[verify all]**)

**Hosted voice-agent platforms (direct competitors):**
- **Vapi**: developer-first platform, very configurable, large ecosystem; usage-based pricing plus provider costs.
- **Retell AI**: hosted agents with a visual builder, strong in call centres; per-minute pricing.
- **Bland AI**: enterprise phone agents, own infrastructure and models.
- **Synthflow**: no-code builder aimed at agencies and SMBs.
- **ElevenLabs Agents** (Conversational AI): voice-quality leader with an agent platform on top of its TTS.

**India-focused:**
- **Gnani.ai (Inya)**: enterprise agent platform, BFSI focus, Indian languages.
- **Bolna**: YC-backed voice-agent platform for India, open-source roots.
- **Ringg AI**: voice agents for Indian businesses.
- **Sarvam (Samvaad)**: Indian-language models with an agent product.
- Telephony vendors adding bots: Exotel, Ozonetel, MyOperator.

**Infrastructure (possible suppliers as much as competitors):**
- **Pipecat** (open source, Daily): the framework Conversa is built on.
- **LiveKit Agents**: open-source framework plus LiveKit Cloud.

**Conversa's intended edge:**
1. **Turn-taking as a product**: min-words interruption, end-of-turn modes and
   VAD exposed in plain language, with per-turn latency to prove the effect.
2. **Honest observability**: latency split by stage, usage and cost on every call.
3. **Provider-agnostic, India-ready**: Sarvam and Deepgram side by side, free
   default stack, rupee pricing.
4. **Open foundations**: built on Pipecat, with agents as portable JSON
   documents and tools as plain webhooks.
5. **Agency-friendly**: templates, versions, per-agent call logs and post-call
   webhooks.

---

## 9. Risks and open questions

- **Crowded market**: Vapi, Retell and others are well funded and moving fast.
  Is "tunable turn-taking + observability + India" enough of a wedge?
- **Moat**: built on third-party models and an open-source framework. Lasting
  advantage must come from distribution (agencies), workflow depth, evaluation
  data, or brand in a niche.
- **Latency**: about 2 s on free models is noticeably slower than leaders;
  paid models narrow the gap but cost money.
- **Reliability at scale**: concurrent calls per server, provider outages,
  fallback between providers.
- **Compliance**: India's DPDP Act, call-recording consent rules, and
  enterprise security reviews (SOC 2) for larger customers.
- **Pricing pressure**: per-minute prices are falling as models get cheaper.
- **Founder bandwidth**: sales, delivery and engineering at once.
- **Free-tier dependence**: Ollama Cloud and Deepgram credit power the demo.

---

## 10. Go-to-market plan (current)

1. **Weeks 1–2**: demo the live agent to 20–30 agencies and SMBs. Build their
   first agent with them on the call; offer a free pilot.
2. **Weeks 3–8**: convert pilots to paid; publish short case studies (calls
   handled, latency, cost per call).
3. **Months 2–6**: content on turn-taking and latency (the product's edge),
   open templates, a self-serve tier for developers.
4. **Months 6+**: agency partner programme; expand beyond India with
   multilingual templates.

---

## 11. Prompt to paste into Claude with this document

> You are a startup analyst and strategist. Using the brief above and your own
> research (cite sources and flag anything uncertain), produce an end-to-end
> analysis of Conversa as a startup, with visual charts. Cover:
>
> 1. **Market sizing:** TAM / SAM / SOM for voice-agent platforms globally and
>    in India (call-centre and SMB phone spend, agencies building agents,
>    developer platforms), with a chart and stated assumptions.
> 2. **Competitor research:**
>    - a feature and pricing matrix of the competitors in section 8 (Vapi,
>      Retell, Bland, Synthflow, ElevenLabs Agents, Gnani Inya, Bolna, Ringg,
>      Sarvam Samvaad, plus LiveKit and Pipecat as infrastructure), and any I missed;
>    - specifically, which of them expose interruption/turn-taking controls,
>      per-stage latency and per-call cost;
>    - a positioning map (axes: developer control vs. no-code simplicity, and
>      global vs. India focus);
>    - each competitor's funding, traction and weaknesses.
> 3. **Customer analysis:** ideal customer profiles (agencies, SMBs by vertical,
>    developers), pain intensity, willingness to pay and buying process. Make a
>    scoring chart of which segment to target first.
> 4. **Unit economics:**
>    - cost per minute for the stacks in section 7 (check current prices);
>    - gross margin at different price points and volumes, including
>      bring-your-own-key customers (charts);
>    - break-even volume.
> 5. **Pricing strategy:** recommended packages (developer, agency, business)
>    for India and globally, with sensitivity analysis.
> 6. **Financial projection:** 24-month conservative / base / aggressive
>    scenarios (customers, minutes, MRR, burn, team).
> 7. **Probability of success:**
>    - an honest assessment, with the key assumptions that must hold;
>    - leading indicators to watch;
>    - a risk heat map (likelihood × impact) with mitigations.
> 8. **Moat and defensibility:** what could make this defensible in 2–3 years
>    (evaluation data, agency distribution, turn-taking expertise, vertical
>    templates).
> 9. **Go-to-market:** a 90-day plan with weekly targets, a funnel chart
>    (outreach → demos → pilots → paid), and a channel comparison.
> 10. **Strategic options:** horizontal platform, agency-focused platform,
>     vertical solution built on the platform, or developer infrastructure.
>     Compare them with a decision matrix and give a clear recommendation.
>
> Be blunt. Where the data is uncertain, give ranges and say how to validate
> them cheaply in the next 2 weeks.
