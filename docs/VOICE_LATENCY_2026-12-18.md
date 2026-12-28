# Voice latency on 18 December 2026

We ran the stock cash-on-delivery agent against scripted Hindi and Hinglish callers, one call at a time. The callers can improvise after the script, so reply counts vary. The calls used live Deepgram Nova-3, Azure Swara and OpenAI GPT-4.1 mini, an isolated MongoDB database and local demo order tools. Some development tests ran alongside a voice sweep. No real orders or telephone numbers were used.

The primary measurement runs from the last audible caller sample to the first audible agent sample on the simulated line. It includes hold messages. The runner separately measures turns with detected speech. The target requires **both medians below 1,200 ms**, an audible response to every expected line and all call checks passing. Neither median describes the slowest calls or includes a mobile network.

| Sweep | Passing calls | Checks | Runner median (ms) | Line median (ms) | Line p95 (ms) | Replies below 1,200 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 8/11 | 91/94 | 1,458.5 | 1,479.2 | 2,963.7 | 18/43 |
| B | 8/11 | 89/94 | 1,001.9 | 1,255.5 | 2,215.1 | 21/43 |
| C | 11/11 | 93/93 | 1,008.5 | 1,059.8 | 1,773.4 | 23/40 |

- A prepared routine speech and started held inference on explicit order requests. Both Saturday scenarios failed the date check. One short answer took 33 seconds after a provider timeout and retry.
- B ran the transcript deadline alongside the acoustic model, allowed held inference during certain pauses and restricted the calendar to the delivery window. Three scenarios failed overlap checks and two of those also exceeded the reply limit.
- C included the extra dispute pause, date validation and an optional second model. Four proposals from Groq GPT-OSS 20B passed validation. The agent made seven final confirmations, two cancellations and two Saturday reschedules to 19 December. One confirmation followed an address update. The hold messages during the greeting interruption scenario and address update were already over 1,200 ms. Counting the later substantive replies leaves the median unchanged. The longest time to first audio was 2,070.4 ms.

The Groq option is off by default. Enabling it sends eligible conversation context and tool definitions to Groq. Only an explicit stock confirmation or delivery request after a complete readout can qualify, including a simple affirmative answering that question. The model must return exactly one matching tool call with the assigned order ID, action and applicable date. An invalid result, timeout or rate limit returns to the primary model. The final transcript, interruption, privacy and webhook checks still apply. The extra inference can add up to a second before fallback. Preparing extra stock clips can increase Azure usage.

## Sweep C measurements

| Scenario | Checks | Audible gaps (ms) |
| --- | ---: | --- |
| bare_no | 10 / 10 | 856.6, 1023.0, 1499.9, 468.3 |
| no_more_help | 9 / 9 | 677.0, 1293.4, 422.7 |
| asks_to_repeat | 8 / 8 | 1003.6, 910.2, 1101.5, 1585.0 |
| hello_over_greeting | 8 / 8 | 1295.7, 1433.4, 1569.3 |
| changes_mind_with_mat | 9 / 9 | 1219.0, 858.5, 1580.8, 447.0 |
| cuts_in_on_readout | 10 / 10 | 488.6, 1459.8, 1773.4, 1641.6 |
| silent_at_first | 7 / 7 | 1704.4, 1533.7, 866.6 |
| saturday | 9 / 9 | 825.7, 1087.4, 416.9 |
| nobody_home_thursday | 9 / 9 | 1715.5, 1562.7, 659.1 |
| pauses_in_address | 7 / 7 | 881.2, 463.2, 1912.2, 2070.4, 433.8 |
| one_word_answers | 7 / 7 | 879.0, 1032.1, 1117.2, 448.5 |

## Later sweeps (added 22 December)

Two more full sweeps ran after this report was written, both with the Groq option on. Neither passed every check.

| Sweep | Passing calls | Runner median (ms) | Line median (ms) | Line p95 (ms) | Failed checks |
| --- | ---: | ---: | ---: | ---: | --- |
| D (130523–131319) | 10/11 | 1,003.2 | 1,057.8 | 2,845.4 | a reply over 3.5 s |
| E (131557–132459) | 9/11 | 920.4 | 951.5 | 1,815.4 | talked over the caller in two calls; one order the caller disputed was confirmed |

Pooled, C, D and E give a line median of 1,028 ms (95% interval 949–1,208, resampling calls) and 30/33 calls passed. So C's 11/11 is not the typical result. Order handling, turn-taking and prompt code changed during and after sweep E, so none of these sweeps covers the final code. That was first swept on 25 December, below.

