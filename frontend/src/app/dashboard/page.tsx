import type { Metadata } from "next";
import { Dashboard } from "@/components/dashboard/Dashboard";

export const metadata: Metadata = {
  title: "Dashboard — Conversa",
  description: "Calls, outcomes, latency and bookings handled by Ava.",
};

export default function DashboardPage() {
  return <Dashboard />;
}
