# Conversa — website & dashboard

Next.js 16 (App Router, Turbopack) + Tailwind v4 + framer-motion.

- `/`: landing page with the live in-browser voice demo (Pipecat SmallWebRTC client)
- `/dashboard`: operator console (calls, transcripts, latency, bookings)

Run everything from the repo root with `make dev`. The backend URL defaults to
`http://localhost:7860`; override it with `NEXT_PUBLIC_API_URL` in `.env.local`.
