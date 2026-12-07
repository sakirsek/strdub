# Third-party notices

StrDub's own code is under the MIT License (see [LICENSE](LICENSE)). This repository does not contain any model
weights or third-party libraries. The models are downloaded by `setup.cmd` (`backend/strdub/download.py`) or on
first use, and the Python libraries are installed by `uv sync`. Each comes with its own license, listed below.
Read them before you use StrDub, and in particular before any use that is not private and non-commercial.

## Models

| Model | Used for | License |
|---|---|---|
| [XTTS v2](https://huggingface.co/coqui/XTTS-v2) (Coqui), including its built-in studio voices | Voice cloning (`tts = "xtts"`) | [Coqui Public Model License 1.0.0](https://coqui.ai/cpml): **non-commercial use only**. `setup.cmd` shows it and asks you to accept it before downloading. |
| [TranslateGemma](https://ollama.com/library/translategemma) (Google), the default translation model | Translation | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) and its Prohibited Use Policy |
| [Whisper](https://github.com/openai/whisper) (OpenAI) in the [faster-whisper / CTranslate2 conversion](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo) | Speech recognition | MIT |
| [Silero VAD](https://github.com/snakers4/silero-vad), bundled with faster-whisper | Finding speech | MIT |
| [Demucs](https://github.com/facebookresearch/demucs) `htdemucs` (Meta) | Separating speech from the background | MIT |
| [ECAPA-TDNN on VoxCeleb](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb) (SpeechBrain) | Telling speakers apart | Apache-2.0 |
| [Piper voices](https://huggingface.co/rhasspy/piper-voices) | Voice (`tts = "piper"`) | Per voice: see the `MODEL_CARD` next to each voice. Several are for non-commercial use only. |

If you choose another translation model, Whisper model or Piper voice in `config.toml`, its own license applies.
If you use a hosted translation service, its terms apply, and it receives the transcripts of the videos you dub.

## Python libraries

Installed by `uv sync` from [`backend/pyproject.toml`](backend/pyproject.toml); the exact versions are in
[`backend/uv.lock`](backend/uv.lock). The main ones:

| Library | License |
|---|---|
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) | MIT |
| [coqui-tts](https://github.com/idiap/coqui-ai-TTS) (the XTTS code) | MPL-2.0 |
| [piper-tts](https://github.com/OHF-Voice/piper1-gpl) | GPL-3.0-or-later |
| [Demucs](https://github.com/facebookresearch/demucs) | MIT |
| [SpeechBrain](https://github.com/speechbrain/speechbrain) | Apache-2.0 |
| [PyTorch, torchaudio](https://pytorch.org) | BSD-3-Clause |
| [Transformers](https://github.com/huggingface/transformers) | Apache-2.0 |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Unlicense |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT |
| [Uvicorn](https://github.com/encode/uvicorn), [HTTPX](https://github.com/encode/httpx) | BSD-3-Clause |
| [NumPy](https://numpy.org), [soundfile](https://github.com/bastibe/python-soundfile) | BSD-3-Clause |
| [pystray](https://github.com/moses-palmer/pystray) | LGPL-3.0 |
| [Pillow](https://python-pillow.org) | MIT-CMU |
| NVIDIA cuBLAS and cuDNN wheels | [NVIDIA software license](https://docs.nvidia.com/cuda/eula/) |

piper-tts is under the GPL. StrDub's MIT-licensed code is compatible with it, but an installation that includes
piper-tts is a combined work, and if you redistribute such an installation the GPL's terms apply to it.

## External programs

StrDub runs these if they are installed; they are not part of it: [FFmpeg](https://ffmpeg.org) (LGPL/GPL,
depending on the build), [Node.js](https://nodejs.org) (MIT; yt-dlp uses it for YouTube), and
[Ollama](https://ollama.com) (MIT).

## Bundled with the extension

[IBM Plex Sans and IBM Plex Mono](https://github.com/IBM/plex), in `extension/fonts/`: Copyright © 2017 IBM Corp.
with Reserved Font Name "Plex", under the SIL Open Font License 1.1 ([`extension/fonts/OFL.txt`](extension/fonts/OFL.txt)).
