"""Hardware probe and live readings (CPU, RAM, NVIDIA GPU) for recommendations and monitors.

GPU data comes from NVML (``nvidia-ml-py``, the official bindings; imported as ``pynvml``),
which needs no admin rights and doesn't load CUDA, so it is cheap to poll about once a second.
Readings are whole-system: other programs' GPU work counts too.

CPU temperature: Linux exposes it (psutil); Windows has no reliable non-admin API (WMI thermal
zones need admin and are often wrong), so it is reported as unavailable there.
"""

import platform
import shutil
import sys
import threading
import time
from dataclasses import dataclass

import psutil

from steno_dictation._paths import OUTPUT_DIR

GB = 1024**3


@dataclass(frozen=True)
class GpuInfo:
    index: int
    name: str
    vram_total_gb: float
    driver: str
    capability: float | None = None  # CUDA compute capability: 8.6 = RTX 30; None = unknown


@dataclass(frozen=True)
class Hardware:
    os: str
    cpu: str
    cores: int
    threads: int
    ram_gb: float
    gpus: tuple[GpuInfo, ...]
    gpu_note: str | None = None  # why no GPU was found, if none

    @property
    def gpu(self) -> GpuInfo | None:
        return self.gpus[0] if self.gpus else None

    @property
    def vram_gb(self) -> float:
        return self.gpus[0].vram_total_gb if self.gpus else 0.0


@dataclass(frozen=True)
class GpuSample:
    index: int
    util_pct: float | None
    vram_used_gb: float | None
    vram_total_gb: float | None
    temp_c: float | None
    power_w: float | None


@dataclass(frozen=True)
class Sample:
    t: float
    cpu_pct: float
    ram_used_gb: float
    ram_total_gb: float
    cpu_temp_c: float | None
    gpus: tuple[GpuSample, ...]


CPU_TEMP_NOTE = (
    "CPU temperature isn't available on Windows without admin tools"
    if sys.platform == "win32" else "CPU temperature sensor not found"
)  # fmt: skip


def cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:  # read-only
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    elif sys.platform.startswith("linux"):
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


_nvml_lock = threading.Lock()
_nvml_ready: bool | None = None
_nvml_error: str | None = None


def _nvml():
    """The pynvml module once initialized, or None (no NVIDIA driver / no GPU)."""
    global _nvml_ready, _nvml_error
    with _nvml_lock:
        if _nvml_ready is None:
            try:
                import pynvml

                pynvml.nvmlInit()
                _nvml_ready = True
            except Exception as e:  # missing library, no driver, no device
                _nvml_ready, _nvml_error = False, f"{type(e).__name__}: {e}"
        if not _nvml_ready:
            return None
        import pynvml

        return pynvml


# NVML architecture numbers -> the first compute capability of that family (nvml.h), for
# drivers too old to report the capability itself
_ARCH_CAPABILITY = {2: 3.0, 3: 5.0, 4: 6.0, 5: 7.0, 6: 7.5, 7: 8.0, 8: 8.9, 9: 9.0, 10: 10.0}


def _capability(nv, handle) -> float | None:
    """The card's CUDA compute capability. Each call is guarded: older drivers may lack it."""
    try:
        major, minor = nv.nvmlDeviceGetCudaComputeCapability(handle)
        return major + minor / 10
    except Exception:  # noqa: BLE001
        pass
    try:
        return _ARCH_CAPABILITY.get(nv.nvmlDeviceGetArchitecture(handle))
    except Exception:  # noqa: BLE001
        return None


def free_vram_gb(index: int = 0) -> float | None:
    """Graphics memory free right now on one card, or None if it can't be read."""
    nv = _nvml()
    if nv is None:
        return None
    try:
        return nv.nvmlDeviceGetMemoryInfo(nv.nvmlDeviceGetHandleByIndex(index)).free / GB
    except Exception:  # noqa: BLE001
        return None


