"""Hardware detection and ASR engine/model planning.

Everything here is pure Python + psutil; the heavy ML stack is imported
lazily and only to *detect* device availability, never to plan.
"""

from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache

import psutil

MLX_REPOS = {
    "fast": "mlx-community/whisper-small-mlx",
    "balanced": "mlx-community/whisper-large-v3-turbo",
    "accurate": "mlx-community/whisper-large-v3-mlx",
}


@dataclass(frozen=True)
class AsrPlan:
    engine: str  # "faster-whisper" | "mlx-whisper"
    model: str
    device: str  # "cpu" | "cuda" | "mlx"
    compute_type: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class HardwareInfo:
    os: str
    machine: str
    logical_cpus: int
    ram_gb: float
    is_apple_silicon: bool
    cuda_devices: list[str]
    ctranslate2_cuda_count: int | None  # None = ctranslate2 not installed


def detect_hardware() -> HardwareInfo:
    """Detect CPUs, RAM, Apple Silicon and CUDA devices."""
    logical = os.cpu_count() or 1
    ram_gb = psutil.virtual_memory().total / (1024**3)
    apple = platform.system() == "Darwin" and platform.machine() == "arm64"
    cuda_names = _nvidia_smi_names()
    ct2_count = _ctranslate2_cuda_count()
    if ct2_count == 0:
        cuda_names = []
    elif ct2_count is not None and not cuda_names:
        cuda_names = ["NVIDIA GPU"] * ct2_count
    return HardwareInfo(
        os=platform.system(),
        machine=platform.machine(),
        logical_cpus=logical,
        ram_gb=ram_gb,
        is_apple_silicon=apple,
        cuda_devices=cuda_names,
        ctranslate2_cuda_count=ct2_count,
    )


def _nvidia_smi_names() -> list[str]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def _ctranslate2_cuda_count() -> int | None:
    try:
        import ctranslate2
    except ImportError:
        return None
    try:
        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


@lru_cache(maxsize=1)
def hardware_info() -> HardwareInfo:
    return detect_hardware()


def plan_asr(
    quality: str = "balanced",
    engine: str = "auto",
    model: str | None = None,
    device: str = "auto",
    gpu: str = "auto",
    hw: HardwareInfo | None = None,
) -> AsrPlan:
    """Map a quality level to (engine, model, device, compute_type).

    Explicit `engine`, `model`, `device` override the plan. CUDA is only
    selected when CTranslate2 reports a device and `gpu != "off"`.
    """
    hw = hw or hardware_info()
    warnings: list[str] = []
    cuda_ok = bool(hw.cuda_devices) and gpu != "off"
    if gpu == "on" and not hw.cuda_devices:
        warnings.append("MMT_GPU=on but CTranslate2 reports no CUDA device; using CPU")

    if engine == "auto":
        engine = "mlx-whisper" if hw.is_apple_silicon else "faster-whisper"

    if engine == "mlx-whisper":
        m = model or MLX_REPOS.get(quality, MLX_REPOS["balanced"])
        return AsrPlan(engine=engine, model=m, device="mlx", warnings=warnings)

    # faster-whisper
    if device == "auto":
        device = "cuda" if cuda_ok else "cpu"
    if device == "cuda" and not cuda_ok:
        warnings.append("CUDA requested but unavailable; using CPU")
        device = "cpu"

    if model is None:
        if quality == "fast":
            model = "small"
        elif quality == "accurate":
            model = "large-v3"
        else:  # balanced
            if device == "cuda" or (hw.logical_cpus >= 8 and hw.ram_gb >= 8):
                model = "large-v3-turbo"
            else:
                model = "small"

    compute = "float16" if device == "cuda" else "int8"
    return AsrPlan(
        engine="faster-whisper",
        model=model,
        device=device,
        compute_type=compute,
        warnings=warnings,
    )
