from __future__ import annotations

from mcp_media_transcription.hardware import HardwareInfo, plan_asr


def hw(cpus=16, ram=32.0, apple=False, cuda=None, ct2=None):
    return HardwareInfo(
        os="Darwin" if apple else "Windows",
        machine="arm64" if apple else "AMD64",
        logical_cpus=cpus,
        ram_gb=ram,
        is_apple_silicon=apple,
        cuda_devices=cuda or [],
        ctranslate2_cuda_count=ct2 if ct2 is not None else len(cuda or []),
    )


def test_cpu_balanced_big():
    p = plan_asr("balanced", hw=hw())
    assert (p.engine, p.model, p.device, p.compute_type) == (
        "faster-whisper",
        "large-v3-turbo",
        "cpu",
        "int8",
    )


def test_cpu_balanced_small_machine():
    p = plan_asr("balanced", hw=hw(cpus=4, ram=4))
    assert p.model == "small"
    p = plan_asr("balanced", hw=hw(cpus=4, ram=16))
    assert p.model == "small"  # < 8 threads


def test_cpu_fast_accurate():
    assert plan_asr("fast", hw=hw()).model == "small"
    assert plan_asr("accurate", hw=hw()).model == "large-v3"


def test_cuda():
    p = plan_asr("balanced", hw=hw(cuda=["RTX 4090"]))
    assert p.device == "cuda" and p.compute_type == "float16" and p.model == "large-v3-turbo"
    assert plan_asr("fast", hw=hw(cuda=["X"])).model == "small"
    assert plan_asr("accurate", hw=hw(cuda=["X"])).model == "large-v3"


def test_gpu_off():
    p = plan_asr("balanced", hw=hw(cuda=["RTX"]), gpu="off")
    assert p.device == "cpu"


def test_gpu_on_missing_warns():
    p = plan_asr("balanced", hw=hw(), gpu="on")
    assert p.device == "cpu"
    assert p.warnings


def test_apple():
    p = plan_asr("balanced", hw=hw(apple=True))
    assert p.engine == "mlx-whisper" and p.model == "mlx-community/whisper-large-v3-turbo"
    assert plan_asr("accurate", hw=hw(apple=True)).model == "mlx-community/whisper-large-v3-mlx"


def test_overrides():
    p = plan_asr("balanced", model="tiny", device="cpu", hw=hw(cuda=["RTX"]))
    assert p.model == "tiny" and p.device == "cpu"
    p = plan_asr("balanced", engine="mlx-whisper", hw=hw())
    assert p.engine == "mlx-whisper"


def test_cuda_device_requested_but_absent():
    p = plan_asr("balanced", device="cuda", hw=hw())
    assert p.device == "cpu" and p.warnings
