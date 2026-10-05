import Link from "next/link";
import { Logo } from "@/components/ui/Logo";

const COLS = [
  { title: "Product", links: [["Live demo", "#try"], ["Capabilities", "#product"], ["Pricing", "#pricing"], ["Dashboard", "/dashboard"]] },
  { title: "Trust", links: [["Safety", "#safety"], ["HIPAA & BAA", "#faq"], ["How it works", "#how"]] },
  { title: "Company", links: [["Book a demo", "#demo"], ["FAQ", "#faq"]] },
];

export function Footer() {
  return (
    <footer className="border-t border-line">
      <div className="container-x grid grid-cols-1 gap-10 py-14 md:grid-cols-[1.4fr_repeat(3,1fr)]">
        <div>
          <Logo />
          <p className="mt-4 max-w-[300px] text-[14px] leading-relaxed text-muted">
            The AI front desk for healthcare. Every patient call, answered on the first ring.
          </p>
        </div>
        {COLS.map((c) => (
          <div key={c.title}>
            <p className="text-[13px] font-semibold text-ink">{c.title}</p>
            <ul className="mt-4 space-y-2.5">
              {c.links.map(([label, href]) => (
                <li key={label}>
                  <Link href={href} className="text-[14px] text-muted hover:text-ink">
                    {label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="container-x flex flex-col gap-2 border-t border-line-2 py-6 text-[13px] text-faint sm:flex-row sm:justify-between">
        <p>© {new Date().getFullYear()} Conversa. All rights reserved.</p>
        <p>Ava is an AI assistant and does not provide medical advice. In an emergency, call 911.</p>
      </div>
    </footer>
  );
}
