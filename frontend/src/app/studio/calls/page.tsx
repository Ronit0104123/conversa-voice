import { CallsView } from "@/components/studio/CallsView";

type SearchParams = Promise<{ agent?: string | string[]; call?: string | string[] }>;

const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) ?? null;

export default async function CallsPage({ searchParams }: { searchParams: SearchParams }) {
  const sp = await searchParams;
  const agent = first(sp.agent);
  const call = first(sp.call);
  // Link navigations with new params start fresh; in-page filters use history.replaceState.
  return <CallsView key={`${agent}:${call}`} initialAgentId={agent} initialCallId={call} />;
}
