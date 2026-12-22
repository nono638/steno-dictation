"""Hardware probe and live readings with a fake NVML (no GPU needed, the real one untouched)."""

import sys
import types

import pytest

import steno_dictation.service.system as system

GB = 1024**3


class FakeNvml(types.ModuleType):
    def __init__(self, cards=(("NVIDIA GeForce RTX 5090", 31.84),), init_error=None,
                 count_error=None, failing=()):  # fmt: skip
        super().__init__("pynvml")
        self.cards, self.init_error, self.count_error = cards, init_error, count_error
        self.failing = set(failing)  # readings that raise
        self.inits = 0

    def nvmlInit(self):
        self.inits += 1
        if self.init_error:
            raise self.init_error

    def nvmlSystemGetDriverVersion(self):
        return "590.12"

    def nvmlDeviceGetCount(self):
        if self.count_error:
            raise self.count_error
        return len(self.cards)

    def nvmlDeviceGetHandleByIndex(self, i):
        return i

    def nvmlDeviceGetName(self, h):
        return self.cards[h][0]

    def _read(self, what, value):
        if what in self.failing:
            raise RuntimeError(f"{what} not supported")
        return value

    def nvmlDeviceGetMemoryInfo(self, h):
        total = self.cards[h][1] * GB
        return self._read("memory", types.SimpleNamespace(total=total, used=total / 4))

    def nvmlDeviceGetUtilizationRates(self, h):
        return self._read("util", types.SimpleNamespace(gpu=37))

    def nvmlDeviceGetTemperature(self, h, sensor):
        if sensor != 0:  # NVML_TEMPERATURE_GPU, the only sensor NVML defines
            raise RuntimeError("invalid argument")
        return self._read("temp", 61)

    def nvmlDeviceGetPowerUsage(self, h):
        return self._read("power", 250_500)  # milliwatts


@pytest.fixture
def nvml(monkeypatch):
    """Install a fake pynvml and forget any earlier NVML initialization (restored after)."""

    def install(fake):
        monkeypatch.setitem(sys.modules, "pynvml", fake)
        monkeypatch.setattr(system, "_nvml_ready", None)
        monkeypatch.setattr(system, "_nvml_error", None)
        return fake

    return install


def test_the_probe_lists_each_gpu(nvml):
    nvml(FakeNvml(cards=(("NVIDIA GeForce RTX 5090", 31.84), (b"NVIDIA RTX A2000", 6.0))))
    hw = system.probe_hardware()
    assert [(g.index, g.name, g.vram_total_gb, g.driver) for g in hw.gpus] == [
        (0, "NVIDIA GeForce RTX 5090", 31.8, "590.12"),
        (1, "NVIDIA RTX A2000", 6.0, "590.12"),  # older bindings return bytes
    ]
    assert hw.gpu.name == "NVIDIA GeForce RTX 5090" and hw.vram_gb == 31.8
    assert hw.gpu_note is None and hw.ram_gb > 0 and hw.threads >= hw.cores >= 0 and hw.cpu


def test_without_nvml_there_is_no_gpu_and_init_is_not_retried(nvml):
    fake = nvml(FakeNvml(init_error=OSError("NVML Shared Library Not Found")))
    hw = system.probe_hardware()
    assert hw.gpus == () and hw.gpu is None and hw.vram_gb == 0.0
    assert "no NVIDIA GPU found" in hw.gpu_note
    assert system._nvml_error == "OSError: NVML Shared Library Not Found"
    system.probe_hardware()
    assert fake.inits == 1  # one attempt per app run: the probe stays cheap


def test_a_driver_that_cannot_list_its_gpus_is_explained(nvml):
    nvml(FakeNvml(count_error=RuntimeError("GPU is lost")))
    hw = system.probe_hardware()
    assert hw.gpus == ()
    assert hw.gpu_note == "the NVIDIA driver didn't report its GPUs (RuntimeError)"


def test_monitor_samples_convert_units(nvml):
    nvml(FakeNvml())
    s = system.SystemMonitor(cpu=False).sample()
    assert s.cpu_pct == 0.0 and 0 < s.ram_used_gb <= s.ram_total_gb
    (g,) = s.gpus
    assert (g.index, g.util_pct, g.temp_c, g.power_w) == (0, 37, 61.0, 250.5)
    assert g.vram_total_gb == pytest.approx(31.84) and g.vram_used_gb == pytest.approx(7.96)


