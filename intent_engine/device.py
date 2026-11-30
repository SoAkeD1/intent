"""Pick CPU or GPU for the local transformer models (firewall, NER, Whisper)."""
from __future__ import annotations

from .config import section


def device() -> int:
    """transformers pipeline device: 0 = first CUDA GPU, -1 = CPU."""
    pref = str(section("hardware").get("device", "auto")).lower()
    if pref == "cpu":
        return -1
    try:
        import torch
        if torch.cuda.is_available():
            return 0
    except Exception:
        pass
    if pref in ("cuda", "gpu"):
        raise RuntimeError("config asks for the GPU but CUDA is not available; "
                           "install the CUDA build of torch (see README).")
    return -1
