"use client";

import { Check, LoaderCircle } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import type { AgentDetail, Template } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useStudio } from "./StudioShell";
import { buttonClass, ErrorNote, Field, Modal, Skeleton, TextInput } from "./ui";

/** Pick a template, name the agent, create it and open the editor. */
export function NewAgentDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { handleError, navigate } = useStudio();
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [templateId, setTemplateId] = useState("blank");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || templates) return;
    let alive = true;
    api<{ templates: Template[] }>("/api/templates")
      .then((r) => alive && setTemplates(r.templates))
      .catch((e) => {
        if (!alive) return;
        setError(handleError(e));
        setTemplates([]);
      });
    return () => {
      alive = false;
    };
  }, [open, templates, handleError]);

  const chosen = templates?.find((t) => t.id === templateId);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    const finalName = name.trim() || (chosen && chosen.id !== "blank" ? chosen.name : "") || "Untitled agent";
    setCreating(true);
    setError(null);
    try {
      const agent = await api<AgentDetail>("/api/agents", {
        method: "POST",
        body: { name: finalName, description: description.trim() || chosen?.description || "", template_id: templateId },
      });
      navigate(`/studio/agents/${encodeURIComponent(agent.id)}`);
    } catch (err) {
      setError(handleError(err));
      setCreating(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title="New agent"
      description="Start from a template; every setting can be changed afterwards."
    >
      <form id="new-agent" onSubmit={create} className="space-y-5">
        <fieldset>
          <legend className="mb-2 text-[13px] font-medium text-ink">Template</legend>
          {templates === null ? (
            <div className="grid gap-2 sm:grid-cols-2">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-[76px]" />
              ))}
            </div>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Template">
              {(templates.length ? templates : [{ id: "blank", name: "Blank agent", description: "Start from scratch.", category: "" } as Template]).map(
                (t) => {
                  const active = t.id === templateId;
                  return (
                    <button
                      key={t.id}
                      type="button"
                      role="radio"
                      aria-checked={active}
                      onClick={() => setTemplateId(t.id)}
                      className={cn(
                        "relative rounded-xl border p-3 text-left transition-colors",
                        active ? "border-ink/40 bg-white ring-2 ring-brand-500/15" : "border-line bg-white hover:border-ink/20",
                      )}
                    >
                      <div className="flex items-center gap-2 pr-6">
                        <p className="text-[14px] font-semibold text-ink">{t.name}</p>
                        {t.category ? <span className="text-[11.5px] text-faint">{t.category}</span> : null}
                      </div>
                      <p className="mt-1 line-clamp-2 text-[12.5px] leading-snug text-muted">{t.description}</p>
                      {active ? (
                        <span className="absolute top-3 right-3 grid h-5 w-5 place-items-center rounded-full bg-ink text-white">
                          <Check size={12} strokeWidth={3} />
                        </span>
                      ) : null}
                    </button>
                  );
                },
              )}
            </div>
          )}
        </fieldset>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="new-agent-name">
            <TextInput
              id="new-agent-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={chosen && chosen.id !== "blank" ? chosen.name : "e.g. Support line"}
              maxLength={120}
            />
          </Field>
          <Field label="Description" htmlFor="new-agent-desc" hint="Optional. Shown in the agent list.">
            <TextInput
              id="new-agent-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What this agent is for"
              maxLength={300}
            />
          </Field>
        </div>

        {error ? <ErrorNote>{error}</ErrorNote> : null}

        <div className="flex justify-end gap-2 border-t border-line-2 pt-4">
          <button type="button" onClick={onClose} className={buttonClass.secondary}>
            Cancel
          </button>
          <button type="submit" disabled={creating || templates === null} className={buttonClass.primary}>
            {creating ? <LoaderCircle size={15} className="animate-spin" /> : null}
            Create agent
          </button>
        </div>
      </form>
    </Modal>
  );
}
