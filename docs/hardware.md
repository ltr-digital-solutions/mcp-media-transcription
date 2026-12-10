# Hardware and models

## Minimum and recommended

| | Minimum | Recommended |
| --- | --- | --- |
| OS | Windows 10, macOS 13, Linux with glibc 2.28 | Windows 11, macOS 14+, current Linux |
| CPU | 4 threads, x86-64 or ARM64 | 8+ threads |
| RAM | 4 GB (model `small`) | 8 GB (large-v3-turbo), 16 GB with diarization of long media |
| Disk | 3 GB free | 10 GB free |
| GPU | none | NVIDIA with 6 GB VRAM and a CUDA 12 driver, or Apple Silicon |

Captions-only transcripts need almost nothing: no engine, no model, a few
megabytes of RAM.

## How the engine is chosen

`get_system_info` shows the detected hardware and the plan for each quality
level. The rules:

| Hardware | Engine | fast | balanced | accurate |
| --- | --- | --- | --- | --- |
| NVIDIA GPU visible to CTranslate2 | faster-whisper, float16 | small | large-v3-turbo | large-v3 |
| Apple Silicon (M1 and later) | mlx-whisper | whisper-small-mlx | whisper-large-v3-turbo | whisper-large-v3-mlx |
| CPU, 8+ threads and 8+ GB RAM | faster-whisper, int8 | small | large-v3-turbo | large-v3 |
| Smaller CPU | faster-whisper, int8 | small | small | large-v3 |

You can override any part per request with `model`, `engine` and `device`,
or globally with `MMT_DEFAULT_QUALITY` and `MMT_GPU`. Any faster-whisper
model name works (`tiny`, `base`, `small`, `medium`, `large-v3`,
`large-v3-turbo`, or a Hugging Face repository with a CTranslate2 model).
On Apple Silicon the same short names are mapped to the matching
`mlx-community` repositories.

Why these defaults:

- `large-v3-turbo` keeps nearly all of large-v3's accuracy with a 4-layer
  decoder, so it runs several times faster. It is the best accuracy per
  second on every platform.
- `large-v3` is slightly more accurate on difficult audio and less common
  languages, at roughly a third of turbo's speed.
- `small` is the fallback for weak machines. It makes noticeably more
  mistakes with names, numbers and punctuation.
- English-only distilled models are not defaults because the server must
  handle any language.

## Measured speed

Windows 11, 16-thread desktop CPU (8 physical cores), 31 GB RAM, no GPU,
faster-whisper 1.2.1 int8 with voice activity detection and word timestamps,
run end to end through the MCP tools (download, conversion, transcription,
saving):

| Content | Duration | Model | Wall time | Speed | Peak RAM |
| --- | --- | --- | --- | --- | --- |
| LibriVox reading, English, local MP3 | 19.7 min | large-v3-turbo | 11.9 min | 1.6x realtime | 2.1 GB |
| Spoken Wikipedia, Spanish, OGG URL | 18.4 min | large-v3-turbo | 9.8 min | 1.9x realtime | 2.0 GB |
| CC-licensed YouTube talk, Spanish | 10.3 min | large-v3-turbo | 6.8 min | 1.5x realtime | 1.5 GB |
| Same talk, published captions | 10.3 min | — | 6 s | — | — |
| LibriVox excerpt, MP4/M4A/WAV | 2 min | small | 35 s | 3.4x realtime | 0.8 GB |
| NASA podcast with diarization | 27.8 min | small | 23.2 min | 1.2x realtime | 1.5 GB |

Using all physical cores instead of CTranslate2's default of four threads
halved the time (`small`, 120 s: 0.60 → 0.29 of realtime), so the server sets
`cpu_threads` to the number of physical cores. Laptops are slower, especially
on battery. NVIDIA GPUs and Apple Silicon are much faster, but were not
measured for this release.

## NVIDIA CUDA

CTranslate2 needs the NVIDIA driver plus cuBLAS 12 and cuDNN 9. You only
install the driver. The first time a job runs on the GPU, the server
installs `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` (about 1.2 GB) into
`components/cuda` in the data directory and loads them from there. If
loading or the first inference fails, the job continues on the CPU and
`get_job_status` says so. `MMT_GPU=off` disables CUDA completely.

This path is covered by unit tests but was not run on real NVIDIA hardware
for this release.

## Apple Silicon

mlx-whisper is installed with the engine on arm64 macOS and runs Whisper on
the GPU through Metal. Intel Macs use faster-whisper on the CPU. mlx-whisper
has no built-in voice activity detection, so long silences are passed to the
model; results are still checkpointed every window.

## Memory

- Speech recognition reads the audio in windows of
  `MMT_ASR_WINDOW_SECONDS` (10 minutes by default), about 40 MB at a time,
  so memory doesn't grow with duration.
- Peak memory of a whole job measured 0.8 GB with `small` and about 2 GB
  with large-v3-turbo; large-v3 needs more. Models are unloaded after 10 idle minutes.
- Diarization loads the whole recording: about 230 MB per hour of audio
  plus 0.5 GB for the models. For a three-hour recording plan on 1.5 GB.
- Only one model runs at a time per server process; other jobs wait.

## Diarization quality

Speaker labels come from sherpa-onnx (pyannote segmentation 3.0 and
WeSpeaker ResNet34 embeddings), chosen because it needs no PyTorch and no
access token. Its clustering tends to split one person into several labels
on long recordings: on a 28-minute NASA podcast with two or three voices it
produced about nine labels, with the hosts in the largest two or three.
Pass `num_speakers` whenever you know the number of speakers; that gives far
better results. Very short labels are merged into their neighbours
automatically.
