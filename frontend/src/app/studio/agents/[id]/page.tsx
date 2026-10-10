import { AgentEditor } from "@/components/studio/editor/AgentEditor";

export default async function AgentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // Keyed so switching agents (e.g. after Duplicate) starts from a clean editor.
  return <AgentEditor key={id} agentId={decodeURIComponent(id)} />;
}
