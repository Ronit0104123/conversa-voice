import { redirect } from "next/navigation";

/** The old operator dashboard now lives in the Studio. */
export default function DashboardPage() {
  redirect("/studio");
}