def probe_hardware() -> Hardware:
    vm = psutil.virtual_memory()
    gpus, note = [], None
    nv = _nvml()
    if nv is None:
        note = "no NVIDIA GPU found (or its driver isn't installed)"
    else:
        try:
            driver = nv.nvmlSystemGetDriverVersion()
            driver = driver if isinstance(driver, str) else driver.decode()  # older bindings
            for i in range(nv.nvmlDeviceGetCount()):
                h = nv.nvmlDeviceGetHandleByIndex(i)
                name = nv.nvmlDeviceGetName(h)
                total = nv.nvmlDeviceGetMemoryInfo(h).total / GB
                gpus.append(GpuInfo(i, name if isinstance(name, str) else name.decode(),
                                    round(total, 1), str(driver), _capability(nv, h)))  # fmt: skip
        except Exception as e:
            note = f"the NVIDIA driver didn't report its GPUs ({type(e).__name__})"
    return Hardware(
        os=f"{platform.system()} {platform.release()}",
        cpu=cpu_name(),
        cores=psutil.cpu_count(logical=False) or 0,
        threads=psutil.cpu_count() or 0,
        ram_gb=round(vm.total / GB, 1),
        gpus=tuple(gpus),
        gpu_note=note,
    )


def describe_hardware() -> list[str]:
    """This computer in a few lines, with what's free right now, for a log or a problem report."""
    hw = probe_hardware()
    vm, swap = psutil.virtual_memory(), psutil.swap_memory()
    lines = [f"Processor: {hw.cpu} ({hw.cores} cores, {hw.threads} threads)",
             f"Memory: {hw.ram_gb:.0f} GB ({vm.available / GB:.0f} GB free; page file "
             f"{swap.total / GB:.0f} GB, {swap.used / GB:.0f} GB used)"]  # fmt: skip
    try:
        disk = shutil.disk_usage(OUTPUT_DIR.anchor or ".")
        lines.append(f"Disk with the jobs: {disk.free / GB:.0f} GB free of "
                     f"{disk.total / GB:.0f} GB")  # fmt: skip
    except OSError:
        pass
    for g in hw.gpus:
        free = free_vram_gb(g.index)
        free_text = "free unknown" if free is None else f"{free:.1f} GB free"
        lines.append(f"Graphics card {g.index}: {g.name}, {g.vram_total_gb:.0f} GB ({free_text}), "
                     f"driver {g.driver}")  # fmt: skip
    if not hw.gpus:
        lines.append(f"No graphics card found: {hw.gpu_note}")
    return lines


def _try(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None


def _cpu_temp() -> float | None:
    sensors = getattr(psutil, "sensors_temperatures", None)
    if sensors is None:
        return None
    try:
        temps = sensors()
    except Exception:
        return None
    for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
        if temps.get(key):
            return max(t.current for t in temps[key])
    return None


class SystemMonitor:
    """``sample()`` returns current readings; cheap enough for a 1 s timer.

    CPU % comes from psutil's process-wide counter (time since the previous call), so only one
    monitor should read it: others pass ``cpu=False`` and get 0.
    """

    def __init__(self, cpu: bool = True):
        self.cpu = cpu
        if cpu:
            psutil.cpu_percent(None)  # the first call primes the counter and returns 0
        self._nv = _nvml()
        self._handles = []
        if self._nv is not None:
            try:
                self._handles = [self._nv.nvmlDeviceGetHandleByIndex(i)
                                 for i in range(self._nv.nvmlDeviceGetCount())]  # fmt: skip
            except Exception:
                self._handles = []

    def sample(self) -> Sample:
        vm = psutil.virtual_memory()
        gpus = []
        nv = self._nv
        for i, h in enumerate(self._handles):
            mem = _try(nv.nvmlDeviceGetMemoryInfo, h)
            util = _try(nv.nvmlDeviceGetUtilizationRates, h)
            temp = _try(nv.nvmlDeviceGetTemperature, h, 0)  # 0 = NVML_TEMPERATURE_GPU
            power = _try(nv.nvmlDeviceGetPowerUsage, h)
            gpus.append(GpuSample(
                i,
                util.gpu if util is not None else None,
                mem.used / GB if mem is not None else None,
                mem.total / GB if mem is not None else None,
                float(temp) if temp is not None else None,
                power / 1000 if power is not None else None,
            ))  # fmt: skip
        cpu = psutil.cpu_percent(None) if self.cpu else 0.0
        return Sample(time.time(), cpu, (vm.total - vm.available) / GB,
                      vm.total / GB, _cpu_temp(), tuple(gpus))  # fmt: skip
