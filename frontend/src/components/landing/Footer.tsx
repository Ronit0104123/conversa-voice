import Link from "next/link";
import { Logo } from "@/components/ui/Logo";

const COLS = [
  {
    title: "Explore",
    links: [
      ["Live demo", "#try"],
      ["Pipeline", "#pipeline"],
      ["Playground", "#playground"],
      ["Turn-taking", "#turns"],
      ["Latency budget", "#latency"],
    ],
  },
  {
    title: "Build",
    links: [
      ["Open Studio", "/studio"],
      ["Call logs", "/studio/calls"],
      ["How it works", "#how"],
      ["Use cases", "#use-cases"],
    ],
  },
  {
    title: "Project",
    links: [
      ["Providers", "#providers"],
      ["FAQ", "#faq"],
      ["Source on GitHub", "https://github.com/Ronit0104123/conversa-voice"],
    ],
  },
];

export function Footer() {
  return (
    <footer className="border-t border-line">
      <div className="container-x grid grid-cols-2 gap-10 py-14 md:grid-cols-[1.4fr_repeat(3,1fr)]">
        <div className="col-span-2 md:col-span-1">
          <Logo />
          <p className="mt-4 max-w-[300px] text-[14px] leading-relaxed text-muted">
            The platform for building voice agents. Choose the models, tune the turn-taking, connect your tools.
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
        <p>Built on Pipecat, the open-source voice agent framework.</p>
      </div>
    </footer>
  );
}
