"use client";

import { CircleAlert, Eye, Lock, LogOut, RefreshCw, Sparkles } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import { Logo } from "@/components/ui/Logo";
import { api, clearToken, errorMessage, getToken, NetworkError, setToken, Unauthorized } from "@/lib/api";
import { API_URL, cn } from "@/lib/utils";
import { Copilot } from "./Copilot";
import { buttonClass, Modal, TextInput } from "./ui";

type Status = "checking" | "locked" | "offline" | "ready";

type StudioContextValue = {
  /** The admin token in use ("" when the server allows local access without one). */
  token: string;
  /** Browsing a public Studio without the admin token: everything visible, nothing editable. */
  readOnly: boolean;
  /** Turn an API error into a message; a 401 sends you back to sign-in. */
  handleError: (e: unknown) => string;
  /** Register a check that blocks in-app navigation (unsaved changes). */
  setLeaveGuard: (guard: (() => boolean) | null) => void;
  /** Navigate, asking first when the current page has unsaved changes. */
  navigate: (href: string) => void;
};

const StudioContext = createContext<StudioContextValue | null>(null);

export function useStudio(): StudioContextValue {
  const ctx = useContext(StudioContext);
  if (!ctx) throw new Error("useStudio must be used inside <StudioShell>");
  return ctx;
}

/** A Link that respects the unsaved-changes guard. */
export function GuardedLink({
  href,
  className,
  children,
  "aria-current": ariaCurrent,
}: {
  href: string;
  className?: string;
  children: ReactNode;
  "aria-current"?: "page";
}) {
  const { navigate } = useStudio();
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(href);
  };
  return (
    <Link href={href} onClick={onClick} className={className} aria-current={ariaCurrent}>
      {children}
    </Link>
  );
}

const NAV = [
  { href: "/studio", label: "Agents", match: (p: string) => p === "/studio" || p.startsWith("/studio/agents") },
  { href: "/studio/calls", label: "Calls", match: (p: string) => p.startsWith("/studio/calls") },
  { href: "/studio/tests", label: "Tests", match: (p: string) => p.startsWith("/studio/tests") },
  { href: "/studio/quality", label: "Quality", match: (p: string) => p.startsWith("/studio/quality") },
  { href: "/studio/review", label: "Review", match: (p: string) => p.startsWith("/studio/review") },
];

function SignIn({ onSubmit, rejected, onCancel }: { onSubmit: (token: string) => void; rejected: boolean; onCancel?: () => void }) {
  const [value, setValue] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (value.trim()) onSubmit(value.trim());
  };
  return (
    <div className="grid min-h-screen place-items-center bg-wash px-4">
      <form onSubmit={submit} className="w-full max-w-[380px] rounded-2xl border border-line bg-white p-7 shadow-card">
        <Logo />
        <div className="mt-8 flex items-center gap-2 text-ink">
          <Lock size={15} />
          <h1 className="text-[17px] font-semibold">Sign in to Studio</h1>
        </div>
        <p className="mt-1.5 text-[14px] leading-relaxed text-muted">
          Enter the admin token (<code className="font-mono text-[12.5px]">ADMIN_TOKEN</code> in the server&apos;s .env).
        </p>
        <label htmlFor="admin-token" className="sr-only">
          Admin token
        </label>
        <TextInput
          id="admin-token"
          type="password"
          autoFocus
          autoComplete="current-password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="Admin token"
          className="mt-5 h-10"
        />
        {rejected ? <p className="mt-2 text-[13px] text-coral-500">That token didn&apos;t work.</p> : null}
        <button type="submit" disabled={!value.trim()} className={cn(buttonClass.primary, "mt-4 h-10 w-full")}>
          Sign in
        </button>
        {onCancel ? (
          <button type="button" onClick={onCancel} className={cn(buttonClass.ghost, "mt-2 h-10 w-full")}>
            <Eye size={14} /> Keep browsing read-only
          </button>
        ) : null}
      </form>
    </div>
  );
}

/**
 * Studio frame: checks the admin token once, then renders the top bar and the
 * page. Pages report API errors through `handleError`, so an expired or wrong
 * token anywhere drops back to the sign-in screen.
 */
