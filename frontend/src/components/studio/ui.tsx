"use client";

import { ChevronDown, Plus, X } from "lucide-react";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import { cn } from "@/lib/utils";
import { OUTCOME_TONE, humanize } from "./format";

/* Form controls styled once, used everywhere in the Studio. */

export const inputClass =
  "h-9 w-full min-w-0 rounded-lg border border-line bg-white px-3 text-[14px] text-ink outline-none transition-colors placeholder:text-faint hover:border-ink/15 focus:border-ink/30 focus:ring-2 focus:ring-brand-500/15 disabled:cursor-not-allowed disabled:bg-wash disabled:text-faint";

export function TextInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cn(inputClass, className)} />;
}

export function TextArea({ className, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={cn(inputClass, "h-auto resize-y py-2 leading-[1.55] scrollbar-thin", className)}
    />
  );
}

export function SelectInput({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className="relative">
      <select {...props} className={cn(inputClass, "appearance-none pr-8", className)}>
        {children}
      </select>
      <ChevronDown size={15} className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-faint" />
    </div>
  );
}

export function Field({
  label,
  hint,
  htmlFor,
  error,
  aside,
  children,
  className,
}: {
  label: ReactNode;
  hint?: ReactNode;
  htmlFor?: string;
  error?: string | null;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("min-w-0", className)}>
      <div className="mb-1.5 flex items-baseline justify-between gap-3">
        <label htmlFor={htmlFor} className="text-[13px] font-medium text-ink">
          {label}
        </label>
        {aside}
      </div>
      {children}
      {error ? (
        <p className="mt-1.5 text-[12.5px] text-coral-500">{error}</p>
      ) : hint ? (
        <p className="mt-1.5 text-[12.5px] leading-snug text-muted">{hint}</p>
      ) : null}
    </div>
  );
}

/** A labelled on/off switch row. */
export function Toggle({
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className={cn("flex items-start justify-between gap-4", disabled && "opacity-55")}>
      <div className="min-w-0">
        <label htmlFor={id} className="text-[13.5px] font-medium text-ink">
          {label}
        </label>
        {description ? <p className="mt-0.5 text-[12.5px] leading-snug text-muted">{description}</p> : null}
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cn(
          "relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed",
          checked ? "bg-brand-600" : "bg-line",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform",
            checked && "translate-x-4",
          )}
        />
      </button>
    </div>
  );
}

/** Range slider with its value shown alongside. */
export function Slider({
  label,
  value,
  min,
  max,
  step,
  onChange,
  format = (v) => String(v),
  hint,
  minLabel,
  maxLabel,
  disabled,
}: {
  label: ReactNode;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (value: number) => void;
  format?: (value: number) => string;
  hint?: ReactNode;
  minLabel?: string;
  maxLabel?: string;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <Field
      label={label}
      htmlFor={id}
      hint={hint}
      aside={<span className="font-mono text-[12.5px] text-ink-2">{format(value)}</span>}
    >
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
        className="h-5 w-full cursor-pointer accent-brand-600 disabled:cursor-not-allowed disabled:opacity-50"
      />
      {minLabel || maxLabel ? (
        <div className="flex justify-between text-[11.5px] text-faint">
          <span>{minLabel}</span>
          <span>{maxLabel}</span>
        </div>
      ) : null}
    </Field>
  );
}

/** Number input that only commits valid numbers (clamped on blur). */
export function NumberInput({
  value,
  onChange,
  min,
  max,
  step = 1,
  id,
  suffix,
  disabled,
}: {
  value: number;
  onChange: (value: number) => void;
  min?: number;
  max?: number;
  step?: number;
  id?: string;
  suffix?: string;
  disabled?: boolean;
}) {
  const [text, setText] = useState(String(value));
  const [prev, setPrev] = useState(value);
  if (prev !== value) {
    setPrev(value);
    setText(String(value));
  }
  const clamp = (n: number) => Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n));
  return (
    <div className="relative">
      <input
        id={id}
        type="number"
        inputMode="decimal"
        min={min}
        max={max}
        step={step}
        value={text}
        disabled={disabled}
        onChange={(e) => {
          setText(e.target.value);
          const n = Number(e.target.value);
          if (e.target.value.trim() !== "" && Number.isFinite(n) && n === clamp(n)) onChange(n);
        }}
        onBlur={() => {
          const n = Number(text);
          const next = text.trim() === "" || !Number.isFinite(n) ? value : clamp(n);
          setText(String(next));
          if (next !== value) onChange(next);
        }}
        className={cn(inputClass, "font-mono", suffix && "pr-14")}
      />
      {suffix ? (
        <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-[12.5px] text-faint">{suffix}</span>
      ) : null}
    </div>
  );
}

