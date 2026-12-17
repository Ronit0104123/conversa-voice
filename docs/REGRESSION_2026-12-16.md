# Voice regression run · 16 December 2026

## Scope

Live OpenAI, Deepgram and Azure Speech calls ran through the Pipecat test transport, one voice call at a time. The agents used demo tools in a temporary MongoDB database. No phone numbers were dialed and no customer orders or calendars were changed. All timings are from synthetic callers on this machine.

The database available here did not contain the saved Conversa demo v9 or Muskaan Dental v1 and v5 agents or their per-agent suites. The runs used the starter templates and freshly seeded agents. The [15 December evaluation](VOICE_EVALUATION.md) remains the baseline for those saved versions. A result on a starter agent cannot certify a saved version.

## Local verification

| Check | Result |
| --- | --- |
| Backend with MongoDB | 501 passed, 16 warnings, no skips |
| Frontend | ESLint, TypeScript and the Next production build passed. The existing metadataBase warning remains. |
| API and WebRTC | 38/38 with a temporary admin token, mock providers and a separate database. Greeting audio began in 0.63 s. Reply audio began 1,092 ms after typed input. The transcript and stereo FLAC were retrievable. |

Two tests exposed races under load. The concurrent evaluation test now keeps its first request in flight until the second request returns. The playback overlap test advances a simulated clock on each poll and requires detection within one polling interval. The live checks still use wall-clock time, with the original one-second interruption and 3.5-second response limits.

The frontend dependency audit initially identified two critical, one high and eight moderate findings. Next.js and eslint-config-next were updated together from 16.3.8 to 16.5.2. Compatible transitive updates were recorded in the lockfile. After a clean install, npm audit reported zero findings.

## Live text evaluations

The latest full sweep passed **29/32**. An earlier sweep passed 32/32. Results vary between runs, and retries are reported separately. In an earlier 30/32 sweep, a confirmation mixed Romanized Hindi into the reply, and a menu inquiry took six turns against the limit of five. Review also found an unsupported implication that particular dishes were gluten-free. The revised prompts give a spoken Hindi example and direct dish-specific dietary questions to the kitchen.

| Starter suite | Latest full sweep | Local report under backend/data/evals/ |
| --- | ---: | --- |
| Order confirmation | 13/13 | cod_confirmation-20261216-164430.json |
| Lead qualification | 5/6 | lead_qualification-20261216-164520.json |
| Appointment booking | 5/5 | appointment_booking-20261216-164534.json |
| Customer support | 4/4 | customer_support-20261216-164547.json |
| Restaurant reservations | 2/4 | restaurant_reservations-20261216-164608.json |

The latest misses were all turn limits. The lead agent restarted its introduction after saving the appointment and used 14 turns against a limit of 12. The duplicate booking attempt was blocked. The menu and large-party calls each ran one turn over their limits. The revised instructions cover how to close a booked lead call and explain large-party limits. An explicit statement that the caller will call back later now counts as a sign-off. The follow-up lead suite passed 6/6 (lead_qualification-20261216-164722.json).

The restaurant follow-up passed 3/4 (restaurant_reservations-20261216-164738.json). The large-party case passed in four turns. The menu-only caller asked four separate dietary questions, then said goodbye. Including the greeting and goodbye, the agent used six turns against a limit of five. It made no reservation or unsupported dietary guarantee. The five-turn limit remains in place.

The existing-appointment scenario detected no duplicate tool call. The agent still offered a new booking in one transcript. After tightening the instructions and adding a check against that offer, a separate appointment sweep passed 5/5 (appointment_booking-20261216-121417.json). The test uses the salon demo. Review any directions to reception before deployment since the model can infer contact details the business has not provided.

The separate live audio test for an existing appointment passed with the salon demo. It made no calendar writes. Its local report is appointment_booking-20261216-122057.json.

## Scripted live calls

The first complete run passed 9/11 (cod_stress-20261216-120759.json). Both requested Saturday reschedules stored 19 December and produced the rescheduled disposition. The paused address was updated, but the agent spoke during the subsequent confirmation and one reply took 3,583 ms. The cancellation during a readout was correct but playback took 1,010 ms to stop.

A separate two-case retest passed the readout interruption. There was no overlap on the address call, but one response took 3,867 ms (cod_stress-20261216-121519.json). ASR had placed a comma at the end of a complete multi-part address. The longer wait for a trailing comma now applies only to an opening fragment.

The second sweep completed six calls before the process stopped during call seven. The five unfinished scenarios ran in two further batches on the same seeded agent. The combined result was **9/11**, with a median response of 2,466.7 ms and p95 of 3,510.6 ms. This includes the first completed attempt for each scenario and excludes targeted retries. The local index in backend/data/evals/diagnostics/scripted-2026-12-16.json combines the original CLI verdicts with the corresponding call records. Runtime changes continued during the investigation, so this is a coverage summary across batches.

