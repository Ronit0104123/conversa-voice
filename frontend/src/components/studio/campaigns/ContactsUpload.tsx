"use client";

import { FileUp, LoaderCircle } from "lucide-react";
import { useId, useRef, useState, type ChangeEvent } from "react";
import { api } from "@/lib/api";
import type { ImportReport } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useStudio } from "../StudioShell";
import { buttonClass, ErrorNote, Field, TextInput } from "../ui";

/** CSV/XLSX upload plus the report of what was added and what was skipped. */
export function ContactsUpload({ campaignId, agentVariables, onImported }: { campaignId: string; agentVariables: string[]; onImported: () => void }) {
  const uid = useId();
  const { handleError } = useStudio();
  const input = useRef<HTMLInputElement>(null);
  const [phoneColumn, setPhoneColumn] = useState("");
  const [countryCode, setCountryCode] = useState("91");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<ImportReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const upload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (phoneColumn.trim()) form.append("phone_column", phoneColumn.trim());
    form.append("default_country_code", countryCode.replace(/\D/g, "") || "91");
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      setReport(await api<ImportReport>(`/api/campaigns/${encodeURIComponent(campaignId)}/contacts`, { method: "POST", body: form }));
      onImported();
    } catch (err) {
      setError(handleError(err));
    } finally {
      setBusy(false);
    }
  };

  const unmatched = report ? agentVariables.filter((v) => !report.variables.includes(v)) : [];

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_120px_auto] sm:items-end">
        <Field label="Phone column" htmlFor={`${uid}-col`} hint="Leave blank to find it from the header (phone, mobile, number…).">
          <TextInput id={`${uid}-col`} value={phoneColumn} onChange={(e) => setPhoneColumn(e.target.value)} placeholder="phone" />
        </Field>
        <Field label="Country code" htmlFor={`${uid}-cc`} hint="For numbers without one.">
          <TextInput id={`${uid}-cc`} value={countryCode} onChange={(e) => setCountryCode(e.target.value.replace(/[^\d+]/g, ""))} className="font-mono" />
        </Field>
        <div className="sm:pb-[26px]">
          <input ref={input} type="file" accept=".csv,.xlsx,text/csv" className="sr-only" onChange={upload} aria-label="Contact list" />
          <button type="button" onClick={() => input.current?.click()} className={cn(buttonClass.secondary, "w-full")} disabled={busy}>
            {busy ? <LoaderCircle size={14} className="animate-spin" /> : <FileUp size={14} />}
            Upload CSV or XLSX
          </button>
        </div>
      </div>

      {error ? <ErrorNote>{error}</ErrorNote> : null}

      {report ? (
        <div className="rounded-lg border border-line-2 bg-wash px-3.5 py-3 text-[13px] text-ink-2">
          <p>
            Added <span className="font-mono font-medium text-ink">{report.added}</span> contacts
            {report.rejected ? (
              <>
                , skipped <span className="font-mono font-medium text-coral-500">{report.rejected}</span>
              </>
            ) : null}
            . Phones from <code className="font-mono text-[12.5px]">{report.phone_column}</code>
            {report.variables.length ? (
              <>
                ; variables:{" "}
                {report.variables.map((v, i) => (
                  <span key={v}>
                    {i ? ", " : ""}
                    <code className="font-mono text-[12.5px]">{v}</code>
                  </span>
                ))}
              </>
            ) : null}
            .
          </p>
          {unmatched.length ? (
            <p className="mt-1.5 text-muted">
              No column for {unmatched.map((v) => `{{${v}}}`).join(", ")}; the agent&apos;s defaults will be used.
            </p>
          ) : null}
          {report.errors.length ? (
            <ul className="scrollbar-thin mt-2.5 max-h-40 space-y-1 overflow-y-auto border-t border-line-2 pt-2.5 text-[12.5px]">
              {report.errors.map((e) => (
                <li key={`${e.row}-${e.reason}`} className="flex gap-2">
                  <span className="w-14 shrink-0 font-mono text-faint">row {e.row}</span>
                  <span className="min-w-0 truncate">
                    {e.reason}
                    {e.value ? <span className="font-mono text-muted"> · {e.value}</span> : null}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
