# Retraining the turn model: what is proven and what isn't

The landing page says: "A turn model retrained on your calls is benchmarked
against the current one. Only a better version goes live." This page is the
evidence for it. How it works is in [ARCHITECTURE.md](ARCHITECTURE.md), Smart
Turn.

## Status on 22 December 2026

- **The process works.** Retraining, the benchmark, the gate and going live are
  built, enforced on the call path and tested.
- **No retrained model has passed yet, so none is live.** The only recordings
  we have are simulated calls with 7 synthetic voices. That is too few callers
  to prove an improvement, and the gate says so.

## The benchmark

Trained on 1,491 pauses from 224 calls (4 voices) plus 2,933 public clips.
Settings were chosen on those voices. Then scored once on three voices it had
never heard, whose scripts it had never heard either: 128 calls, 746 pauses.

| | Judged right (balanced) | Cut the caller off | Answered late |
| --- | ---: | ---: | ---: |
| Current, unheard voices | 54.1% | 53.3% | 38.5% |
| Retrained, unheard voices | 74.1% | 23.2% | 28.6% |
| Current, public Hindi (684) | 87.9% | 21.5% | 2.6% |
| Retrained, public Hindi | 90.1% | 11.1% | 8.8% |
| Current, public English (600) | 93.5% | 8.7% | 4.3% |
| Retrained, public English | 93.3% | 7.4% | 6.0% |

The gain is 20 points, but its 95% interval over callers is −3.7 to +49.7. By
voice: Rehaan 40% to 90%, Madhur 53% to 73%, and **Arjun 47% to 44%**. Arjun's
script is one-word answers, and there the retrained model answers late on 53%
of finished turns, up from 5%.

**The gate was changed after this result, to be stricter.** It first resampled
calls and passed this model (interval +15.3 to +25.0). But the 128 calls are
four scripts repeated 32 times, so that interval was too narrow. It now
resamples callers and needs at least 10 unheard ones. Under that rule the model
fails `enough_data` and `better_on_unheard_callers`.

Replaying the same 128 calls whole, with the normal turn settings: cut-off
turns fell from 35% to 21%, and the mean wait from 1.16 to 1.01 s. With
one-word answers the median wait rose from 0.21 to 1.19 s. With pauses inside
an address, cut-offs stayed at 37%.

## Does the gate stop bad models?

- A model trained the same way on shuffled labels was refused. It scored 50% on
  unheard voices and lost 42 points on public Hindi. It did cut off fewer
  callers, which is why one check alone isn't enough.
- A full run through the database on 40 calls was refused for too little data,
  and the agent stayed on its version.
- 10 bugs were planted in the gate, one at a time, such as accepting a failed
  model, a swapped file or held-out callers in training. The tests caught all.

## Limits

- Simulated callers only. No real call and no reviewed label has been used. A
  model benchmarked on simulated calls is never run on calls.
- A web call has no phone number, so it counts as its own caller. If one person
  makes many web calls, the benchmark will trust them too much.
- Labels come from what the caller did next, so a caller who was cut off and
  gave up counts as finished.
- The gate covers models and suggested settings. Someone editing an agent's
  turn settings by hand is not stopped.
