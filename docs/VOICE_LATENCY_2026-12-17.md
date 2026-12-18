# Order voice evaluation · 16–17 December 2026 UTC

The [combined build](#combined-build-verification) passed 93/93 checks across 11 scripted calls. The median first sound on the simulated line was **1,257.9 ms**. The runner median was **1,152.7 ms**. These figures include one hold message. The p95 on the simulated line was 2,707 ms.

## Before combining the implementations

Three consecutive sweeps passed all 11 scripted calls. Their median times to first audio were **1,128.1 ms, 928.2 ms and 1,242.8 ms**. The last run was 31% faster at the median than the baseline. The independent recording estimate was **1,405.5 ms** in that run. The sub-1.3-second result applies to the evaluation runner's median. Audible gaps, tail latency and time to a completed order update can be longer.

## What the target covers

The release check requires every scenario and every check to pass, plus a pooled median below 1,300 ms. The timing is the existing voice runner's interval from detected end of caller speech to the first agent audio, including any request to wait. Each sweep uses one first attempt per scenario, across sequential batches. The checker rejects missing, repeated or unmeasured calls and mixed agent versions. It counts slow replies from failed calls too.

The stereo column estimates audible gaps directly from the two recording channels. It includes short answers missed by live voice detection. It treats samples at or above 300 counts in 16-bit audio as active, groups pauses up to 250 ms and discards groups containing at most 2 ms of active samples. It matches the last intervening caller sound to the next agent phrase, skipping the initial greeting. Phrase boundaries can split or merge, and the two channels can drift. Use the audio overlap checks for interruptions.

| Sweep | Passed | Replies | Median ms | p95 ms | Max ms | Stereo median ms (gaps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | 10/11 | 37 | 1799.7 | 3216.5 | 3230.9 | 2141 (44) |
| A | 9/11 | 36 | 1467.8 | 3292.5 | 3898.8 | 1874 (43) |
| B | 10/11 | 37 | 1530.7 | 3035.0 | 3309.9 | 1835.5 (44) |
| C | 10/11 | 40 | 1354.3 | 2726.7 | 2885.0 | 1785 (47) |
| D | 8/11 | 37 | 1331.8 | 2623.2 | 3825.2 | 1653 (42) |
| E | 10/11 | 40 | 1122.8 | 2935.9 | 2937.9 | 1345.5 (44) |
| F | 11/11 | 39 | 1128.1 | 2910.7 | 3188.2 | 1348 (43) |
| G | 11/11 | 41 | 928.2 | 2686.4 | 2782.8 | 1306 (45) |
| H | 11/11 | 41 | 1242.8 | 2779.0 | 2999.4 | 1405.5 (44) |

The [baseline](LATENCY_2026-12-16.md) and A–D used eval-cod v1. E onward used eval-cod-fast v1, an isolated copy with speech start set to 100 ms instead of 200 ms. The saved original is unchanged. Both use Deepgram Nova-3, OpenAI GPT-4.1 mini and Azure Swara. Calls used synthetic callers, in-process demo tools and an isolated MongoDB instance. No real phone calls or customer orders were involved.

The 11 scenarios, caller script, playback checks and thresholds stayed fixed during A onward. The agent must start each measured reply within 3.5 seconds and stop within one second when deliberately interrupted. The synthetic caller may improvise after scripted lines, which affects the number of replies and the difficulty of sign-offs. The first two calls of C overlapped a separate diagnostic job. All other sweeps ran one voice call at a time.

## Failures kept in the results

- A had an overlap on a repeat request and a slow reply in the Thursday scenario. B interrupted the caller after a self-introduction. C overlapped the second half of a thank-you.
- D had two late continuations during farewells. In the repeat scenario, the model requested both an update and a hangup, delaying speech to 3,825 ms.
- E passed the median threshold but spoke during a pause between thanks and goodbye. It failed the combined check.

## Latest voice run H

All 93 checks passed. There were seven final confirmations, two cancellations and two Saturday reschedules to 19 December. One confirmation followed the requested address update. The address retained the flat number, society, landmark, locality and city. The refusal and the disputed order both ended in cancellation. This is a test of the stock order flow with synthetic callers. It does not certify real telephone round trips or previously saved production agents.

| Scenario | Passed checks | Successful writes | All runner timings in ms |
| --- | ---: | --- | --- |
| bare_no | 10/10 | cancel | 1032.6, 1233.4, 1553.5, 1728.4, 705.2 |
| no_more_help | 9/9 | confirm | 653.3, 1833.6, 646.9 |
| asks_to_repeat | 8/8 | confirm | 933.2, 822.4, 2999.4 |
| hello_over_greeting | 8/8 | confirm | 790.2, 1785.5, 2705.6 |
| changes_mind_with_mat | 9/9 | confirm | 877.8, 1778.9, 1733.3, 588.1 |
| cuts_in_on_readout | 10/10 | cancel | 802.6, 1725.7, 581.2, 2779.0 |
| silent_at_first | 7/7 | confirm | 1900.2, 569.4 |
| saturday | 9/9 | reschedule | 937.7, 1964.8, 2541.8, 637.1 |
| nobody_home_thursday | 9/9 | reschedule | 1498.4, 2286.2, 1487.9 |
| pauses_in_address | 7/7 | update_address, confirm | 649.5, 784.6, 2647.5, 2970.8, 1358.5 |
| one_word_answers | 7/7 | confirm | 934.7, 2331.8, 1242.8, 572.9, 646.2 |

21 of 41 measured replies began in under 1,300 ms. The slowest was 2,999.4 ms. There were three hold messages. To estimate the wait for a substantive answer, the turn log uses the next separate speech span after a logged hold, before the caller speaks again. The median was 1,300.5 ms across 42 paired spans. This includes a response after an idle prompt omitted by the runner. On 12 turns involving an order tool the estimated median was 2,308.5 ms. The slowest was 6,655 ms for the combined address update and confirmation. The second speech span can itself start with an acknowledgment.

F and G ran the same code. Review of G found a repeated yes followed by a confirmation where the model added an unsupported relative day. H uses the verified receipt for that case and asks for identity if the caller starts by dictating a number. It also shortens the initial padding on the Swara voice with [Azure SSML](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure#add-silence). Four paired syntheses shortened the lead-in by 45 ms with the same word boundary counts. The full sweep varied more than that difference.

## Changes and limits

- Short speech was slow when the recognizer heard a word and the voice detector missed it. On C's 11 recordings, offline Silero replay missed 11 audible fragments with the original six-frame start and one with a three-frame start. The new stock order template sets the latter. The end-of-speech setting stays at 200 ms and the two-word interruption rule remains in place. An existing saved agent retains its own configuration.
- The order agent waits through likely continuations, including a standalone thank-you and a short address fragment. New speech cancels the pending stop. A brief completed sign-off can still receive a quick response.
- The standard order script can repeat a fully delivered readout, ask for a cancellation reason or clarify a refusal. It checks wrong-recipient statements first. An acknowledgment alone is never a tool decision.
- The model still chooses all writes. A decision followed by thanks no longer offers a simultaneous hangup. The built-in demo can speak a receipt immediately on verified success, including a matching saved date for reschedules. A custom order endpoint retains its own response flow.
- Two small paired experiments with eight synthetic decisions each saved only 17.5 ms by omitting the order ID from model output and 21.5 ms by forcing serial tool generation. Neither change was adopted.

## Other evaluations

- The first full text evaluation passed 32/32. The next passed 31/32. The restaurant menu caller exceeded five turns. A follow-up exposed an unsupported manager callback offer. The revised restaurant script sets limits on taking phone numbers and describing dietary menus, with new negative checks for invented callbacks. The original turn limits remain in place.
- All 13 speech probes passed on F. The next run flagged a repeated digit in a number correction. The six-case follow-up captured the correction correctly and asked for identity. It flagged a split English-language request, with a single response asking for identity. The two deliberate interruptions stopped playback in 615 and 608 ms. The acknowledgment did not interrupt. Reports are `stress-20261217-000141.json`, `stress-20261217-001747.json` and `stress-20261217-063909.json`.
- All 38 API and WebRTC smoke checks passed with mock providers. The real-time metrics above use live providers.
- The final live text sweep passed **32/32** on 17 December. Local reports for appointments, order confirmation, support, leads and restaurant reservations end in 064222, 064459, 064526, 064620 and 064646 UTC respectively. Each scenario ran once. This sweep includes the final restaurant prompt and the broader English sign-off for thanking the agent for their help. Those changes followed H. No caller in H used that new sign-off.
- The MongoDB-backed test run passed 619 tests with 17 warnings. Frontend lint, TypeScript and the production build passed with the existing metadataBase warning. These results describe the branch based on e2a699b. A separate latency implementation landed on main afterward. Its simulated line timings and the runner timings here have different endpoints and should be reported separately.

## Reproduction

Run in the backend directory with live provider access, a scratch database, recording enabled and an isolated copy of the current stock order template. The sample agent ID is local to this evaluation. These commands use provider credits.

```sh
export VOICE_TEST_CONCURRENCY=1
python -m pytest -q
python -m app.evals evals/stress/cod.yaml --voice --agent eval-cod-fast --runs 1 --min-pass-rate 1
python -m scripts.voice_stress --agent eval-cod-fast
for suite in evals/*.yaml; do python -m app.evals "$suite" --runs 1 --min-pass-rate 1; done
```

For the exact H sweep, run the following from the same directory. A single report covering all scenarios also works. The voice reports and recordings stay local and are ignored by Git.

```sh
python -m scripts.check_voice_latency evals/stress/cod.yaml --recordings data/recordings \
  data/evals/cod_stress-20261217-002500.json data/evals/cod_stress-20261217-002747.json \
  data/evals/cod_stress-20261217-003056.json data/evals/cod_stress-20261217-003326.json
```

The original reports follow the pattern `backend/data/evals/cod_stress-<timestamp>.json`.

| Sweep | Report timestamps in UTC |
| --- | --- |
| Baseline | 20261216-181616, 20261216-181734, 20261216-182101, 20261216-182412, 20261216-182645 |
| A | 20261216-185229, 20261216-185552, 20261216-185928, 20261216-190158 |
| B | 20261216-225932, 20261216-230241, 20261216-230551, 20261216-230819 |
| C | 20261216-231424, 20261216-231804, 20261216-232126, 20261216-232355 |
| D | 20261216-232709, 20261216-233000, 20261216-233221, 20261216-233501 |
| E | 20261216-233804, 20261216-234103, 20261216-234348, 20261216-234614 |
| F | 20261216-235345, 20261216-235633, 20261216-235857, 20261217-000139 |
| G | 20261217-000938, 20261217-001228, 20261217-001517, 20261217-001744 |
| H | 20261217-002500, 20261217-002747, 20261217-003056, 20261217-003326 |

## Combined implementation · 17 December 2026

The combined build uses Deepgram Nova-3, GPT-4.1 mini and Azure Swara with the stock COD template. Each scripted voice test runs alone against isolated MongoDB and the in-process order handler. The simulated caller can improvise once its scripted lines run out. No calls were placed to real telephone numbers.

### How to check the result

The runner measures from the detected speech boundary to the first agent audio frame. It can miss a short answer. The scripted transport also timestamps PCM on one monotonic clock. It pairs the last caller sample at or above 300 in absolute 16-bit amplitude with the first agent sample meeting that threshold, using sample offsets within each frame. A pause inside a scripted line resets the measurement when the caller continues. The greeting and optional pickup speech are excluded. The overlap and interruption checks still grade the entire line.

The optional `--require-line` check requires both medians below 1,300 ms, all scenarios and checks passing, and a positive audible delay for every expected caller line. It rejects missing timings. Hold messages count as first sound. The separate recording estimate can drift because it uses two recorded channels. These measurements exclude telephone network delay.

### Combined build verification

On merge commit `ea65779`, the final 11 calls passed all 93 checks. Every expected caller line received an audible reply. The unchanged limits were 3.5 seconds for each runner response and one second to stop for a deliberate interruption.

| Measurement | Count | Median | p95 | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Runner | 41 | 1,152.7 ms | 2,293.8 ms | 2,803.3 ms |
| Simulated line | 42 | 1,257.9 ms | 2,707.0 ms | 2,807.4 ms |
| Stereo recording estimate | 44 | 1,192.5 ms | — | 2,780 ms |

22 of 42 audible replies began in under 1,300 ms. A single hold message preceded the combined address update and confirmation. The next speech span began about 7.56 seconds after the caller stopped. Across the 11 order tool turns, the median wait for the substantive reply was about 1.79 seconds, estimated from the turn log by skipping a logged hold and using the next speech span before the caller spoke again.

The agent made seven final confirmations, two cancellations and two reschedules to Saturday, 19 December. In the address scenario the successful address write retained the flat, society, landmark, locality and city and preceded the confirmation. We transcribed the recorded agent channel separately with Deepgram for all 11 calls and checked the spoken outcomes against the successful writes. No mismatched playback or dropped-word warnings appeared in this sweep. This was a single passing live sweep with synthetic callers. Timing and improvised exchanges vary between runs.

| Scenario | Checks passed | Successful order actions | Audible gaps in ms |
| --- | ---: | --- | --- |
| bare_no | 10/10 | cancel | 857.8, 1172.6, 1771.4, 1676.3 |
| no_more_help | 9/9 | confirm | 451.5, 2310.3, 441.3 |
| asks_to_repeat | 8/8 | confirm | 972.8, 873.6, 1485.5, 1640.3, 437.5 |
| hello_over_greeting | 8/8 | confirm | 1587.1, 1427.5, 592.8 |
| changes_mind_with_mat | 9/9 | confirm | 1272.8, 991.0, 1430.6, 463.2 |
| cuts_in_on_readout | 10/10 | cancel | 558.8, 2090.2, 1824.7, 431.8 |
| silent_at_first | 7/7 | confirm | 2769.0, 1522.8, 1717.8 |
| saturday | 9/9 | reschedule | 843.1, 2707.0, 1673.4, 535.7 |
| nobody_home_thursday | 9/9 | reschedule | 2807.4, 1897.1, 1036.8 |
| pauses_in_address | 7/7 | update_address, confirm | 862.1, 788.9, 1840.7, 2304.6, 564.9 |
| one_word_answers | 7/7 | confirm | 862.8, 1815.0, 1243.0, 448.0 |

All 13 audio probes passed again after the playback fix. The process received a termination signal after four completed probes. Those results are in `stress-20261217-182006.json`. The nine remaining cases ran separately in `stress-20261217-182200.json`. Both reports are disjoint. Interruption and stop-command times were 613 ms and 602 ms. A short acknowledgment did not interrupt the agent.

Run the strict check from `backend` with the local reports and recordings from this sweep.

```sh
python -m scripts.check_voice_latency evals/stress/cod.yaml --require-line --recordings data/recordings \
  data/evals/cod_stress-20261217-181205.json data/evals/cod_stress-20261217-181445.json \
  data/evals/cod_stress-20261217-181748.json data/evals/cod_stress-20261217-182004.json
```

For a new sweep, use an isolated copy of the stock COD agent, with recording enabled and live provider credentials. Run `VOICE_TEST_CONCURRENCY=1 python -m app.evals evals/stress/cod.yaml --voice --agent eval-cod-fast --runs 1 --min-pass-rate 1` and pass its report to the same checker. The checker also accepts non-overlapping batches for the same agent version and model. Raw audio and transcripts stay outside version control.

### Earlier attempts

- The first combined sweep passed 10/11 calls and 92/93 checks. The runner median was 1,074.8 ms, p95 was 2,290.8 ms and the stereo estimate was 1,119 ms. A 3,504.6 ms reply after an address change exceeded the 3,500 ms limit. The model had to select the same two tools again. The built-in order handler now waits briefly for a matching final transcript and Pipecat release before executing an already selected action. The first address retest passed at 3,108.3 ms for that turn.
- The next sweep also passed 10/11. A reply interrupted a caller after they repeated an order dispute. The next interruption test passed after adding a continuation pause. A subsequent address test exposed an unrecognized readback acknowledgment and a 3,887.2 ms reply. Short readback affirmations now have the existing 2.1-second continuation window, which cancels when the caller continues. An acknowledgment alone cannot confirm the order.
- Earlier voice report timestamps, in UTC on 17 December, were 171318, 171607, 171854, 172113, 172533, 172818, 173122, 173421, 173633 and 173919. The code changed during the investigation.
- The next full sweep (174202, 174841, 175219, 175506) passed 10/11 with a runner median of 1,048 ms and simulated line median of 1,090 ms. The readback passed. A long bilingual thank-you led to speech in the pause before “Goodbye.” The continuation rule now allows for longer courtesy phrases while excluding questions, explicit decisions and complete sign-offs.
- The five live text suites passed 32/32, then 31/32 twice. Both misses were the five-turn limit for the restaurant menu question. The template now explains what the kitchen must verify. The hangup guard accepts a complete thanks and decision to ask in person, while a follow-up question keeps the call open. The latest text run passed 32/32 with 162 checks. Its reports cover appointment booking (173336), COD (173516), support (173542), lead qualification (173645) and restaurant reservations (173711).
- The readback and closing changes affect voice turn detection. The backend passed 679 tests with MongoDB required. All 38 mock API and WebRTC smoke checks, frontend lint, TypeScript and the production build passed.
- All 13 live audio probes in `stress-20261217-174204.json` returned no errors or diagnostic issues. A deliberate interruption stopped playback in 622 ms and a stop command in 575 ms. A short acknowledgment did not interrupt speech. The wrong recipient heard a goodbye and the English-language request got an identity question in English.
- The following sweep (175745, 180037, 180330, 180558) passed 93/93 checks but missed the latency goal. Its runner median was 1,432.3 ms and its line median was 1,510.7 ms. We then tried preparing the stock readout and two generic receipt clips ahead of playback.
- A trial with concurrent synthesis was stopped because the audio for a hold message played in place of the readout. That trial is excluded. The spare synthesizer now prepares one request at a time and checks the returned word boundaries against the requested text before caching. An unverified clip falls back to live synthesis. The personalized readout stays in memory for that call only. Preparing these clips can increase Azure usage if a call ends before playback.
