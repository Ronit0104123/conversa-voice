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

Pooled, C, D and E give a line median of 1,028 ms (95% interval 949–1,208, resampling calls) and 30/33 calls passed. So C's 11/11 is not the typical result. Order handling, turn-taking and prompt code changed during and after sweep E, and the final code has had no complete live sweep. There is no sweep of it with the primary model alone.
