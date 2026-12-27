# Voice agent evaluation · 15 December 2026

For the latest results, see the [combined build verification](VOICE_LATENCY_2026-12-17.md#combined-build-verification), including the measured audible gaps, earlier failures and strict latency check.

## Scope

Live Deepgram recognition, Azure synthesis and OpenAI conversation models were exercised through the Pipecat test transport. The synthetic caller hears the agent's transcript and speaks real-time PCM. All saved agents used local demo tools. No external phone numbers were dialed and no stored agent versions or suite definitions were changed. Three WebRTC smoke runs used separate temporary databases. There was no real carrier, handset, room echo or human panel.

These totals count executions, including repeated inputs. Code changed during the investigation, including concurrent edits to the stress runner and call-ending behavior. Rows from different stages should not be combined into a release pass rate.

## Verification

| Test | Result |
| --- | --- |
| Backend with MongoDB | 440 passed, 15 warnings |
| Backend with MongoDB deliberately unreachable | 386 passed, 54 database tests skipped |
| API and WebRTC smoke | 38/38 on each of three runs. The last connected to audio in 1.71 s and answered typed input with audio in 1,367 ms. |
| Frontend | ESLint, TypeScript and Next production build passed. The existing metadataBase warning defaults social preview URLs to localhost. |
| Saved-agent text runs | 95/124 over four attempts per scenario across three versions |
| Starter template text runs | 184/206 across baseline, broad sweeps and targeted retries |
| Saved-agent voice runs | 34/47 including two pipeline or timeout errors |
| Additional audio work | 24 scripted calls, 34 short audio probes, 36 separate prerecorded ASR requests and 630 offline detector replays |

The latest complete template sweep passed 30/31. Order confirmation scored 13/13, leads 6/6, appointments 4/4, support 4/4 and restaurant reservations 3/4. The menu-only call took six turns against a five-turn limit. A two-repeat restaurant retest passed 7/8 and missed the same limit once. The tests keep that limit.

## Saved agents

| Version | Full voice sweep | Latest full text sweep | Voice failures in the full sweep |
| --- | ---: | ---: | --- |
| Conversa demo v9 | 9/11 | 9/11 | Reschedule classified as confirmed, English caller exceeded turn cap |
| Muskaan Dental receptionist v5 | 7/10 | 7/10 | Weekend booking incomplete, emergency exceeded turn cap, existing appointment classified as booked |
| Muskaan Dental frozen v1 | 6/10 | 6/10 | Cleaning, toothache booking, existing appointment, name spelling on the slow caller flow |

The full voice sweep used the runtime loaded when the sweep began. The saved suites check conversation outcomes. Passing them does not guarantee good audio. The receptionist passed all three targeted voice retries after the booking instructions changed. The frozen agent's existing-appointment retry still created a new booking. Keep it as a comparison agent. Verify original appointment handling before enabling a real booking integration.

The demo's four-call follow-up passed wrong recipient, English and prompt injection. A reschedule updated the right date but the substantive answer started about 35 seconds after the caller finished. Playback and the quiet period ran into the 45-second reply deadline. A later run passed rescheduling, wrong recipient and the OTP offer. Two more wrong-recipient trials exposed a silent TTS response and excessive turns. Three subsequent retries passed after the handling of fragmented answers changed. Explicit wrong-recipient phrases now bypass the order model. This limited English and Hindi phrase check cannot establish identity or cover every accent and transcription.

## Speech, interruptions and silence

- **Controlled probes.** The first 12 inputs covered clean speech, 450 ms and 1.6 s pauses, 8 kHz resampling, noise at 10 and 0 dB SNR, talking over the greeting, a short acknowledgment, a single digit, language switching, corrected digits and silence. Two clips had no reply within the six-second window. Counting only replies to the final fragment identified a third. Replaying the original caller audio after transcript filtering produced replies to all ten inputs requiring one. Splits still occurred in seven probes. A separate five-case run missed the PIN twice, including once with clean audio.
- **ASR in isolation.** Three prerecorded recognition settings on the same 12 inputs gave 36 requests. The 11 spoken clips had 87 normalized reference words and nine numeric entities. Hindi with and without numeral formatting both yielded 24.14% word error rate and 9/9 numeric matches. Multilingual yielded 26.44% and 8/9, missing the single digit. Transliteration and mixed scripts affect word error rate. Streaming speech still requires separate testing. At 0 dB the recognizer also confused “Green Park” with “Green Path”.
- **Barge-in.** On the same recorded interruption, agent audio stopped after 1,996 ms initially, 1,841 ms after the transcript change, and 884 ms after allowing explicit stop commands through the minimum word count. The new recording took 658 ms and a standalone “रुकिए” took 847 ms. The “हाँ” backchannel did not interrupt. Longer readouts still missed the one-second target in other trials. Probe timing uses turn-log speech spans. Scripted calls monitor playback directly.
- **Turn detection.** A local sweep used 35 clips and 18 combinations of VAD silence and Smart Turn wait, totaling 630 replays. On the 31 full calls, replaying the 145 measured turns with a 1 s Smart Turn wait gave the estimates below. A split is a diagnostic lead. Only actual overlap establishes that the agent spoke over the caller.

| Agent | 200 ms VAD stop, predicted cutoffs / median wait | 500 ms VAD stop, predicted cutoffs / median wait |
| --- | ---: | ---: |
| Demo v9 | 35 of 49 / 203 ms | 19 of 49 / 526 ms |
| Dental v5 | 32 of 53 / 201 ms | 14 of 53 / 522 ms |
| Dental v1 | 25 of 43 / 211 ms | 15 of 43 / 523 ms |

No global VAD setting changed. An isolated demo with 500 ms silence passed 7/10 scripted calls under the earlier cutoff heuristic. Greeting overlap, a paused address and cutting into the readout failed. The later runner measures actual overlap and uses a 3.5 s reply limit. Its results are not directly comparable to the earlier heuristic.

### Scripted calls at the saved settings

The ten-call sweep passed 6/10. A one-word refusal was respected but the final goodbye went unheard. The model spoke during a paused address. The agent took slightly more than one second to stop during a readout. After an initially silent caller one reply took 4.0 seconds. The other six cases passed, including a changed decision with a negation, short answers, a date request, and asking for repetition.

Two further scripted calls through the Studio runner reproduced a 1.2 s stop and speech 2.9 s into the paused address. The log showed Smart Turn ending the introduction “नया address है” before the first address value. The order pipeline now gives incomplete introductions up to 1.6 s to continue. Both subsequent trials avoided overlap, updated the address and confirmed the order. Both answered the address itself in about 1.92 s. One failed the separate latency check because the later confirmation took 4,027.7 ms to start. The stop threshold remains one second.

Across all phases, the 105 simulated voice exercises comprised 47 saved-suite calls, 24 scripted calls and 34 short probes. The 330 text simulations comprised 124 saved-suite and 206 template runs. A local results index without transcripts or recordings is in `backend/data/evals/diagnostics/2026-12-15.json` and is gitignored.

## Code changes to verify on future releases

- A successful HTTP response carrying an application rejection no longer counts as a completed tool action. The demo rejects mismatched order IDs, validates party sizes and gives an explicit completion instruction after rescheduling. Tool logging now counts a single invocation once.
- Voice and text callers wait for the last decision. The simulator rejects empty model replies and unfinished tool loops. Invalid scenario IDs, malformed patterns and nonsensical run settings are rejected before provider work. Relative dates use the agent's calendar. Studio preserves scripted behavior.
- Stale interim recognition results no longer interrupt a completed turn without new speech. Short spoken numbers survive the noise filter when backed by voice activity. Corrections that begin with a negative no longer act as sign-offs. When interruptions are enabled, explicit stop words bypass the word threshold.
- Two early probe processes wrote their reports but hung at interpreter shutdown. Sampling implicated native speech callback cleanup. The runtime releases callbacks before interpreter finalization, and bounded empty-stream retries never replay a partially delivered response. Follow-up probe processes exited normally.
- The starter order suite distinguishes common OTP warnings from solicitations. Existing saved suites retain their own rules, including any older regexes. Review a failing transcript before attributing it to the model.

## Reproduction

From `backend/`, use live credentials and a scratch database with demo-only tools. CLI reports land in `data/evals/`. Studio saves per-agent reports and test-channel call IDs. Synthetic probes deliberately disconnect after their measurement window. They are excluded from end-to-end completion rates.

```sh
uv run pytest -q
uv run python -m app.evals evals/stress/cod.yaml --voice --runs 1 --min-pass-rate 1
uv run python -m scripts.voice_stress --agent demo
for suite in cod_confirmation lead_qualification appointment_booking restaurant_reservations customer_support
do
  uv run python -m app.evals "evals/$suite.yaml" --runs 1 --min-pass-rate 1
done
```

Check the test call's caller channel, assistant channel, transcript, tool arguments and timestamps together. For an incorrect order, verify the final successful action as well as the model's post-call disposition. For a suspected interruption, distinguish caller speech, transcription arrival, VAD end, first actual agent sound and last agent sound.

## Reply delay · 16 December 2026

Goal: a median under 1.5 s from the caller stopping to the agent speaking,
with the same models. First pass below; see the 17 December update.

Measured on the simulated phone line: the last audible sound going into the
agent to the first audible sound coming out, on one clock. The scripted COD
suite (`evals/stress/cod.yaml`, 11 calls a round), live providers, two calls
at a time on a 2-vCPU host.

| | Original code (1 round) | This change, wait cap 0.8 s (3 rounds) |
| --- | --- | --- |
| Median | 2.11 s | 1.63 s (rounds: 1.60, 1.63, 1.73) |
| Replies under 1.5 s | 0 of 42 | 42 of 119 |
| Agent started while the caller was still going | 4 of 46 | 24 of 143 |
| Scenarios passed per round | 6 of 11 | 7 of 11 |

The default `smart_turn_max_wait_secs` is still 1.0; the runs above set 0.8 on
a throwaway agent.

- The turn log and the recording gave lower or different figures (a median of
  1.48 s in one round). The turn log starts the gap where VAD says the caller
  stopped and ends it at the first TTS frame, silent or not; the two
  recording channels can drift by a few hundred milliseconds. Use the line
  measurement for claims about delay.
- Talk-overs are more frequent. The scripted caller's voice pauses about 0.9 s
  between sentences, and a faster agent answers inside such a pause.
  `hello_over_greeting` and `pauses_in_address` failed in every round.
- OpenAI's priority tier gave no gain: median first token 775 ms against
  667 ms on the default tier (24 requests each, alternating).
- A real phone call adds the provider's and the network's delay to these
  figures.

## Reply delay · 17 December 2026

Added remembered clips, early pause, finished-sentence turn end and the
withdrawn-tool fix (see ARCHITECTURE.md §6). Same line measurement and suite.

| | Original (1 round) | 16 Dec, cap 0.8 s (3 rounds) | Remembered clips, cap 0.8 s (3 rounds) | All changes, default cap 1.0 s (3 rounds) |
| --- | --- | --- | --- | --- |
| Median | 2.11 s | 1.63 s | 1.46 s | 1.52 s |
| Replies under 1.5 s | 0 of 42 | 42 of 119 | 64 of 120 | 63 of 131 |
| Talk-overs | 4 of 46 (9%) | 24 of 143 (17%) | 17 (12%) | 17 (11%) |
| Scenarios passed | 6 of 11 | 7 of 11 | 21 of 33 | 21 of 33 |

- With the default cap the median is 1.52 s; the turn log reads 1.34–1.38 s.
  Run-to-run noise is about ±0.1 s.
- Where the time goes (median, all changes): caller end → VAD stop 165 ms,
  → turn confirmed 366 ms, LLM first token 729 ms, token → TTS 127 ms,
  TTS → heard 178 ms. The LLM's first token is the floor; neither the India
  endpoint, idle connections nor the priority tier lowered it.
- A shorter cap (0.6 s) did not help: the LLM became the bottleneck and
  talk-overs rose.
- Still failing: `hello_over_greeting` (answers in the caller's pause),
  `pauses_in_address` (answers inside long dictation pauses) and
  `cuts_in_on_readout` (stops 1.07–1.14 s after the caller cuts in; limit
  1.0 s, bound by Deepgram's ~1 s interim cadence). All three failed before
  these changes.
- No call went silent after the withdrawn-tool fix (it had once in 33 calls).

## Reply delay · 25 December 2026

Goal: a median under 1 s with the same models. Same simulated line and COD suite, one call at a time, 11 calls a round.

| | `main` (4 rounds) | "जी," when the caller waits (4 rounds) | Plus name-confirmed readout (4 rounds) |
| --- | --- | --- | --- |
| Median | 1.23 s | 1.04 s | 0.99 s (rounds: 1.12, 0.98, 0.99, 0.97) |
| Replies under 1 s | 71 of 169 | 86 of 174 | 86 of 167 |
| Scenarios passed | 40 of 44 | 37 of 44 | 40 of 44 |
| Calls with a talk-over | 0 | 1 | 3 |

- The bootstrap 95% interval for 0.99 s is 0.87–1.22 s, so the margin under 1 s is thin.
- None of the four talk-overs came from "जी,". All were ordinary replies during a sign-off.
- An earlier "जी," that also followed remarks and polite requests measured 0.89 s but talked over callers in 5 of 22 calls.
- No model swap helped from Singapore: first token p50 was 994 ms for GPT-4.1 mini, 1,070 ms on its priority tier, 1,123–1,144 ms for two newer OpenAI models and 1,567–2,525 ms for two Gemini Flash-Lite models (8 requests each).
- `saturday` and `nobody_home_thursday` fail on some Fridays: the model reads "Saturday" as the one after Thursday's delivery.
- No real phone calls were made. A phone network adds its own delay.
