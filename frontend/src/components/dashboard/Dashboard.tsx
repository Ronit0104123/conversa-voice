"use client";

import {
  ArrowLeft,
  CalendarCheck,
  Lock,
  CircleAlert,
  Gauge,
  Globe,
  PhoneCall,
  PhoneIncoming,
  RefreshCw,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Logo } from "@/components/ui/Logo";
import { ActionCard } from "@/components/voice/ActionCard";
import { API_URL, cn, formatDuration } from "@/lib/utils";

type Stats = {
  total_calls: number;
  calls_today: number;
  outcomes: Record<string, number>;
  automation_rate: number | null;
  agent_bookings: number;
  median_latency_ms: number | null;
  avg_duration_secs: number | null;
  leads: number;
};
type SessionRow = {
  id: string;
  started_at: string;
  ended_at: string | null;
  channel: string;
  outcome: string | null;
  duration_secs: number | null;
  turn_count: number;
  latency_p50_ms: number | null;
  llm_provider: string;
  llm_model: string | null;
  provider_mode: string;
};
type TranscriptRow = { id: number; role: string; text: string; data: Record<string, string> | null; interrupted: boolean; created_at: string };
type Appointment = { id: string; patient: string; provider: string; visit_type: string; starts_at: string; status: string; source: string };
type StackPart = { provider: string; model: string; mode: string };
type Stack = { live: boolean; stt: StackPart; llm: StackPart; tts: StackPart };

const OUTCOME: Record<string, string> = {
  booked: "bg-brand-100 text-brand-800",
  rescheduled: "bg-brand-100 text-brand-800",
  cancelled: "bg-coral-500/10 text-coral-500",
  refill: "bg-amber-500/10 text-amber-500",
  transferred: "bg-sky-500/10 text-sky-500",
  info: "bg-line-2 text-ink-2",
  abandoned: "bg-line-2 text-faint",
  in_progress: "bg-brand-50 text-brand-700",
};

function Badge({ outcome }: { outcome: string | null }) {
  const key = outcome ?? "in_progress";
  return (
    <span className={cn("rounded-full px-2.5 py-0.5 text-[12px] font-medium capitalize", OUTCOME[key] ?? OUTCOME.info)}>
      {key.replace("_", " ")}
    </span>
  );
}

function Kpi({ icon: Icon, label, value, hint }: { icon: LucideIcon; label: string; value: string; hint?: string }) {
  return (
    <div className="card p-5">
      <div className="flex items-center gap-2 text-[13px] text-muted">
        <Icon size={15} className="text-brand-600" /> {label}
      </div>
      <p className="mt-3 text-[32px] font-semibold leading-none tracking-[-0.03em] text-ink">{value}</p>
      {hint ? <p className="mt-2 text-[12px] text-faint">{hint}</p> : null}
    </div>
  );
}

function timeAgo(iso: string) {
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return d.toLocaleDateString();
}

const TOKEN_KEY = "conversa-admin-token";

function storedToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

class Unauthorized extends Error {}

