import { ChevronDown } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const FAQS = [
  {
    q: "Which providers can I use?",
    a: "Speech-to-text: Deepgram Flux, Deepgram Nova-3 and Sarvam. Language models: gpt-oss on Ollama Cloud, Groq, OpenAI, Anthropic and Google. Voices: Sarvam Bulbul, Deepgram Aura-2 and Flux TTS, Cartesia, ElevenLabs and Inworld. You choose each one per agent, along with the model, language and voice.",
  },
  {
    q: "How fast does an agent respond?",
    a: "With the free default stack, replies start about 2 seconds after the caller stops talking, and most of that is the free language model. Paid low-latency models make it noticeably faster. Every call records latency split by end-of-turn, LLM and TTS, so you can measure the effect of each change instead of guessing.",
  },
  {
    q: "Can I bring my own API keys?",
    a: "Yes. Provider keys live in your deployment's environment, not inside agent configs, and the Studio shows which providers have a key. You pay providers directly at their own rates, and each call shows an estimated cost.",
  },
  {
    q: "Can my agent answer phone calls?",
    a: "Yes. Attach a phone number to an agent and inbound calls to that number reach it. Twilio is supported today, with Indian carriers such as Exotel and Plivo next. You can also test any agent in the browser without a number.",
  },
  {
    q: "How do agents connect to my systems?",
    a: "Through webhook tools. You describe a function and its parameters; when the model calls it, Conversa sends the arguments to your URL and gives your JSON response back to the model. After each call, an optional post-call webhook sends the transcript, stages, latency and usage to your system.",
  },
  {
    q: "What happens to call data?",
    a: "Transcripts, stage codes and metrics are stored in your Postgres database and shown in the call log. Audio isn't recorded unless you switch recording on. Audio and text pass through the speech and model providers you choose, under their terms, and the Studio and API are protected by an admin token.",
  },
  {
    q: "Which languages are supported?",
    a: "English works with every provider. For Hindi, Hinglish and other Indian languages, use Sarvam for speech-to-text and Sarvam Bulbul voices for speech, and tell the agent in its prompt which languages to reply in.",
  },
];

export function Faq() {
  return (
    <section id="faq" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x grid grid-cols-1 gap-12 lg:grid-cols-[0.8fr_1.2fr]">
        <Reveal>
          <p className="eyebrow">FAQ</p>
          <h2 className="h-section mt-3">Questions, answered.</h2>
          <p className="lead mt-5">
            Anything else?{" "}
            <a href="#demo" className="text-ink underline decoration-line underline-offset-4 hover:decoration-ink">
              Ask us directly
            </a>
            .
          </p>
        </Reveal>
        <Reveal delay={0.05} className="divide-y divide-line border-y border-line">
          {FAQS.map((f) => (
            <details key={f.q} className="group py-5 [&_summary::-webkit-details-marker]:hidden">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-6 text-[17px] font-medium text-ink">
                {f.q}
                <ChevronDown size={18} className="shrink-0 text-faint transition-transform duration-300 group-open:rotate-180" />
              </summary>
              <p className="mt-3 pr-2 text-[15px] leading-relaxed text-muted sm:pr-10">{f.a}</p>
            </details>
          ))}
        </Reveal>
      </div>
    </section>
  );
}
