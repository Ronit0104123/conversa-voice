import { CampaignDetail } from "@/components/studio/campaigns/CampaignDetail";

export default async function CampaignPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CampaignDetail key={id} campaignId={decodeURIComponent(id)} />;
}
