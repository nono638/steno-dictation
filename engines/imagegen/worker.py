"""Image worker (Z-Image-Turbo, Apache 2.0). Started by steno_dictation.imagegen; protocol in
engines/_worker.py.

ops:
  hello                                   -> {engine, device}
  prepare  prompts=[...]                  turns prompts into embeddings, on the CPU
  generate items=[{prompt, out, width?, height?, seed?}], steps
           writes each image (PNG) to `out`

Every computer draws the same way, low memory first (2026-11-03: about 3 GB of graphics memory
instead of 13, about the same speed; docs/findings/2026-11-03-gpu-compatibility.md). The
pictures are a nice extra, so they mustn't need a big card:
- the text encoder (7.5 GB) stays off the GPU: ``prepare`` runs it on the CPU, then frees it;
- the transformer is stored as fp8 (half the size in RAM, computed as bf16);
- one transformer block at a time goes to the GPU, the next loading ahead of use (streams);
- the VAE decodes in tiles.
"""

import gc
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _worker import claim_stdout, serve  # noqa: E402

PROTOCOL = claim_stdout()  # before heavy imports: they print

import torch  # noqa: E402
from diffusers import ZImagePipeline  # noqa: E402

REPO = "Tongyi-MAI/Z-Image-Turbo"
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
_state: dict = {"pipe": None, "embeds": {}}  # embeds: prompt -> its embedding, on the CPU


def _pipe() -> ZImagePipeline:
    if _state["pipe"] is None:
        if DEVICE != "cuda":
            raise RuntimeError("drawing pictures needs a graphics card this program can use")
        pipe = ZImagePipeline.from_pretrained(
            REPO, text_encoder=None, tokenizer=None, torch_dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        )  # fmt: skip
        pipe.transformer.enable_layerwise_casting(
            storage_dtype=torch.float8_e4m3fn, compute_dtype=torch.bfloat16
        )
        pipe.transformer.enable_group_offload(
            onload_device=torch.device("cuda"),
            offload_device=torch.device("cpu"),
            offload_type="block_level",
            num_blocks_per_group=1,
            use_stream=True,
            low_cpu_mem_usage=True,
        )
        pipe.vae.to("cuda")
        pipe.vae.enable_tiling()
        _state["pipe"] = pipe
    return _state["pipe"]


def hello() -> dict:
    return {"engine": "imagegen", "device": DEVICE, "model": REPO}


def prepare(prompts: list[str]) -> dict:
    """Encode prompts that aren't encoded yet. The text encoder is loaded only for this, so it
    and the transformer are never in memory together."""
    new = [p for p in dict.fromkeys(prompts) if p not in _state["embeds"]]
    if new:
        text = ZImagePipeline.from_pretrained(
            REPO, transformer=None, vae=None, torch_dtype=torch.bfloat16, low_cpu_mem_usage=True
        )
        cpu = torch.device("cpu")
        with torch.no_grad():
            for i, prompt in enumerate(new):
                embeds, _ = text.encode_prompt(prompt, device=cpu,
                                               do_classifier_free_guidance=False)  # fmt: skip
                _state["embeds"][prompt] = embeds[0].clone()
                # the log growing tells the client this is still working (tts/worker.py)
                print(f"encoded prompt {i + 1} of {len(new)}", file=sys.stderr, flush=True)
        del text
        gc.collect()
    return {"count": len(new)}


def generate(items: list[dict], steps: int = 9, prompts: list[str] | None = None) -> dict:
    """``prompts``: every one still to draw. Encoded here only if this worker is a new one."""
    prepare([it["prompt"] for it in items] + (prompts or []))
    pipe = _pipe()
    t0 = time.perf_counter()
    for it in items:
        gen = torch.Generator("cpu").manual_seed(int(it.get("seed", 0)))
        image = pipe(
            prompt_embeds=[_state["embeds"][it["prompt"]].to(DEVICE, torch.bfloat16)],
            width=int(it.get("width", 1344)),
            height=int(it.get("height", 768)),
            num_inference_steps=steps,  # 9 = 8 transformer passes (model card)
            guidance_scale=0.0,  # Turbo models use no guidance (model card)
            generator=gen,
        ).images[0]
        out = Path(it["out"])
        tmp = out.with_name(f".{out.stem}.tmp{out.suffix}")
        image.save(tmp)  # then rename: a stopped run never leaves a half-written picture
        os.replace(tmp, out)
    return {"seconds": time.perf_counter() - t0, "count": len(items)}


if __name__ == "__main__":
    serve({"hello": hello, "prepare": prepare, "generate": generate}, PROTOCOL)
