"use client";

import { LoaderCircle } from "lucide-react";
import { useEffect, useId, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import type { AgentSummary, Campaign } from "@/lib/types";
import { useStudio } from "../StudioShell";
import { buttonClass, ErrorNote, Field, Modal, SelectInput, TextInput } from "../ui";

/** Name a campaign and pick its agent; contacts and settings come next, on its page. */
export function NewCampaignDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const uid = useId();
  const { handleError, navigate } = useStudio();
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [agentId, setAgentId] = useState("");
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || agents) return;
    let alive = true;
    api<{ agents: AgentSummary[] }>("/api/agents")
      .then((r) => {
        if (!alive) return;
        const active = r.agents.filter((a) => !a.archived);
        setAgents(active);
        setAgentId((current) => current || active[0]?.id || "");
      })
      .catch((e) => {
        if (!alive) return;
        setError(handleError(e));
        setAgents([]);
      });
    return () => {
      alive = false;
    };
  }, [open, agents, handleError]);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!agentId || !name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const campaign = await api<Campaign>("/api/campaigns", { method: "POST", body: { name: name.trim(), agent_id: agentId } });
      navigate(`/studio/campaigns/${encodeURIComponent(campaign.id)}`);
    } catch (err) {
      setError(handleError(err));
      setCreating(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New campaign"
      description="You'll upload contacts and set calling hours on the next screen."
      footer={
        <>
          <button type="button" onClick={onClose} className={buttonClass.secondary}>
            Cancel
          </button>
          <button type="submit" form={`${uid}-form`} className={buttonClass.primary} disabled={creating || !agentId || !name.trim()}>
            {creating ? <LoaderCircle size={14} className="animate-spin" /> : null}
            Create campaign
          </button>
        </>
      }
    >
      <form id={`${uid}-form`} onSubmit={create} className="space-y-4">
        <Field label="Name" htmlFor={`${uid}-name`}>
          <TextInput
            id={`${uid}-name`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="COD confirmations, 12 Dec"
            maxLength={120}
            autoFocus
          />
        </Field>
        <Field
          label="Agent"
          htmlFor={`${uid}-agent`}
          hint="Columns in your contact list fill the agent's {{variables}}, e.g. customer_name or order_id."
        >
          <SelectInput id={`${uid}-agent`} value={agentId} onChange={(e) => setAgentId(e.target.value)} disabled={!agents?.length}>
            {agents === null ? <option>Loading…</option> : null}
            {agents?.length === 0 ? <option value="">Create an agent first</option> : null}
            {agents?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </SelectInput>
        </Field>
        {error ? <ErrorNote>{error}</ErrorNote> : null}
      </form>
    </Modal>
  );
}
