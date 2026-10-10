import { Capabilities } from "@/components/landing/Capabilities";
import { Faq } from "@/components/landing/Faq";
import { Footer } from "@/components/landing/Footer";
import { Hero } from "@/components/landing/Hero";
import { HowItWorks } from "@/components/landing/HowItWorks";
import { LatencyCalculator } from "@/components/landing/LatencyCalculator";
import { Nav } from "@/components/landing/Nav";
import { PipelineExplorer } from "@/components/landing/PipelineExplorer";
import { Playground } from "@/components/landing/Playground";
import { Providers } from "@/components/landing/Providers";
import { TurnTaking } from "@/components/landing/TurnTaking";
import { UseCases } from "@/components/landing/UseCases";

export default function Home() {
  return (
    <>
      <Nav />
      <main>
        <Hero />
        <PipelineExplorer />
        <Playground />
        <TurnTaking />
        <LatencyCalculator />
        <Capabilities />
        <Providers />
        <UseCases />
        <HowItWorks />
        <Faq />
      </main>
      <Footer />
    </>
  );
}