def test_a_reading_the_gpu_does_not_support_is_left_empty(nvml):
    nvml(FakeNvml(failing={"temp", "power", "memory"}))
    (g,) = system.SystemMonitor(cpu=False).sample().gpus
    assert g.util_pct == 37
    assert g.temp_c is None and g.power_w is None
    assert g.vram_used_gb is None and g.vram_total_gb is None


def test_monitor_without_gpus(nvml):
    nvml(FakeNvml(count_error=RuntimeError("GPU is lost")))
    assert system.SystemMonitor(cpu=False).sample().gpus == ()
    nvml(FakeNvml(init_error=OSError("no driver")))
    sample = system.SystemMonitor().sample()
    assert sample.gpus == () and 0.0 <= sample.cpu_pct <= 100.0


def _sensors(readings):
    return lambda: {name: [types.SimpleNamespace(current=c) for c in temps]
                    for name, temps in readings.items()}  # fmt: skip


def test_cpu_temperature_uses_the_hottest_known_sensor(monkeypatch):
    readings = {"nvme": [80.0], "coretemp": [55.0, 71.5]}
    monkeypatch.setattr(system.psutil, "sensors_temperatures", _sensors(readings), raising=False)
    assert system._cpu_temp() == 71.5


def test_a_disks_temperature_isnt_the_cpus(monkeypatch):
    monkeypatch.setattr(system.psutil, "sensors_temperatures", _sensors({"nvme": [80.0]}),
                        raising=False)  # fmt: skip
    assert system._cpu_temp() is None


def test_unreadable_temperature_sensors_give_no_reading(monkeypatch):
    def broken():
        raise OSError("no access")

    monkeypatch.setattr(system.psutil, "sensors_temperatures", broken, raising=False)
    assert system._cpu_temp() is None


def test_without_sensors_there_is_no_cpu_temperature(monkeypatch):
    monkeypatch.delattr(system.psutil, "sensors_temperatures", raising=False)
    assert system._cpu_temp() is None  # Windows: psutil has no sensors at all


@pytest.mark.skipif(sys.platform != "win32", reason="registry lookup")
def test_cpu_name_falls_back_when_the_registry_cannot_be_read(monkeypatch):
    import platform
    import winreg

    assert system.cpu_name()

    def denied(*a):
        raise PermissionError("denied")

    monkeypatch.setattr(winreg, "OpenKey", denied)
    assert system.cpu_name() == (platform.processor() or platform.machine())


def test_the_probe_reads_the_cards_capability_on_any_driver(nvml):
    fake = FakeNvml()
    nvml(fake)
    assert system.probe_hardware().gpu.capability is None  # neither call: unknown, not a failure

    fake.nvmlDeviceGetArchitecture = lambda h: 4  # an older driver: only the architecture (Pascal)
    assert system.probe_hardware().gpu.capability == 6.0
    fake.nvmlDeviceGetArchitecture = lambda h: 0xFFFFFFFF  # one this app has never heard of
    assert system.probe_hardware().gpu.capability is None

    fake.nvmlDeviceGetCudaComputeCapability = lambda h: (8, 9)  # the exact reading wins
    assert system.probe_hardware().gpu.capability == 8.9


def test_free_graphics_memory_in_gigabytes(nvml, monkeypatch):
    fake = FakeNvml()
    fake.nvmlDeviceGetMemoryInfo = lambda h: types.SimpleNamespace(free=7.5 * GB)
    nvml(fake)
    assert system.free_vram_gb() == 7.5
    monkeypatch.setattr(system, "_nvml", lambda: None)
    assert system.free_vram_gb() is None


def test_the_probe_reports_cores_threads_and_memory(nvml, monkeypatch):
    nvml(FakeNvml())
    counts = {False: 12, True: 24}
    monkeypatch.setattr(system.psutil, "cpu_count", lambda logical=True: counts[logical])
    monkeypatch.setattr(system.psutil, "virtual_memory",
                        lambda: types.SimpleNamespace(total=31.84 * GB, available=GB))  # fmt: skip
    hw = system.probe_hardware()
    assert (hw.cores, hw.threads, hw.ram_gb) == (12, 24, 31.8)
    monkeypatch.setattr(system.psutil, "cpu_count", lambda logical=True: None)  # unknown
    hw = system.probe_hardware()
    assert (hw.cores, hw.threads) == (0, 0)


def test_monitor_memory_is_in_gigabytes(nvml, monkeypatch):
    nvml(FakeNvml(cards=()))
    memory = types.SimpleNamespace(total=31.5 * GB, available=20.25 * GB)
    monkeypatch.setattr(system.psutil, "virtual_memory", lambda: memory)
    s = system.SystemMonitor(cpu=False).sample()
    assert s.ram_total_gb == pytest.approx(31.5) and s.ram_used_gb == pytest.approx(11.25)


