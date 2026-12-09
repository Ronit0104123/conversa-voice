# Fine-tuning Smart Turn on your calls

Smart Turn decides when the caller has finished. Pipecat's v3.2 training
data is mostly synthetic speech, with Hindi about 5% of it (Hugging Face's
column statistics for `pipecat-ai/smart-turn-data-v3.2-train`), so Hinglish
callers who pause mid-sentence ("Mera address hai, matlab, … baarah, MG
Road") get cut off.
This kit retrains it with the turns your reviewers labelled, then you
benchmark it and switch an agent over. Nothing here runs during calls.

```
calls ─► flags ─► Review page ─► Smart Turn export ─► prepare ─► train (Modal, 1×L4)
                                         │                             │
                                         └──── benchmark (backend) ◄───┘ model.onnx
                                                     │
                                    agent editor: Turn model ─► calls
```

## 1. Collect labels

Make calls (real ones beat simulated ones: real phone lines, real
callers). Flags mark cut-offs and late ends; answer them on the Studio's
Review page. A few hundred reviewed turn ends from a few dozen callers is a
sensible first target: the held-out split is by call, so it needs enough
different callers to mean something.

Export: Review page → Smart Turn training set (tick "also add turns the
model got right"), or

```bash
cd backend
uv run python -m scripts.export_dataset smart-turn --out ../exports/cod-hi --auto
```

## 2. See where the current model stands

```bash
uv run python -m scripts.benchmark_smart_turn ../exports/cod-hi --split test
```

Cut-off rate (said "done" when the caller wasn't) and late rate (said "not
done" when they were) on the held-out calls, through Pipecat's own analyzer.
Replayed verdicts match the live ones within a few hundredths
(docs/ARCHITECTURE.md, "Smart Turn models"), so this is what calls get.

## 3. Train

Training uses [pipecat-ai/smart-turn](https://github.com/pipecat-ai/smart-turn)'s
own `train.py` (BSD-2), pinned to commit
`4e12f2bbef04e47c348836f57100885f6973a5ae`. It trains from `openai/whisper-tiny`; there is
no v3.2 checkpoint to resume from, so the mix is the public clips in your
languages (`hin,eng` by default: roughly 28% of the 271k-clip public set)
plus your examples, repeated `--repeat` times because they are few.

```bash
git clone https://github.com/pipecat-ai/smart-turn && cd smart-turn
git checkout 4e12f2bbef04e47c348836f57100885f6973a5ae
cp ../conversa-ai/training/smart_turn/{modal_train.py,prepare.py} .
pip install modal && modal setup

modal volume put conversa-smart-turn ../exports/cod-hi /exports/cod-hi
modal run modal_train.py --step prepare            # CPU; streams the 41 GB public set once
modal run --detach modal_train.py --step train --run-name cod-hi-1
modal volume get conversa-smart-turn \
  /output/cod-hi-1/final_model/exports/model_int8_static_calib1024.onnx cod-hi-1.onnx
```

`prepare` splits your examples by call (the same rule as the benchmark's
`--split test`), so `conversa-test` is calls the model never saw. It also
keeps the public test clips in your languages as `public-test`, to check
the model didn't get worse elsewhere. Both are scored during training.

Cost: `prepare` is a CPU job; `train` is one L4 GPU job (4 epochs, like
upstream) whose length scales with the mix. The mix size is in
`/datasets/stats.json` after `prepare`; check Modal's per-second prices
before starting.

To try `prepare` locally first (no GPU, no torch):

```bash
uv run --no-project --with datasets==4.4.1 --with soundfile \
  python prepare.py --ours ../exports/cod-hi --out data --languages ""
```

## 4. Compare, then switch

```bash
cp cod-hi-1.onnx ../conversa-ai/backend/data/models/smart-turn/
cd ../conversa-ai/backend
uv run python -m scripts.benchmark_smart_turn ../exports/cod-hi --split test
# one row per model: accuracy, cut off (of not-done), late (of done), F1, ms/turn
```

Switch an agent only if the cut-off rate drops without the late rate
climbing: agent editor → Turn-taking → Turn model. That saves a new agent
version, so the Quality page compares before and after on live calls.
