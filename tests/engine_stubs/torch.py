"""Just enough of torch for the engine workers' own code to run."""

from contextlib import nullcontext

import _seen  # noqa: F401 - records the process's environment

bfloat16, float32, float8_e4m3fn = "bfloat16", "float32", "float8_e4m3fn"


class cuda:  # noqa: N801
    class OutOfMemoryError(RuntimeError):
        pass

    @staticmethod
    def is_available() -> bool:
        return True

    @staticmethod
    def empty_cache() -> None:
        pass

    @staticmethod
    def get_device_name(index: int) -> str:
        return "NVIDIA RTX A4000"


class Tensor:  # scipy looks for it once torch is imported
    pass


def from_numpy(x):
    return x


def manual_seed(seed: int) -> None:
    pass


def device(name: str) -> str:
    return name


def inference_mode():
    return nullcontext()


def no_grad():
    return nullcontext()


class Generator:
    def __init__(self, device: str):
        pass

    def manual_seed(self, seed: int) -> "Generator":
        return self
