"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Contact, ContactStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatDateTime, humanize } from "../format";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, ErrorNote, IconButton, SelectInput, Skeleton } from "../ui";
import { CONTACT_STATUSES, CONTACT_TONE } from "./status";

const PAGE = 50;
const COLUMNS = "md:grid-cols-[48px_minmax(0,1fr)_100px_56px_minmax(0,1fr)_110px]";

function ContactRow({ contact }: { contact: Contact }) {
  const name = contact.variables.customer_name ?? contact.variables.name ?? contact.variables.contact_name;
  const result = contact.outcome ?? contact.last_result;
  const waiting = contact.status === "queued" && contact.attempts > 0 && contact.next_attempt_at;
  return (
    <li className={cn("grid grid-cols-1 gap-x-4 gap-y-1 px-4 py-3 text-[13px] sm:px-5 md:items-center", COLUMNS)}>
      <span className="hidden font-mono text-[12px] text-faint md:block">{contact.row}</span>
      <div className="min-w-0">
        <p className="truncate font-mono text-ink">{contact.phone}</p>
        {name ? <p className="truncate text-[12.5px] text-muted">{name}</p> : null}
      </div>
      <span>
        <Badge tone={CONTACT_TONE[contact.status]}>{humanize(contact.status)}</Badge>
      </span>
      <span className="font-mono text-[12.5px] text-ink-2" title="Attempts">
        {contact.attempts}
        <span className="md:hidden"> attempts</span>
      </span>
      <div className="min-w-0">
        {result ? <p className="truncate font-medium text-ink">{humanize(result)}</p> : null}
        {contact.summary ? (
          <p className="truncate text-[12.5px] text-muted" title={contact.summary}>
            {contact.summary}
          </p>
        ) : contact.last_error ? (
          <p className="truncate text-[12.5px] text-coral-500" title={contact.last_error}>
            {contact.last_error}
          </p>
        ) : waiting ? (
          <p className="text-[12.5px] text-muted">Retry {formatDateTime(contact.next_attempt_at)}</p>
        ) : null}
      </div>
      <span className="text-[12.5px] md:text-right">
        {contact.last_call_id ? (
          <GuardedLink href={`/studio/calls?call=${encodeURIComponent(contact.last_call_id)}`} className="text-brand-700 hover:underline">
            View call
          </GuardedLink>
        ) : null}
      </span>
    </li>
  );
}

/** Paged contact list with a status filter. `version` bumps when contacts change elsewhere. */
export function ContactsTable({ campaignId, version }: { campaignId: string; version: number }) {
  const { handleError } = useStudio();
  const [status, setStatus] = useState<ContactStatus | "">("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ contacts: Contact[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (signal: AbortSignal) => {
      const params = new URLSearchParams({ skip: String(page * PAGE), limit: String(PAGE) });
      if (status) params.set("status", status);
      try {
        const r = await api<{ contacts: Contact[]; total: number }>(`/api/campaigns/${encodeURIComponent(campaignId)}/contacts?${params}`, { signal });
        setData(r);
        setError(null);
      } catch (e) {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setError(handleError(e));
      }
    },
    [campaignId, page, status, handleError],
  );

  useEffect(() => {
    const controller = new AbortController();
    const id = setTimeout(() => load(controller.signal), 0);
    return () => {
      clearTimeout(id);
      controller.abort();
    };
  }, [load, version]);

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));

  return (
    <section aria-label="Contacts" className="overflow-hidden rounded-xl border border-line bg-white">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line-2 px-4 py-3 sm:px-5">
        <h2 className="text-[14px] font-semibold text-ink">
          Contacts <span className="font-mono font-normal text-muted">{data ? total : ""}</span>
        </h2>
        <div className="flex items-center gap-2">
          <SelectInput
            aria-label="Filter by status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as ContactStatus | "");
              setPage(0);
            }}
            className="h-8 w-[150px] text-[13px]"
          >
            <option value="">All statuses</option>
            {CONTACT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </SelectInput>
          <IconButton label="Previous page" onClick={() => setPage((p) => p - 1)} disabled={page === 0} className="h-8 w-8">
            <ChevronLeft size={15} />
          </IconButton>
          <span className="font-mono text-[12px] text-muted">
            {page + 1}/{pages}
          </span>
          <IconButton label="Next page" onClick={() => setPage((p) => p + 1)} disabled={page + 1 >= pages} className="h-8 w-8">
            <ChevronRight size={15} />
          </IconButton>
        </div>
      </div>
      {error ? <ErrorNote className="m-4">{error}</ErrorNote> : null}
      <div className={cn("hidden gap-x-4 border-b border-line-2 px-5 py-2 text-[12px] font-medium text-faint md:grid", COLUMNS)}>
        <span>Row</span>
        <span>Contact</span>
        <span>Status</span>
        <span>Tries</span>
        <span>Result</span>
        <span />
      </div>
      {data === null ? (
        <div className="space-y-2.5 p-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-9" />
          ))}
        </div>
      ) : data.contacts.length === 0 ? (
        <p className="px-5 py-10 text-center text-[13.5px] text-muted">{status ? `No ${humanize(status).toLowerCase()} contacts.` : "No contacts yet."}</p>
      ) : (
        <ul className="divide-y divide-line-2">
          {data.contacts.map((c) => (
            <ContactRow key={c.id} contact={c} />
          ))}
        </ul>
      )}
    </section>
  );
}
