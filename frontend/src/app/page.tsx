import { Footer } from "@/components/landing/Footer";
import { Hero } from "@/components/landing/Hero";
import { Nav } from "@/components/landing/Nav";
import { Platform } from "@/components/landing/Platform";

export default function Home() {
  return (
    <>
      <Nav />
      <main>
        <Hero />
        <Platform />
      </main>
      <Footer />
    </>
  );
}