/** Minus / value / plus control for small integers. */
export function Stepper({
  value,
  onChange,
  min,
  max,
  label,
  disabled,
}: {
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  label: string;
  disabled?: boolean;
}) {
  const btn =
    "grid h-9 w-9 place-items-center text-[16px] text-ink-2 hover:bg-wash disabled:cursor-not-allowed disabled:text-faint disabled:hover:bg-transparent";
  return (
    <div className="inline-flex items-center overflow-hidden rounded-lg border border-line" role="group" aria-label={label}>
      <button type="button" className={btn} disabled={disabled || value <= min} onClick={() => onChange(value - 1)} aria-label={`Decrease ${label}`}>
        −
      </button>
      <span className="w-10 border-x border-line text-center font-mono text-[14px] leading-9 text-ink" aria-live="polite">
        {value}
      </span>
      <button type="button" className={btn} disabled={disabled || value >= max} onClick={() => onChange(value + 1)} aria-label={`Increase ${label}`}>
        +
      </button>
    </div>
  );
}

export type SegmentOption<T extends string> = { value: T; label: string; disabled?: boolean; title?: string };

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: SegmentOption<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex max-w-full flex-wrap gap-1 rounded-lg border border-line bg-wash p-1">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          disabled={o.disabled}
          title={o.title}
          onClick={() => onChange(o.value)}
          className={cn(
            "rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors disabled:cursor-not-allowed disabled:text-faint/70",
            value === o.value ? "bg-white text-ink shadow-card ring-1 ring-line" : "text-muted hover:text-ink",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

type Row = { id: number; key: string; value: string };

let rowSeq = 0;
const nextRowId = () => rowSeq++;

function toRecord(rows: Row[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const r of rows) if (r.key.trim()) out[r.key.trim()] = r.value;
  return out;
}

const sameRecord = (a: Record<string, string>, b: Record<string, string>) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Key/value rows (headers, variables). Rows are local so a half-typed row
 * (empty key) survives; the parent only sees complete pairs.
 */
export function KeyValueEditor({
  value,
  onChange,
  keyPlaceholder = "Key",
  valuePlaceholder = "Value",
  addLabel = "Add",
  keyPattern,
  label,
}: {
  value: Record<string, string>;
  onChange: (value: Record<string, string>) => void;
  keyPlaceholder?: string;
  valuePlaceholder?: string;
  addLabel?: string;
  keyPattern?: RegExp;
  label: string;
}) {
  const fromValue = (v: Record<string, string>): Row[] =>
    Object.entries(v).map(([key, val]) => ({ id: nextRowId(), key, value: val }));
  const [rows, setRows] = useState<Row[]>(() => fromValue(value));
  const [prev, setPrev] = useState(value);
  // Adopt outside changes (e.g. a version loaded into the editor).
  if (prev !== value) {
    setPrev(value);
    if (!sameRecord(toRecord(rows), value)) setRows(fromValue(value));
  }

  const update = (next: Row[]) => {
    setRows(next);
    const record = toRecord(next);
    if (!sameRecord(record, value)) onChange(record);
  };
  const keys = rows.map((r) => r.key.trim());

  return (
    <div className="space-y-2" role="group" aria-label={label}>
      {rows.map((row, i) => {
        const dup = row.key.trim() && keys.indexOf(row.key.trim()) !== i;
        const bad = row.key.trim() && keyPattern && !keyPattern.test(row.key.trim());
        return (
          <div key={row.id}>
            <div className="flex items-center gap-2">
              <TextInput
                aria-label={`${label} key ${i + 1}`}
                value={row.key}
                placeholder={keyPlaceholder}
                onChange={(e) => update(rows.map((r) => (r.id === row.id ? { ...r, key: e.target.value } : r)))}
                className={cn("flex-[2] font-mono text-[13px]", (dup || bad) && "border-coral-500/50")}
              />
              <TextInput
                aria-label={`${label} value ${i + 1}`}
                value={row.value}
                placeholder={valuePlaceholder}
                onChange={(e) => update(rows.map((r) => (r.id === row.id ? { ...r, value: e.target.value } : r)))}
                className="flex-[3] text-[13px]"
              />
              <IconButton label={`Remove ${row.key || "row"}`} onClick={() => update(rows.filter((r) => r.id !== row.id))}>
                <X size={15} />
              </IconButton>
            </div>
            {dup ? <p className="mt-1 text-[12px] text-coral-500">Duplicate key; only the last one is kept.</p> : null}
            {bad ? <p className="mt-1 text-[12px] text-coral-500">Use letters, digits and _ only.</p> : null}
          </div>
        );
      })}
      <button
        type="button"
        onClick={() => setRows([...rows, { id: nextRowId(), key: "", value: "" }])}
        className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[13px] font-medium text-ink-2 hover:bg-wash"
      >
        <Plus size={14} /> {addLabel}
      </button>
    </div>
  );
}

/** Tag input: Enter or comma adds, Backspace on empty removes the last chip. */
export function ChipsInput({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string[];
  onChange: (value: string[]) => void;
  placeholder?: string;
  label: string;
}) {
  const [draft, setDraft] = useState("");
  const add = (raw: string) => {
    const items = raw
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s && !value.includes(s));
    if (items.length) onChange([...value, ...new Set(items)]);
    setDraft("");
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      add(draft);
    } else if (e.key === "Backspace" && !draft && value.length) {
      onChange(value.slice(0, -1));
    }
  };
  return (
    <div className="flex min-h-9 flex-wrap items-center gap-1.5 rounded-lg border border-line bg-white px-2 py-1.5 focus-within:border-ink/30 focus-within:ring-2 focus-within:ring-brand-500/15">
      {value.map((chip) => (
        <span key={chip} className="inline-flex items-center gap-1 rounded-md bg-line-2 py-0.5 pr-1 pl-2 text-[12.5px] text-ink-2">
          {chip}
          <button
            type="button"
            onClick={() => onChange(value.filter((c) => c !== chip))}
            aria-label={`Remove ${chip}`}
            className="grid h-4 w-4 place-items-center rounded text-faint hover:bg-line hover:text-ink"
          >
            <X size={12} />
          </button>
        </span>
      ))}
      <input
        aria-label={label}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={onKey}
        onBlur={() => draft.trim() && add(draft)}
        placeholder={value.length ? "" : placeholder}
        className="h-6 min-w-[120px] flex-1 bg-transparent px-1 text-[13.5px] outline-none placeholder:text-faint"
      />
    </div>
  );
}

