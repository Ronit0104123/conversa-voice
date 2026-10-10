import { Capabilities } from "@/components/landing/Capabilities";
import { DemoCta } from "@/components/landing/DemoCta";
import { Faq } from "@/components/landing/Faq";
import { Footer } from "@/components/landing/Footer";
import { Hero } from "@/components/landing/Hero";
import { HowItWorks } from "@/components/landing/HowItWorks";
import { Nav } from "@/components/landing/Nav";
import { Pricing } from "@/components/landing/Pricing";
import { Providers } from "@/components/landing/Providers";
import { TurnTaking } from "@/components/landing/TurnTaking";
import { UseCases } from "@/components/landing/UseCases";

export default function Home() {
  return (
    <>
      <Nav />
      <main>
        <Hero />
        <Capabilities />
        <HowItWorks />
        <TurnTaking />
        <Providers />
        <UseCases />
        <Pricing />
        <Faq />
        <DemoCta />
      </main>
      <Footer />
    </>
  );
}
