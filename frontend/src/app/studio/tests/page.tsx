import { TestsView } from "@/components/studio/tests/TestsView";

type SearchParams = Promise<{ agent?: string | string[] }>;

export default async function TestsPage({ searchParams }: { searchParams: SearchParams }) {
  const sp = await searchParams;
  const agent = Array.isArray(sp.agent) ? sp.agent[0] : sp.agent;
  return <TestsView key={agent ?? ""} initialAgentId={agent ?? null} />;
}