## Sweeps of the final branch code (added 26 December)

Three full sweeps of `perf/voice-under-1200` at `dcfdcf9`, GPT-4.1 mini only, Groq off. One call at a time, a fresh database per call. A call would have been redone if other processes used 0.35 cores or more; none did. `main` is the 44-call baseline measured hours earlier with the same method and load limit.

| Version | Calls passed | Line median (95% interval) | Line p95 | Calls with a talk-over |
| --- | ---: | ---: | ---: | ---: |
| `main` at `8d52716` | 43/44 | 1,208 ms (999–1,332) | 2,458 ms | 1 |
| This branch | 27/33 | 1,207 ms (1,022–1,418) | 1,921 ms | 5 |

**Decision: not merged at this commit.** The median is the same as `main` (difference −228 to +241 ms) and more calls failed (6/33 against 1/44, Fisher exact p = 0.04).

- **Four talk-overs at the goodbye.** The caller says "अलविदा, धन्यवाद!" or similar with a breath in the middle. `OrderTurnStopStrategy` holds a bare "धन्यवाद" but not a bare "अलविदा", so the instant goodbye plays over the rest. `main` has the same gap. This branch meets it more often because the agent said goodbye and stayed on the line in 10/33 calls, against 3/44 (p = 0.01). The farewell sentence added to `prompting.py` is the likely cause. That has not been tested on its own.
- **One talk-over after "order confirm कर दीजिए।"** The receipt started before the caller's "धन्यवाद।"
- **One wrong order change.** Deepgram heard "3rd day" in a turn that ended "Order confirm कर दो", and the model moved the delivery to Monday 28 December. No guard caught it: the date checks need a named weekday or an arrival question. `main` has no guard for this either. The mishearing did not occur in its 44 calls.

The Saturday reschedules were right in all 6 calls here and all 8 on `main`, so this run does not show a benefit from that fix.

### Retest after the fixes (rule written on 28 December, before any call)

The branch now includes `main` at `49e3d91` (PR #4) and three fixes for the faults above:

- The added farewell instruction is gone from the order prompt.
- A bare "अलविदा" waits 1.5 s of silence, as a bare "धन्यवाद" already did.
- If the caller says "confirm", a reschedule to a date nobody mentioned on the call is refused before it reaches the order system. Replayed over the 129 reschedules in saved reports, this refuses only the known wrong one.

The retest is the same 33 calls (11 scenarios, three times each), one at a time, repeated only for outside CPU load of 0.35 cores or more. It is compared with PR #4's 44 calls from 25 December. The branch may merge only if all of these hold:

1. At least 32 of 33 calls pass (PR #4 passed 42 of 44, 95.5%).
2. No wrong order change.
3. At most one call where the agent talks over the caller.
4. The median response is under 1,200 ms, and the 95% interval for the difference from PR #4 includes zero or favours the branch.

### Retest result (28 December, `bf22bd7`)

GPT-4.1 mini only, Groq off. All 33 calls ran under the load limit first time, so none was repeated.

| Version | Calls passed | Line median (95% interval) | Line p95 | Calls with a talk-over |
| --- | ---: | ---: | ---: | ---: |
| PR #4, now `main` (25 December) | 42/44 | 974 ms (877–1,173) | 2,050 ms | 2 |
| This branch | 31/33 | 928 ms (869–1,168) | 1,939 ms | 1 |

**The rule was missed by one call (31 passes, 32 needed). The project owner reviewed this result and chose to merge anyway on 28 December.** Rules 2 to 4 held: every order change was right, one call had a talk-over, and the median differs from PR #4 by −46 ms (−270 to +206).

- **One slow reply, 4.5 s.** After "address is right, confirm the order" the agent made two order updates and then replied late. Both updates were done about 1 to 3 s after the caller stopped, so much of the wait came after them, in the model or voice response. The same turn took 1.6 to 2.1 s in the other 6 calls of this scenario, here and on PR #4. The cause was not confirmed.
- **One talk-over.** The caller said "धन्यवाद, आपका भी दिन शुभ हो", paused for 1 s, then "नमस्ते". The goodbye started 0.2 s before "नमस्ते". `main` ends the turn on the same words.

The bare "अलविदा" talk-over did not recur. The date guard never fired, because the "3rd day" mishearing did not recur. It is covered by unit tests and the replay only. The two samples were taken on different days and are too small to separate 31/33 from 42/44 (Fisher exact p = 1.0).