def test_the_default_monitor_reads_the_cpu(nvml, monkeypatch):
    nvml(FakeNvml(cards=()))
    calls = []
    monkeypatch.setattr(system.psutil, "cpu_percent", lambda interval: calls.append(1) or 42.0)
    assert system.SystemMonitor().sample().cpu_pct == 42.0
    assert len(calls) == 2  # primed once, so the first reading isn't a meaningless 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notes")
def test_windows_says_why_there_is_no_cpu_temperature():
    assert "Windows" in system.CPU_TEMP_NOTE


@pytest.mark.skipif(sys.platform != "win32", reason="registry lookup")
def test_cpu_name_comes_from_the_registry(monkeypatch):
    import contextlib
    import winreg

    monkeypatch.setattr(winreg, "OpenKey", lambda *a: contextlib.nullcontext())
    monkeypatch.setattr(winreg, "QueryValueEx",
                        lambda k, name: ("  AMD Ryzen AI 9 HX 370  ", winreg.REG_SZ))  # fmt: skip
    assert system.cpu_name() == "AMD Ryzen AI 9 HX 370"


def test_the_hardware_lines_for_a_log_have_the_real_numbers(nvml, monkeypatch, tmp_path):
    """Run logs and problem reports quote these; nothing else says what the computer had."""
    fake = FakeNvml()
    fake.nvmlDeviceGetMemoryInfo = lambda h: types.SimpleNamespace(total=32 * GB, free=7.5 * GB)
    nvml(fake)
    # fractions that round up, so a whole-number division would show
    memory = types.SimpleNamespace(total=64 * GB, available=20.6 * GB)
    monkeypatch.setattr(system.psutil, "virtual_memory", lambda: memory)
    monkeypatch.setattr(system.psutil, "swap_memory",
                        lambda: types.SimpleNamespace(total=7.6 * GB, used=2.6 * GB))  # fmt: skip
    disks = []

    def disk_usage(path):
        disks.append(path)
        return types.SimpleNamespace(free=399.6 * GB, total=1999.6 * GB)

    monkeypatch.setattr(system.shutil, "disk_usage", disk_usage)
    monkeypatch.setattr(system, "OUTPUT_DIR", tmp_path)
    lines = system.describe_hardware()
    assert lines[1] == "Memory: 64 GB (21 GB free; page file 8 GB, 3 GB used)"
    assert lines[2] == "Disk with the jobs: 400 GB free of 2000 GB"
    assert disks == [tmp_path.anchor]  # the drive with the jobs, not wherever the app started
    assert lines[3] == ("Graphics card 0: NVIDIA GeForce RTX 5090, 32 GB (7.5 GB free), "
                        "driver 590.12")  # fmt: skip

    monkeypatch.setattr(system, "_nvml", lambda: None)
    assert system.describe_hardware()[-1].startswith("No graphics card found: no NVIDIA GPU")


def test_the_hardware_lines_leave_out_a_disk_that_cant_be_read(nvml, monkeypatch):
    """The jobs folder can be on a drive that's gone (unplugged, or a network share)."""
    nvml(FakeNvml())

    def gone(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(system.shutil, "disk_usage", gone)
    lines = system.describe_hardware()
    assert not any(line.startswith("Disk") for line in lines)
    assert lines[0].startswith("Processor: ") and lines[-1].startswith("Graphics card 0: ")


@pytest.mark.parametrize("arch, family, capability, too_old", [
    (2, "Kepler", 3.0, True),
    (3, "Maxwell", 5.0, True),
    (4, "Pascal", 6.0, True),
    (5, "Volta", 7.0, True),
    (6, "Turing", 7.5, False),
    (7, "Ampere", 8.0, False),
    (8, "Ada", 8.9, False),
    (9, "Hopper", 9.0, False),
    (10, "Blackwell", 10.0, False),
])  # fmt: skip
def test_a_driver_that_only_names_the_family_still_gets_the_cards_age_right(
    nvml, arch, family, capability, too_old
):
    from steno_dictation.service.recommend import card_problem

    fake = FakeNvml()
    fake.nvmlDeviceGetArchitecture = lambda h: arch
    nvml(fake)
    gpu = system.probe_hardware().gpu
    assert gpu.capability == capability
    assert bool(card_problem(gpu)) is too_old