export function StudioShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [status, setStatus] = useState<Status>("checking");
  const [token, setTokenState] = useState("");
  const [rejected, setRejected] = useState(false);
  const [readOnly, setReadOnly] = useState(false);
  const [canBrowse, setCanBrowse] = useState(false);
  const [offlineMessage, setOfflineMessage] = useState("");
  const guard = useRef<(() => boolean) | null>(null);
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const openAgentId = pathname.match(/^\/studio\/agents\/([^/]+)/)?.[1] ?? null;

  const probe = useCallback(() => {
    const current = getToken();
    // Ask the server who we are: admin (token works), or a visitor to a public read-only Studio.
    api<{ public_read_only: boolean; admin: boolean }>("/api/public/studio")
      .then((mode) => {
        setCanBrowse(mode.public_read_only);
        if (mode.admin) {
          setTokenState(current);
          setReadOnly(false);
          setStatus("ready");
        } else if (mode.public_read_only) {
          setRejected(Boolean(current));
          setTokenState("");
          setReadOnly(true);
          setStatus("ready");
        } else {
          setRejected(Boolean(current));
          setStatus("locked");
        }
      })
      .catch((e) => {
        setOfflineMessage(e instanceof NetworkError ? e.message : errorMessage(e));
        setStatus("offline");
      });
  }, []);

  useEffect(() => {
    probe();
  }, [probe]);

  const signIn = (value: string) => {
    setToken(value);
    setStatus("checking");
    probe();
  };

  const signOut = () => {
    clearToken();
    setTokenState("");
    setRejected(false);
    setStatus("checking");
    probe();
  };

  const handleError = useCallback(
    (e: unknown) => {
      if (e instanceof Unauthorized) {
        if (readOnly) return "This is a read-only demo. Sign in with the admin token to make changes.";
        setRejected(Boolean(getToken()));
        setStatus("locked");
      }
      return errorMessage(e);
    },
    [readOnly],
  );

  const setLeaveGuard = useCallback((g: (() => boolean) | null) => {
    guard.current = g;
  }, []);

  const navigate = useCallback(
    (href: string) => {
      if (guard.current?.()) setPendingHref(href);
      else router.push(href);
    },
    [router],
  );

  const value = useMemo(
    () => ({ token, readOnly, handleError, setLeaveGuard, navigate }),
    [token, readOnly, handleError, setLeaveGuard, navigate],
  );

  if (status === "locked")
    return <SignIn onSubmit={signIn} rejected={rejected} onCancel={canBrowse ? () => setStatus("ready") : undefined} />;

  return (
    <StudioContext.Provider value={value}>
      <div className="min-h-screen bg-wash">
        <header className="sticky top-0 z-40 border-b border-line bg-white/90 backdrop-blur-xl">
          <div className="mx-auto flex h-14 max-w-[1440px] items-center gap-3 px-4 sm:gap-6 sm:px-6">
            <GuardedLink href="/studio">
              <span className="flex items-center gap-2">
                <Logo className="[&_span]:text-[17px] [&_svg]:h-7 [&_svg]:w-7" />
                <span className="hidden rounded-md border border-line px-1.5 py-0.5 text-[11px] font-medium text-muted sm:inline">
                  Studio
                </span>
              </span>
            </GuardedLink>
            <nav aria-label="Studio" className="flex items-center gap-1">
              {NAV.map((item) => {
                const active = item.match(pathname);
                return (
                  <GuardedLink
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "rounded-md px-2.5 py-1.5 text-[13.5px] font-medium transition-colors",
                      active ? "bg-line-2 text-ink" : "text-muted hover:text-ink",
                    )}
                  >
                    {item.label}
                  </GuardedLink>
                );
              })}
            </nav>
            <div className="ml-auto flex items-center gap-1">
              <button
                type="button"
                onClick={() => setCopilotOpen((o) => !o)}
                aria-pressed={copilotOpen}
                className={cn(buttonClass.secondary, "h-8 px-2.5", copilotOpen && "border-ink")}
              >
                <Sparkles size={14} /> Copilot
              </button>
              <Link href="/" className={cn(buttonClass.ghost, "hidden h-8 sm:inline-flex")}>
                Website
              </Link>
              {readOnly ? (
                <button type="button" onClick={() => setStatus("locked")} className={cn(buttonClass.secondary, "h-8 px-2.5")}>
                  <Lock size={14} /> Sign in to edit
                </button>
              ) : null}
              {token ? (
                <button type="button" onClick={signOut} className={cn(buttonClass.ghost, "h-8 px-2.5")} aria-label="Sign out">
                  <LogOut size={15} />
                  <span className="hidden sm:inline">Sign out</span>
                </button>
              ) : null}
            </div>
          </div>
          {readOnly && status === "ready" ? (
            <div className="border-t border-line-2 bg-brand-50/60">
              <p className="mx-auto flex max-w-[1440px] items-center gap-2 px-4 py-1.5 text-[12.5px] text-brand-800 sm:px-6">
                <Eye size={13} className="shrink-0" /> Read-only demo: browse every agent&apos;s config, prompt and call log.
                Editing needs the admin token.
              </p>
            </div>
          ) : null}
        </header>

        {status === "checking" ? (
          <div className="mx-auto max-w-[1440px] px-4 py-10 sm:px-6" aria-busy="true">
            <div className="h-7 w-48 animate-pulse rounded-lg bg-line-2" />
            <div className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-5">
              {Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="h-20 animate-pulse rounded-xl bg-line-2" />
              ))}
            </div>
          </div>
        ) : status === "offline" ? (
          <div className="mx-auto max-w-[640px] px-4 py-16 sm:px-6">
            <div className="rounded-2xl border border-line bg-white p-6 shadow-card">
              <div className="flex items-start gap-3">
                <CircleAlert size={18} className="mt-0.5 shrink-0 text-coral-500" />
                <div>
                  <p className="text-[15px] font-semibold text-ink">Can&apos;t reach the server</p>
                  <p className="mt-1 text-[14px] leading-relaxed text-muted">
                    {offlineMessage || `No response from ${API_URL}.`} Start the backend with{" "}
                    <code className="rounded bg-line-2 px-1.5 py-0.5 font-mono text-[12.5px]">make dev</code>, then retry.
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      setStatus("checking");
                      probe();
                    }}
                    className={cn(buttonClass.secondary, "mt-4")}
                  >
                    <RefreshCw size={14} /> Retry
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : (
          children
        )}
      </div>

      {copilotOpen && status === "ready" ? (
        <Copilot
          key={openAgentId ?? ""} // each agent has its own conversation
          agentId={openAgentId ? decodeURIComponent(openAgentId) : null}
          onClose={() => setCopilotOpen(false)}
        />
      ) : null}

      <Modal
        open={pendingHref !== null}
        onClose={() => setPendingHref(null)}
        title="Discard unsaved changes?"
        description="Your edits to this agent haven't been saved."
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setPendingHref(null)}>
              Keep editing
            </button>
            <button
              type="button"
              className={buttonClass.danger}
              onClick={() => {
                const href = pendingHref;
                guard.current = null;
                setPendingHref(null);
                if (href) router.push(href);
              }}
            >
              Discard and leave
            </button>
          </>
        }
      />
    </StudioContext.Provider>
  );
}
