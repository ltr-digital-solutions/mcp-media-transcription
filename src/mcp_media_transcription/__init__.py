__version__ = "0.1.0"

# Heavy ML dependencies (numpy, av, faster_whisper, ctranslate2, sherpa_onnx,
# sentencepiece, huggingface_hub) live in the `engine` extra and are installed
# on demand — modules import them lazily so a bare `uv run` starts fast.
