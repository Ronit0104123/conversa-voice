import { QualityView } from "@/components/studio/quality/QualityView";

type SearchParams = Promise<{ agent?: string | string[] }>;

export default async function QualityPage({ searchParams }: { searchParams: SearchParams }) {
  const sp = await searchParams;
  const agent = Array.isArray(sp.agent) ? sp.agent[0] : sp.agent;
  return <QualityView key={agent ?? ""} initialAgentId={agent ?? null} />;
}