export function IconButton({
  label,
  onClick,
  children,
  className,
  disabled,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
  className?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      disabled={disabled}
      className={cn(
        "grid h-9 w-9 shrink-0 place-items-center rounded-lg text-faint transition-colors hover:bg-wash hover:text-ink disabled:pointer-events-none disabled:opacity-40",
        className,
      )}
    >
      {children}
    </button>
  );
}

/* Buttons sized for dense tool UI (the landing page buttons are larger). */
export const buttonClass = {
  primary:
    "inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-ink px-3.5 text-[13.5px] font-medium text-white transition-colors hover:bg-ink-2 disabled:pointer-events-none disabled:opacity-50",
  secondary:
    "inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-line bg-white px-3.5 text-[13.5px] font-medium text-ink transition-colors hover:bg-wash disabled:pointer-events-none disabled:opacity-50",
  danger:
    "inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-coral-500 px-3.5 text-[13.5px] font-medium text-white transition-colors hover:brightness-95 disabled:pointer-events-none disabled:opacity-50",
  ghost:
    "inline-flex h-9 items-center justify-center gap-1.5 rounded-lg px-3 text-[13.5px] font-medium text-ink-2 transition-colors hover:bg-wash hover:text-ink disabled:pointer-events-none disabled:opacity-50",
};

export function Badge({ children, tone = "neutral", className, title }: { children: ReactNode; tone?: "neutral" | "brand" | "warn" | "danger" | "info"; className?: string; title?: string }) {
  const tones = {
    neutral: "border-line bg-wash text-ink-2",
    brand: "border-brand-100 bg-brand-50 text-brand-800",
    warn: "border-amber-500/25 bg-amber-500/10 text-ink-2",
    danger: "border-coral-500/25 bg-coral-500/10 text-coral-500",
    info: "border-sky-500/20 bg-sky-500/10 text-sky-500",
  };
  return (
    <span title={title} className={cn("inline-flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11.5px] font-medium", tones[tone], className)}>
      {children}
    </span>
  );
}

export function OutcomeBadge({ outcome, live }: { outcome: string | null; live?: boolean }) {
  const key = live ? "in_progress" : (outcome ?? "in_progress");
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11.5px] font-medium",
        OUTCOME_TONE[key] ?? "border-line bg-wash text-ink-2",
      )}
    >
      {key === "in_progress" ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand-500" /> : null}
      {key === "in_progress" ? "Live" : humanize(key)}
    </span>
  );
}

/** Centered dialog; Escape and the backdrop close it. */
export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  wide,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  // Latest onClose without re-running the open effect (which moves focus).
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && close.current();
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const first = panel.current?.querySelector<HTMLElement>("[autofocus], input, textarea, select, button:not([data-close])");
    (first ?? panel.current)?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      previous?.focus?.();
    };
  }, [open]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/25 p-0 backdrop-blur-[2px] sm:items-center sm:p-6" onMouseDown={onClose}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onMouseDown={(e) => e.stopPropagation()}
        className={cn(
          "flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl border border-line bg-white shadow-float outline-none sm:rounded-2xl",
          wide ? "sm:max-w-[760px]" : "sm:max-w-[460px]",
        )}
      >
        <div className="flex items-start justify-between gap-4 border-b border-line-2 px-5 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-[16px] font-semibold text-ink">
              {title}
            </h2>
            {description ? <p className="mt-1 text-[13px] text-muted">{description}</p> : null}
          </div>
          <button
            type="button"
            data-close
            onClick={onClose}
            aria-label="Close"
            className="-mt-1 -mr-2 grid h-9 w-9 shrink-0 place-items-center rounded-lg text-faint hover:bg-wash hover:text-ink"
          >
            <X size={16} />
          </button>
        </div>
        {children ? <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div> : null}
        {footer ? <div className="flex flex-wrap justify-end gap-2 border-t border-line-2 bg-wash px-5 py-3">{footer}</div> : null}
      </div>
    </div>
  );
}

export function ErrorNote({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div role="alert" className={cn("rounded-lg border border-coral-500/25 bg-coral-500/[0.06] px-3 py-2.5 text-[13px] text-ink-2", className)}>
      {children}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-lg bg-line-2", className)} />;
}
