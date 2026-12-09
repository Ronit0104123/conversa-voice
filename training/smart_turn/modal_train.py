"""
Fine-tune Smart Turn on Modal with Conversa's reviewed turns.

Runs inside a checkout of pipecat-ai/smart-turn (it uses that repo's
train.py, pinned in README.md), with this file and prepare.py copied in:

    modal volume put conversa-smart-turn ./my-export /exports/my-export
    modal run modal_train.py --step prepare               # CPU: build the data mix
    modal run --detach modal_train.py --step train --run-name cod-hi-1   # one L4 GPU
    modal volume get conversa-smart-turn /output/cod-hi-1/final_model/exports/model_int8_static_calib1024.onnx cod-hi-1.onnx

Upstream trains from whisper-tiny (there is no checkpoint to resume from),
so the mix is the public clips in our languages plus our examples repeated
--repeat times. Weights & Biases logging is off; to turn it on, give train()
`secrets=[modal.Secret.from_name("wandb-secret")]` holding WANDB_API_KEY.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import modal

APP = "conversa-smart-turn"
volume = modal.Volume.from_name(APP, create_if_missing=True)

# Same pins as upstream train_modal.py at the pinned commit.
image = (
    modal.Image.debian_slim()
    .apt_install("ffmpeg")
    .pip_install(
        "torch==2.9.0",
        "transformers[torch]==4.48.2",
        "datasets==4.4.1",
        "scikit-learn==1.6.1",
        "numpy==2.3.4",
        "librosa",
        "soundfile",
        "wandb",
        "torchaudio==2.9.0",
        "torchcodec==0.8.1",
        "onnx==1.19.1",
        "onnxruntime-gpu==1.23.2",
        "onnxscript==0.5.6",
        "onnx_ir==0.1.13",
        "ml-dtypes==0.5.4",
    )
    .add_local_python_source("logger", "train", "modal_metrics", "benchmark", "audio_utils", "prepare")
)

app = modal.App(APP)
DATA = "/data/datasets"


@app.function(image=image, cpu=8.0, memory=32768, volumes={"/data": volume}, timeout=6 * 3600)
def prepare(languages: str = "hin,eng", public_limit: int = 0, public_test_limit: int = 0, repeat: int = 4) -> dict:
    """Every export under /exports, split by call, mixed with public clips."""
    from pathlib import Path

    import prepare as prep

    exports = sorted(str(p) for p in Path("/data/exports").iterdir() if (p / "metadata.jsonl").is_file())
    if not exports:
        raise SystemExit("No exports in the volume: modal volume put conversa-smart-turn <export> /exports/<name>")
    langs = [x.strip() for x in languages.split(",") if x.strip()]
    stats = prep.run(exports, Path(DATA), langs, public_limit, public_test_limit, repeat)
    volume.commit()
    return {"exports": exports, **stats}


@app.function(image=image, gpu="L4", cpu=8.0, memory=32768, volumes={"/data": volume}, timeout=24 * 3600)
def train(run_name: str, epochs: int = 4) -> dict:
    """Upstream train.py on our mix, then its int8 quantization."""
    from datasets import load_from_disk

    import train as upstream

    os.environ.setdefault("WANDB_API_KEY", "disabled")  # upstream insists on one
    if os.environ["WANDB_API_KEY"] == "disabled":
        os.environ["WANDB_MODE"] = "disabled"

    tests = [p for p in (f"{DATA}/conversa-test", f"{DATA}/public-test") if os.path.isdir(p) and len(load_from_disk(p)["train"])]
    if not tests:
        raise SystemExit("Nothing to test on: no held-out calls and no public test clips. Export more calls or keep --languages.")
    upstream.CONFIG.update(datasets_training=[f"{DATA}/conversa-train"], datasets_test=tests, num_epochs=epochs)
    fp32 = upstream.do_training_run(run_name=run_name, output_dir="/data/output")
    volume.commit()
    int8 = upstream.do_quantization_run(fp32)
    volume.commit()
    return {"fp32": fp32, "int8": int8, "tests": tests}


@app.local_entrypoint()
def main(
    step: str = "all",
    run_name: str = "",
    languages: str = "hin,eng",
    public_limit: int = 0,
    repeat: int = 4,
    epochs: int = 4,
):
    if step in ("prepare", "all"):
        print(prepare.remote(languages=languages, public_limit=public_limit, repeat=repeat))
    if step in ("train", "all"):
        name = run_name or f"conversa-{datetime.now(timezone.utc):%Y%m%d-%H%M}"
        print(train.remote(run_name=name, epochs=epochs))