export function Dashboard() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [stack, setStack] = useState<Stack | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ transcript: TranscriptRow[]; latency: Record<string, number> } | null>(null);
  const [offline, setOffline] = useState(false);
  const [locked, setLocked] = useState(false);
  const [badToken, setBadToken] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const token = useRef<string | null>(null);

  // Calls, transcripts and bookings are private: every request carries the admin token.
  const get = useCallback(async (path: string) => {
    if (token.current === null) token.current = storedToken();
    const r = await fetch(`${API_URL}${path}`, {
      headers: token.current ? { Authorization: `Bearer ${token.current}` } : {},
    });
    if (r.status === 401) throw new Unauthorized();
    return r.json();
  }, []);

  const load = useCallback(async () => {
    try {
      const [s, ss, a, c] = await Promise.all([
        get("/api/stats"),
        get("/api/sessions?limit=40"),
        get("/api/appointments"),
        get("/api/config"),
      ]);
      setLocked(false);
      setStats(s);
      setSessions(ss.sessions);
      setAppointments(a.appointments);
      setStack(c.stack);
      setOffline(false);
      setSelected((cur) => cur ?? ss.sessions[0]?.id ?? null);
    } catch (e) {
      if (e instanceof Unauthorized) {
        setLocked(true);
        setBadToken(Boolean(token.current));
      }
      else setOffline(true);
    }
  }, [get]);

  const signIn = (e: React.FormEvent) => {
    e.preventDefault();
    token.current = tokenInput.trim();
    try {
      localStorage.setItem(TOKEN_KEY, token.current);
    } catch {}
    load();
  };

  useEffect(() => {
    const first = setTimeout(load, 0);
    const id = setInterval(load, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [load]);

  useEffect(() => {
    if (!selected) return;
    let alive = true;
    const fetchDetail = () =>
      get(`/api/sessions/${selected}`)
        .then((d) => alive && setDetail({ transcript: d.transcript ?? [], latency: d.latency ?? {} }))
        .catch(() => {});
    const first = setTimeout(fetchDetail, 0);
    const id = setInterval(fetchDetail, 3000);
    return () => {
      alive = false;
      clearTimeout(first);
      clearInterval(id);
    };
  }, [selected, get]);

  const current = sessions.find((s) => s.id === selected);

  if (locked) {
    return (
      <div className="grid min-h-screen place-items-center bg-white px-4">
        <form onSubmit={signIn} className="w-full max-w-[380px] rounded-2xl border border-line p-8">
          <Logo />
          <div className="mt-8 flex items-center gap-2 text-ink">
            <Lock size={16} />
            <h1 className="text-[18px] font-semibold">Operator console</h1>
          </div>
          <p className="mt-2 text-[14px] text-muted">Call transcripts and bookings are private. Enter the admin token to continue.</p>
          <input
            type="password"
            autoFocus
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Admin token"
            className="mt-6 h-11 w-full rounded-xl border border-line px-3.5 text-[15px] outline-none focus:border-ink"
          />
          {badToken ? <p className="mt-2 text-[13px] text-coral-500">That token didn&apos;t work.</p> : null}
          <button type="submit" className="btn-brand mt-4 h-11 w-full justify-center">
            Sign in
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-white">
      <header className="sticky top-0 z-40 border-b border-line bg-white/85 backdrop-blur-xl">
        <div className="container-x flex h-16 items-center justify-between">
          <div className="flex items-center gap-4">
            <Link href="/" aria-label="Home">
              <Logo />
            </Link>
            <span className="hidden h-5 w-px bg-line sm:block" />
            <span className="hidden text-[14px] font-medium text-muted sm:block">Operator console</span>
          </div>
          <div className="flex items-center gap-2">
            {stack ? (
              <span className="chip" title={`STT ${stack.stt.provider} · LLM ${stack.llm.model} · TTS ${stack.tts.provider}`}>
                <span
                  className={cn(
                    "h-1.5 w-1.5 rounded-full",
                    stack.live ? "bg-brand-500" : stack.llm.mode === "live" ? "bg-sky-500" : "bg-amber-500",
                  )}
                />
                {stack.live ? "All systems live" : stack.llm.mode === "live" ? "AI live · voice simulated" : "Demo mode"}
              </span>
            ) : null}
            <button onClick={load} className="grid h-9 w-9 place-items-center rounded-full border border-line hover:bg-wash" aria-label="Refresh">
              <RefreshCw size={15} />
            </button>
            <Link href="/" className="btn-ghost !px-3.5 !py-2 !text-[13px]">
              <ArrowLeft size={14} /> Site
            </Link>
          </div>
        </div>
      </header>

      <main className="container-x py-8">
        {offline ? (
          <div className="mb-6 flex items-center gap-3 rounded-2xl border border-coral-500/25 bg-coral-500/[0.05] px-5 py-4 text-[14px] text-ink-2">
            <CircleAlert size={18} className="text-coral-500" />
            Can&apos;t reach the backend at <code className="font-mono text-[13px]">{API_URL}</code>. Start it with{" "}
            <code className="rounded bg-line-2 px-1.5 py-0.5 font-mono text-[13px]">make dev</code>.
          </div>
        ) : null}

        <div className="flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-[28px] font-semibold tracking-[-0.03em] text-ink">Today at the front desk</h1>
            <p className="text-[15px] text-muted">Every call Ava handled, what she did, and how fast she did it.</p>
          </div>
          <Link href="/#try" className="btn-brand mt-3 !py-2.5 !text-[14px] sm:mt-0">
            <PhoneCall size={15} /> Place a test call
          </Link>
        </div>

        <div className="mt-7 grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Kpi icon={PhoneIncoming} label="Calls handled" value={String(stats?.total_calls ?? "–")} hint={`${stats?.calls_today ?? 0} today`} />
          <Kpi
            icon={Sparkles}
            label="Resolved without staff"
            value={stats?.automation_rate != null ? `${Math.round(stats.automation_rate * 100)}%` : "–"}
            hint={`${stats?.outcomes?.transferred ?? 0} transferred to a person`}
          />
          <Kpi
            icon={Gauge}
            label="Median response"
            value={stats?.median_latency_ms ? `${Math.round(stats.median_latency_ms)} ms` : "–"}
            hint="End of speech → first audio"
          />
          <Kpi
            icon={CalendarCheck}
            label="Booked by Ava"
            value={String(stats?.agent_bookings ?? "–")}
            hint={stats?.avg_duration_secs ? `Avg call ${formatDuration(stats.avg_duration_secs)}` : undefined}
          />
        </div>

        <div className="mt-6 grid grid-cols-1 gap-5 lg:grid-cols-[1.05fr_0.95fr]">
          <section className="card overflow-hidden">
            <div className="flex items-center justify-between border-b border-line-2 px-5 py-4">
              <h2 className="text-[15px] font-semibold text-ink">Recent calls</h2>
              <span className="text-[12px] text-faint">Auto-refreshing</span>
            </div>
            {sessions.length === 0 ? (
              <div className="px-5 py-16 text-center">
                <p className="text-[15px] font-medium text-ink">No calls yet</p>
                <p className="mt-1 text-[14px] text-muted">Place a test call from the homepage and it will appear here in real time.</p>
              </div>
            ) : (
              <div className="scrollbar-thin max-h-[560px] overflow-y-auto">
                <table className="w-full text-left text-[14px]">
                  <thead className="sticky top-0 bg-white text-[12px] text-faint">
                    <tr className="border-b border-line-2">
                      <th className="px-5 py-2.5 font-medium">Call</th>
                      <th className="px-3 py-2.5 font-medium">Outcome</th>
                      <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Duration</th>
                      <th className="px-5 py-2.5 text-right font-medium">Response</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sessions.map((s) => (
                      <tr
                        key={s.id}
                        onClick={() => setSelected(s.id)}
                        className={cn(
                          "cursor-pointer border-b border-line-2 transition-colors last:border-0",
                          s.id === selected ? "bg-brand-50/60" : "hover:bg-wash",
                        )}
                      >
                        <td className="px-5 py-3">
                          <div className="flex items-center gap-2.5">
                            <span className="grid h-8 w-8 place-items-center rounded-lg bg-line-2 text-ink-2">
                              {s.channel === "phone" ? <PhoneIncoming size={14} /> : <Globe size={14} />}
                            </span>
                            <div className="leading-tight">
                              <p className="font-medium text-ink">{s.channel === "phone" ? "Phone call" : "Web call"}</p>
                              <p className="text-[12px] text-faint">
                                {timeAgo(s.started_at)} · {s.turn_count} turns
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <Badge outcome={s.ended_at ? s.outcome : "in_progress"} />
                        </td>
                        <td className="hidden px-3 py-3 font-mono text-[13px] text-ink-2 sm:table-cell">
                          {s.duration_secs ? formatDuration(s.duration_secs) : "live"}
                        </td>
                        <td className="px-5 py-3 text-right font-mono text-[13px] text-ink-2">
                          {s.latency_p50_ms ? `${Math.round(s.latency_p50_ms)} ms` : "–"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card flex flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-line-2 px-5 py-4">
              <h2 className="text-[15px] font-semibold text-ink">Transcript</h2>
              {current ? (
                <span className="font-mono text-[12px] text-faint">
                  {current.llm_model ?? current.llm_provider} · {current.id.slice(0, 8)}
                </span>
              ) : null}
            </div>
            {detail && Object.keys(detail.latency).length ? (
              <div className="flex flex-wrap gap-1.5 border-b border-line-2 px-5 py-3">
                {Object.entries(detail.latency).map(([k, v]) => (
                  <span key={k} className="chip !py-0.5 !text-[11.5px] font-mono">
                    {k.replace("_", " ")} {Math.round(v)}ms
                  </span>
                ))}
              </div>
            ) : null}
            <div className="scrollbar-thin max-h-[520px] flex-1 space-y-2.5 overflow-y-auto px-5 py-4">
              {!detail || detail.transcript.length === 0 ? (
                <p className="py-12 text-center text-[14px] text-faint">Select a call to read its transcript.</p>
              ) : (
                detail.transcript.map((t) =>
                  t.role === "tool" && t.data ? (
                    <ActionCard key={t.id} action={{ kind: t.data.kind, title: t.data.title, detail: t.data.detail }} className="mx-auto w-[90%]" />
                  ) : (
                    <div key={t.id} className={cn("flex", t.role === "user" ? "justify-end" : "justify-start")}>
                      <div
                        className={cn(
                          "max-w-[85%] rounded-2xl px-3.5 py-2 text-[14px] leading-[1.45]",
                          t.role === "user" ? "rounded-br-md bg-ink text-white" : "rounded-bl-md bg-line-2 text-ink",
                        )}
                      >
                        {t.text}
                        {t.interrupted ? <span className="ml-1.5 text-[11px] text-faint">(interrupted)</span> : null}
                      </div>
                    </div>
                  ),
                )
              )}
            </div>
          </section>
        </div>

        <section className="card mt-5 overflow-hidden">
          <div className="flex items-center justify-between border-b border-line-2 px-5 py-4">
            <h2 className="text-[15px] font-semibold text-ink">Upcoming appointments</h2>
            <span className="text-[12px] text-faint">Patient names shown as initials (minimum necessary)</span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3">
            {appointments.slice(0, 9).map((a) => {
              const d = new Date(a.starts_at);
              return (
                <div key={a.id} className="flex items-center gap-4 border-b border-line-2 px-5 py-4 sm:border-r">
                  <div className="w-12 shrink-0 text-center">
                    <p className="text-[11px] font-medium uppercase text-faint">{d.toLocaleDateString("en-US", { weekday: "short" })}</p>
                    <p className="text-[20px] font-semibold leading-tight text-ink">{d.getDate()}</p>
                  </div>
                  <div className="min-w-0 flex-1 leading-tight">
                    <p className={cn("truncate text-[14px] font-medium", a.status === "cancelled" ? "text-faint line-through" : "text-ink")}>
                      {a.patient} · {a.visit_type}
                    </p>
                    <p className="mt-0.5 truncate text-[12.5px] text-muted">
                      {d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })} · {a.provider}
                    </p>
                  </div>
                  {a.source === "voice_agent" ? (
                    <span className="shrink-0 rounded-full bg-brand-50 px-2 py-0.5 text-[11px] font-semibold text-brand-700">by Ava</span>
                  ) : null}
                </div>
              );
            })}
            {appointments.length === 0 ? <p className="px-5 py-10 text-[14px] text-faint">No upcoming appointments.</p> : null}
          </div>
        </section>
      </main>
    </div>
  );
}