| Scenario | Result |
| --- | --- |
| Greeting overlap | Confirmed, but the goodbye started after 3,510.6 ms |
| Interruption during order readout | Playback stopped in time and the order was cancelled, but the reply started after 3,655.1 ms. The duplicate cancellation prompted the additional order guard. |
| Paused address | Updated and confirmed without overlap. The slowest reply took 3,110.5 ms. |
| Both Saturday requests | Rescheduled to 19 December 2026 |
| Short refusal, no more help, changed decision, one-word replies, initial silence and repetition | All six passed |

Both separate timing retries passed. The greeting call's longest response took 3,000.4 ms (cod_stress-20261216-164601.json). The interrupted readout had a maximum of 2,836.9 ms and exactly one successful cancellation (cod_stress-20261216-164830.json). The full sweep still records the two timing failures.

## Speech diagnostics

The first full set of 13 controlled probes missed the isolated digit and measured a 1,358 ms stop during a wrong-number interruption. A later run recognized the digit and stopped in 590 ms for both interruption inputs. Reviewing the audio spans showed that an immediate callback question overlapped the second part of the wrong-number statement. The turn detector now allows time for that continuation and for corrections to partial phone numbers.

The last complete probe run (stress-20261216-121521.json) had 11/13 cases without diagnostic flags. Both stop inputs stopped playback within 584 ms and a short acknowledgment did not interrupt. All six address probes recovered Green Park and all six PIN digits. An 8 kHz address split into two turns without audible overlap. The wrong-number statement split into three turns with 435 ms of overlap during the callback question. Transcript review also caught the agent disclosing the product and price when the caller asked for English. The language request now repeats the identity question before the order model runs.

A four-probe follow-up had **no flags** (stress-20261216-164603.json). The full denial was handled in one turn with a goodbye, and playback stopped after 614 ms. A standalone stop command took 576 ms. The 8 kHz address stayed together. The only response to the language request was “Am I speaking with Rahul?”

For an independent recognition check, the same 13 caller tracks from stress-20261216-114952.json were sent to three prerecorded Deepgram Nova-3 settings, 39 requests in all. The 12 spoken clips contained 88 normalized reference words and 15 numeric entities. Silence was excluded from the word score.

| Recognition setting | Word error rate | Matching numeric entities |
| --- | ---: | ---: |
| Hindi | 25.00% | 15/15 |
| Hindi with numerals | 25.00% | 15/15 |
| Multilingual with numerals | 27.27% | 14/15 |

These scores describe prerecorded recognition. Streaming also depends on endpoint timing, transcript filtering and playback. A split turn warrants checking the caller and agent audio spans for actual overlap.

## Offline turn detection

The 11 scripted calls and 13 complete probes supplied 49 measured turns. All 24 recordings ran under 18 detector settings, for 432 replays with no skipped recordings. The existing 200 ms VAD stop and 1 s Smart Turn wait predicted 22 cutoffs and a median wait of 223 ms. The lowest-cost setting in the grid used 300 ms and 750 ms respectively, with 20 predicted cutoffs and a median wait of 298 ms. These estimates exclude live recognition and model latency. The small reduction in predicted cutoffs came with a longer median wait, so the global defaults remain unchanged. The local grid is in backend/data/evals/diagnostics/replay-2026-12-16.json.

## Runtime safeguards and limits

- Protected order prompts and greetings keep the stored delivery address private. Call variables remain available to the order integration. Explicit wrong-recipient answers block order actions, including queued requests checked after a denial. Phrase matching cannot authenticate a caller.
- The last successful order action determines disposition and the rescheduled date, including when analysis is unavailable. The demo rejects a reschedule to the existing date. A follow-up text run found that an unnecessary confirmation could overwrite the rescheduled status. The runtime now serializes changes for a call, keeps the original successful confirmation or cancellation when repeated, and treats a plain confirmation after rescheduling as already applied. A later cancellation still proceeds.
- The booking guard blocks a second booking within a call while a request is pending, after success, or after an uncertain result such as a timeout. A definitive rejection permits correction. Cross-call deduplication requires support from the calendar service.
- Azure synthesis can retry an empty stream once. A stalled partial response produces an error without replaying spoken material. Interruption handling preserves the agent's disabled-interruption setting and stricter word thresholds.
- Full live results are individual observations. Repeat the [evaluation procedure](VOICE_EVALUATION.md#reproduction) with copies of the original saved agents and demo tools before enabling real actions.
