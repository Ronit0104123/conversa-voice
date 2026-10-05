# Go-to-market: who to sell to first

_Researched 2026-10-05. Goal: first paying client this week._

## Verdict: don't pivot, narrow the wedge

Healthcare voice receptionists are a validated market, not a speculative one:
- Assort Health raised ~$102M in 4 months; Hello Patient raised $22.5M.
- In the US there are dozens of dental "AI receptionist" products at $250–1,200/month.
- India already has clinic-focused players: Tatkal Doctor (400+ clinics),
  ConnectAI, caller.digital and others.

Validation cuts both ways: the category is proven and crowded. Win by picking a
narrow segment, being the easiest to start with, and showing real call data from
week one, not by building a broader product.

## India vs US

| | India | US |
|---|---|---|
| Price clinics pay | ₹2–12 / min, or ₹800–2,000 / month starter plans plus usage | $250–1,200 / month (all-in often $700–1,400) |
| Time to first deal | **Days.** Walk in, demo on your phone, doctor-owner decides | Weeks. Cold outreach, trust gap for a new foreign vendor |
| Compliance bar | DPDP Act (India's data protection law); no HIPAA/BAA needed | HIPAA: BAAs required with you **and** every model vendor. The free tiers we use don't include BAAs |
| Language | Hindi, English, Hinglish, regional (Sarvam preset ready) | English (+ Spanish) |
| Must-have extras | WhatsApp confirmation and reminders, Practo/Google Calendar | PMS/EHR integration (Dentrix, Open Dental, athena) |
| Competition | Growing, mostly self-serve tools | Crowded, well funded |

**Recommendation: start in India this week, then take case studies to the US.**
1. **This week (India):** a free 7-day pilot on overflow and after-hours calls
   for clinics you can visit in person. Convert to ₹5,000–15,000/month. Pick
   high-call-volume private practices:
   - dental chains
   - diagnostic labs (home sample-collection bookings)
   - IVF/fertility
   - dermatology/cosmetic
   - physiotherapy
   - pediatrics
2. **Weeks 3–8 (US):** with 2–3 Indian case studies (calls answered, bookings
   made, no-shows cut), go after a US niche such as dental or med-spa/aesthetics.
   Lead with after-hours overflow, which doesn't threaten front-desk jobs. Before
   any real PHI, upgrade to BAA-covered paid tiers (see `docs/HIPAA.md`).

Check unit economics before quoting India prices. At ₹5/min, the per-minute
cost of STT + LLM + TTS + telephony has to stay well under that. Measure real
per-minute cost in `/dashboard` once you're on paid tiers.

## Two-day MVP plan

**Day 1: make it theirs**
- [ ] `make keys`: add the free Deepgram key (voice in and out).
- [ ] For Indian clinics, get a free Sarvam key and set `STT_PROVIDER=sarvam`,
      `TTS_PROVIDER=sarvam` for Hindi/Hinglish.
- [ ] Put a real target clinic's details into `backend/config/clinic.yaml`
      (name, doctors, timings, fees, address). A demo in *their* name closes deals.
- [ ] Record a 60-second screen video of a booking call, for WhatsApp follow-ups.

**Day 2: put it in front of clinics**
- [ ] Visit 10 clinics. Demo live on your laptop at `localhost`. Ask the owner how many
      calls they miss at lunch, after hours and on Sundays.
- [ ] Offer the free 7-day pilot with a clear success metric (calls answered,
      appointments booked).

**Gaps to close for a live pilot** (next build steps):
1. **Bookings must reach the clinic:** Google Calendar sync, plus a WhatsApp
   message to the receptionist for every booking.
2. **A real phone number:** Exotel or Plivo for Indian numbers (both supported
   by the Pipecat runner), Twilio for the US.
3. **Hosting:** the backend on a small cloud VM. Note that the zero-key LLM path
   uses the Ollama desktop app, so for a hosted server use Groq (free key) or an
   Ollama Cloud API key.

## Sources
- [Voice AI agent pricing in India 2026 (MyOperator)](https://myoperator.com/blog/voice-ai-agent-pricing-india-2026)
- [Voice AI pricing India ₹2–12/min (caller.digital)](https://caller.digital/voice-ai-pricing-india)
- [AI voice agent for hospital appointment booking in India](https://caller.digital/blog/ai-voice-agent-hospital-appointment-booking-india)
- [Best AI receptionists for clinics in India](https://www.connectai.care/learn/best-ai-receptionist-for-clinics-india)
- [AI dental receptionist cost 2026 (US)](https://www.dentalbase.ai/blogs/practice-management/dental-virtual-receptionist-cost-2026-breakdown)
- [AI receptionist cost for dental practices 2026](https://www.myaifrontdesk.com/blogs/ai-receptionist-cost-for-dental-practices-a-2026-investment-guide)
- [Assort Health funding](https://www.fiercehealthcare.com/ai-and-machine-learning/assort-health-brings-total-funding-102m-four-months)
- [Hello Patient funding](https://www.fiercehealthcare.com/health-tech/hello-patient-secures-225m-investors-bet-ai-voice-agent-growth)
- [Groq free tier limits 2026](https://www.grizzlypeaksoftware.com/articles/p/groq-api-free-tier-limits-in-2026-what-you-actually-get-uwysd6mb)
- [Deepgram $200 free credits](https://texttolab.com/blog/deepgram-pricing)
