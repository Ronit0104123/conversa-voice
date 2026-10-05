import { Capabilities } from "@/components/landing/Capabilities";
import { CallReplay } from "@/components/landing/CallReplay";
import { DemoCta } from "@/components/landing/DemoCta";
import { Faq } from "@/components/landing/Faq";
import { Footer } from "@/components/landing/Footer";
import { Hero } from "@/components/landing/Hero";
import { HowItWorks } from "@/components/landing/HowItWorks";
import { Nav } from "@/components/landing/Nav";
import { Pricing } from "@/components/landing/Pricing";
import { Problem } from "@/components/landing/Problem";
import { RoiCalculator } from "@/components/landing/RoiCalculator";
import { Safety } from "@/components/landing/Safety";
import { Technology } from "@/components/landing/Technology";

export default function Home() {
  return (
    <>
      <Nav />
      <main>
        <Hero />
        <Problem />
        <Capabilities />
        <CallReplay />
        <HowItWorks />
        <Technology />
        <Safety />
        <RoiCalculator />
        <Pricing />
        <Faq />
        <DemoCta />
      </main>
      <Footer />
    </>
  );
}
