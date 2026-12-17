# Order voice evaluation · 16–17 December 2026 UTC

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
