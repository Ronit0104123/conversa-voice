"use client";

import { Menu, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Logo } from "@/components/ui/Logo";
import { cn } from "@/lib/utils";

const LINKS = [
  { href: "#pipeline", label: "Pipeline" },
  { href: "#playground", label: "Playground" },
  { href: "#turns", label: "Turn-taking" },
  { href: "#latency", label: "Latency" },
  { href: "#providers", label: "Providers" },
];

export function Nav() {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <header
      className={cn(
        "sticky top-0 z-50 bg-white/80 backdrop-blur-xl transition-[border-color] duration-300",
        scrolled || open ? "border-b border-line" : "border-b border-transparent",
      )}
    >
      <nav className="container-x flex h-16 items-center justify-between">
        <Link href="/" aria-label="Conversa home">
          <Logo />
        </Link>

        <div className="hidden items-center gap-1 md:flex">
          {LINKS.map((l) => (
            <a key={l.href} href={l.href} className="rounded-full px-3.5 py-2 text-[14px] font-medium text-muted transition-colors hover:text-ink">
              {l.label}
            </a>
          ))}
        </div>

        <div className="hidden items-center gap-2 md:flex">
          <a href="#try" className="rounded-full px-3.5 py-2 text-[14px] font-medium text-muted transition-colors hover:text-ink">
            Live demo
          </a>
          <Link href="/studio" className="btn-primary !px-4 !py-2.5 !text-[14px]">
            Open Studio
          </Link>
        </div>

        <button
          className="grid h-10 w-10 place-items-center rounded-full md:hidden"
          onClick={() => setOpen((o) => !o)}
          aria-label={open ? "Close menu" : "Open menu"}
          aria-expanded={open}
        >
          {open ? <X size={20} /> : <Menu size={20} />}
        </button>
      </nav>

      {open ? (
        <div className="border-t border-line bg-white md:hidden">
          <div className="container-x flex flex-col py-3">
            {LINKS.map((l) => (
              <a key={l.href} href={l.href} onClick={() => setOpen(false)} className="py-2.5 text-[16px] font-medium text-ink">
                {l.label}
              </a>
            ))}
            <a href="#try" onClick={() => setOpen(false)} className="py-2.5 text-[16px] font-medium text-ink">
              Live demo
            </a>
            <Link href="/studio" onClick={() => setOpen(false)} className="btn-primary mt-2">
              Open Studio
            </Link>
          </div>
        </div>
      ) : null}
    </header>
  );
}
