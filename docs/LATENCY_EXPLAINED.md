# How the reply delay was cut without touching the models

Deepgram, OpenAI and Azure run the models, so we can't make one request faster
by changing the model or its hardware. GPT-4.1 mini takes about 0.6–0.8 s to
its first token from our servers. But the caller doesn't hear a model. They
hear the gap between their last sound and our first sound, and much of that gap
was not inference: waiting to start, waiting in line, reconnecting, and silence.

## Results

Every number here was recomputed on 22 December from the saved reports, line
logs and recordings. Synthetic callers, 11 scripted order calls a sweep, live
providers. The clock runs from the caller's last audible sample to the agent's
first, on the simulated line. No phone network is included. Hold messages
("जी, एक second।") count as sound. Intervals are 95%, resampling whole calls.

| Build | Sweeps | Replies | Median | 95% interval | p95 | Calls passed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original code | 1 | 42 | 2,114 ms | 1,950–2,363 | 2,799 ms | not kept |
| Sections 1–4 below (PR #2, 1.0 s wait) | 3 | 131 | 1,523 ms | 1,426–1,717 | 2,543 ms | 21/33 |
| `main` on 18 December, with section 5 | 3 | 134 | 1,395 ms | 1,183–1,588 | 3,108 ms | 26/33 |
| 18 Dec working tree, with Groq | 3 | 125 | 1,028 ms | 949–1,208 | 1,970 ms | 30/33 |
| `main` on 25 December (`8d52716`) | 4 | 165 | 1,208 ms | 999–1,332 | 2,458 ms | 43/44 |
| `perf/voice-under-1200`, same day, no Groq | 3 | 126 | 1,207 ms | 1,022–1,418 | 1,921 ms | 27/33 |
| PR #4 (quick "जी," before slow replies), same day | 4 | 168 | 974 ms | 877–1,173 | 2,050 ms | 42/44 |
| The branch with PR #4 and fixes, 28 December | 3 | 128 | 928 ms | 869–1,168 | 1,939 ms | 31/33 |

The rows from 25 December on were run one call at a time with a check that
nothing else was using the CPU, so compare them with each other, not with the
rows above. The branch was first held back because it was no faster than `main`
and failed more calls. The gain in the last two rows comes from PR #4; the
branch itself adds order safeguards, not speed. Details are in `VOICE_LATENCY_2026-12-18.md`.

`main` is faster than the original by about 0.75 s (0.48–1.10). All of the
first three rows use the same models. The Groq row also had an optional second
model on (Groq GPT-OSS 20B, off by default) and is not a same-model result.

An earlier version of this page quoted 1,258 ms for the merged build. That was
one good sweep. Three later sweeps of the same code gave 1,456, 1,360 and
1,236 ms.

**What the median hides.** On `main`, half the replies never touch the LLM:

| Reply on `main`, from the turn log | Share | Median |
| --- | ---: | ---: |
| Fixed line, no LLM (readout, sign-off) | 50% | 821 ms |
| Receipt from code, LLM chose the action | 14% | 1,817 ms |
| LLM wrote it, no tool | 19% | 1,709 ms |
| LLM wrote it, tool turn | 17% | 2,066 ms |

With the original code every reply came from the LLM, at 2,077 ms without a
tool and 2,297 ms with one. After sections 1–4 those were 1,328 and 1,408 ms.
On `main` the easy turns became fixed lines, so what's left for the LLM is the
harder turns, and `main` also waits longer on some phrases to avoid talking
over people. So a reply the LLM writes takes 1.7–2.1 s, not 1.4 s.

## Where the time went

An ordinary turn before the work, from the caller's last sound:

    wait to be sure they stopped      0.2 s, or up to 1 s when Smart Turn was unsure (about 45% of turns)
    final transcript                  arrives 0.4–0.5 s after they stop
    LLM first token                   0.6–0.8 s, started only after both of the above
    LLM finishes the first sentence   0.38 s (median)
    Azure's first audio               0.1–0.2 s warm, 0.65–0.8 s when its connection had dropped
    silence at the start of the clip  0.15–0.2 s

Only the LLM and Azure lines are inference. The work was to overlap these
steps, stop paying for the others, and skip steps that weren't needed.

## 1. Start the LLM before the turn is over

This overlaps the largest block. [speculation.py](../backend/app/agents/speculation.py),
[early_pause.py](../backend/app/agents/early_pause.py)

- At 0.1 s of quiet, before the normal 0.2 s stop, Deepgram is asked to
  finalize and the LLM starts on the words heard so far.
- The reply is held inside the LLM service. Nothing reaches the voice.
- When the turn really ends, the final transcript is compared with the words
  the LLM was given. Same words: the held reply is released. Different: it is
  dropped and asked again. If the caller goes on, it is withdrawn.
- The comparison ignores punctuation but keeps Hindi vowel signs, because
  "है" and "हैं" are different words.
- A held reply that wants a tool never runs it. For the built-in order tool the
  proposed action can wait up to 1 s for the confirmed turn, then run without
  asking the LLM again.

The LLM takes as long as before, but it runs during time we were already
spending on being sure the caller had stopped. The price is LLM requests: 224
drafts for 134 replies on `main`, of which 73 were used.

## 2. Stop waiting longer than needed for the end of the turn

- **Deepgram's answer ends the wait.** Finals took 0.4–0.5 s but Pipecat's
  fallback fired at 0.35 s. The turn closed on half the words, and the rest
  opened a second turn that cut the reply and asked the LLM again (1.9–3.5 s).
  Now the finalize answer ends the turn, even when it is empty. The fallback is
  0.9 s and only covers a lost answer. A longer timeout made calls faster.
  [deepgram_stt.py](../backend/app/agent/deepgram_stt.py)
- **Smart Turn runs beside the transcript.** It takes 165–300 ms on two vCPUs
  and used to block the transcript queued behind it.
- **A finished sentence ends sooner.** Smart Turn calls many complete Hindi
  sentences unfinished. If the final transcript ends in `.`, `?`, `!` or `।`,
  the turn ends after 0.8 s instead of the full 1 s. A fragment, such as part
  of an address, still gets the full wait.
- **Short answers are detected.** The order template needs 0.1 s of speech
  instead of 0.2 s, so a quick "हाँ" is no longer missed.

## 3. Take the network and connections off the clock

- **Azure stays connected.** Pipecat stopped Azure whenever the caller spoke,
  even when it was silent, and that dropped the connection. Now it is stopped
  only during real speech, then warmed again with a silent request. On one test
  call first audio went from 758 to 234 ms and the median reply from 3.1 to
  2.5 s. [azure_tts.py](../backend/app/agent/azure_tts.py)
- **Deepgram's India endpoint.** Same model, about 0.1 s round trip instead of
  0.18–0.24 s, on every turn.
- **OpenAI's connection opens during the greeting**, with a metadata request
  that generates nothing.
- **The retry waits 3.25 s instead of 2.5 s.** Slow tool choices were being
  cancelled just before they answered, then started over.

## 4. Speak sooner once the words exist

- **First clause, not first sentence.** The first chunk ends at the first comma,
  colon or dash once it has two words. Waiting for the whole sentence cost a
  median 0.38 s. [first_clause.py](../backend/app/agent/first_clause.py)
- **Cut replies speak at once.** We stop a reply at its first question. The
  voice used to wait for the LLM to finish text we then threw away: a median
  0.6 s on those replies.
- **Remembered audio.** Fixed lines are synthesized at the start of the call,
  and short openings after first use. Saying them again skips Azure's
  0.15–0.2 s. [prepared_speech.py](../backend/app/agent/prepared_speech.py)
- **Leading silence is trimmed**, keeping 30 ms. This is worth only about 45 ms,
  since Azure sends that part faster than real time.
- **The hold line starts when the model names a tool**, about 170 ms before its
  arguments finish.

## 5. Skip inference that isn't needed

These apply to the stock order agent only.
[order_replies.py](../backend/app/agent/order_replies.py)

- Routine lines (the order readout after identity, repeating it, a sign-off)
  are matched as whole phrases and spoken from code. Anything extra in the
  sentence goes to the LLM.
- After the order API confirms success, the receipt is spoken directly. Before,
  the tool result went back for a second LLM round.
- The hang-up tool is hidden until the caller is done, so the model can't
  propose a hang-up that is refused and has to be generated again.
- The model still makes every order change.

## What didn't help

- Dropping the order id from the model's output saved 17.5 ms and forcing one
  tool at a time saved 21.5 ms, on eight samples each. Neither was kept.
- Synthesizing several clips at once played the wrong clip. It is one at a time
  now, and each clip's word boundaries are checked.
- Long holding phrases made fast tools slower: the answer queued behind them.

## What this doesn't show

- The median is not the tail. `main` has a p95 of 3.1 s, no better than the
  original code, and 56% of its replies take longer than 1.2 s.
- First sound is not always the answer. On the 11 order-tool turns the real
  reply took about 1.79 s at the median, and the combined address change and
  confirmation 7.56 s (17 December sweep).
- Per-step savings overlap, so they can't be added up. In live rounds,
  preparing the hold line saved about 100 ms (−30 to 377) and remembering
  openings about 70 ms (−57 to 202). Neither is certain on its own. The gain
  from section 5 (161 ms, −88 to 436) isn't either.
- Section 5 won't carry over to other agents. Expect sections 1–4 only: about
  1.5 s on this test, from 2.1 s.
- Replying faster exposes more early turn ends. A slow reply is often cancelled
  before anyone hears it. A fast one talks over the caller.
- No real phone calls have been measured.

Full runs: [16 Dec](LATENCY_2026-12-16.md), [17 Dec](VOICE_LATENCY_2026-12-17.md),
[18 Dec](VOICE_LATENCY_2026-12-18.md).
