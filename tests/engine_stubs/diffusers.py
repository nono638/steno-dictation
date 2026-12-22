"""ZImagePipeline's interface as engines/imagegen/worker.py uses it."""

from pathlib import Path
from types import SimpleNamespace

from _seen import seen


class _Embedding:
    def clone(self) -> "_Embedding":
        return self

    def to(self, *args) -> "_Embedding":
        return self


class _Image:
    def save(self, path) -> None:
        Path(path).write_bytes(b"PNG")


class _Transformer:
    def enable_layerwise_casting(self, storage_dtype, compute_dtype) -> None:
        pass

    def enable_group_offload(
        self, onload_device, offload_device, offload_type, num_blocks_per_group, use_stream,
        low_cpu_mem_usage,
    ) -> None:  # fmt: skip
        seen("offload", type=offload_type)


class _Vae:
    def to(self, device: str) -> None:
        pass

    def enable_tiling(self) -> None:
        pass


class ZImagePipeline:
    transformer, vae = _Transformer(), _Vae()

    @classmethod
    def from_pretrained(cls, repo: str, **kwargs) -> "ZImagePipeline":
        return cls()

    def encode_prompt(self, prompt: str, device, do_classifier_free_guidance: bool):
        return [_Embedding()], None

    def __call__(
        self, prompt_embeds, width, height, num_inference_steps, guidance_scale, generator
    ):
        seen("draw", width=width, height=height, steps=num_inference_steps)
        return SimpleNamespace(images=[_Image()])
