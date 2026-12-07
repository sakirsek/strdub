# StrDub

**Dub YouTube videos into your language, on your own computer.**

StrDub is a Chrome extension with a local AI server. Play a YouTube video, click **Yes, dub it**, and the video
continues in your language: every speaker in their own cloned voice, with the music and ambience kept under the
dub, in sync with the picture. Nothing goes to the cloud unless you choose a cloud translation model, and there
is nothing to pay.

[Türkçe](README.tr.md)

- **Every speaker in their own voice.** Speakers are told apart by voiceprint, and each one's voice is cloned
  from a few seconds of their own clean speech. Until a clone is ready, a built-in voice of the matching
  gender reads.
- **The background stays.** Speech is separated from the music and ambience, and only the speech is replaced.
- **Always in sync.** The audio is not captured while it plays. StrDub fetches it ahead of time and prepares the
  part ahead of the playback position. Every dubbed sentence is pinned to the moment the original starts.
  If a translation would run long, StrDub asks for a shorter one, then speeds the voice up a little; as a
  last resort it slows the video slightly for that sentence. If you seek to a part that is not ready, the video
  waits instead of letting the voice fall behind.
- **Any language you pick, any model you like.** Pick the dub language in the extension's popup; switching it
  mid-video redoes only the translation and the voice. Speech recognition is any
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) model. Translation runs on any model in
  [Ollama](https://ollama.com) or on any OpenAI-compatible server: LM Studio, llama.cpp, vLLM, OpenRouter,
  OpenAI. The voice is XTTS v2 (cloning, 17 languages) or [Piper](https://github.com/OHF-Voice/piper1-gpl) (one
  voice per language, 50+ languages, runs on the CPU).
- **Subtitles only**, if you prefer reading: the translation shows as subtitles and the original audio stays.
- **Watched again, played at once.** Finished work is cached for a day.
- **Stays out of the way.** The server starts when you play a dubbed video and exits after 15 minutes without
  one, giving the GPU memory back.
- The extension speaks English and Turkish and follows the browser's language.

## Requirements

- Windows 10 or 11 with Chrome (or another Chromium browser).
- An NVIDIA GPU with 8 GB of memory for the default setup (Whisper large-v3-turbo + TranslateGemma 4B + XTTS v2 +
  Demucs). Smaller models, Piper, or a remote translation server need less; see [Memory](#memory).
- [uv](https://docs.astral.sh/uv/), [FFmpeg](https://ffmpeg.org) on the PATH, [Node.js](https://nodejs.org)
  (yt-dlp uses it for YouTube), and [Ollama](https://ollama.com) for the default local translation.

## Install

1. Download the repository (or `git clone https://github.com/sakirsek/strdub`).
2. Run **`setup.cmd`**. It:
   - installs the Python environment (PyTorch with CUDA included: a few GB the first time);
   - creates `backend/config.toml` and opens it in Notepad: set `target_lang` (and the models, if you want),
     then save and close it;
   - downloads the models the settings need. For XTTS v2 it shows the model's license and asks you to accept it;
   - registers the small launcher that lets the extension start the server (one registry key for your user).
3. In Chrome, open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked** and pick the
   `extension` folder.

The launcher is registered for the extension's id, which Chrome derives from the folder the extension is loaded
from. If you move the folder, run `setup.cmd` again.

## Use

Open a YouTube video (Shorts work too). StrDub asks whether to dub it: **Yes, dub it**, **Subtitles only** or
**No**. The first time, the server starts and loads the models (about 40 s; up to 2 minutes right after the
computer starts); after that the first sentences are ready in about 10 s, and the video plays on in your
language.

The button at the bottom right of the player turns the dub on and off and switches between voice and subtitles.
The toolbar popup has the settings: the dub language, ask first or dub automatically, voice or subtitles only,
how loud the original stays under the dub, subtitle size, and the cache. It can also stop the server.

**`StrDub.cmd`** starts the server in the system tray yourself (grey = loading, amber = ready, coral = a
problem). From the tray menu you can open the settings file, the cache folder and the log, and turn on
**Start with Windows**. **`start-strdub.cmd`** runs the server in a console with its log.

## Settings

All settings are in `backend/config.toml`; [`config.example.toml`](backend/config.example.toml) lists every one
with its default. Restart the server after a change. Every key can also be set as an environment variable,
`STRDUB_<KEY>` (for example `STRDUB_TARGET_LANG=de`), which wins over the file.

| Key | Default | |
|---|---|---|
| `target_lang` | `tr` | The default dub language (ISO 639-1); the popup can pick another one. |
| `source_lang` | `auto` | The videos' language; `auto` detects it per video. |
| `whisper_model` | `large-v3-turbo` | Any faster-whisper model, or a local CTranslate2 folder. |
| `translator` | `ollama` | `ollama`, or `openai` for any OpenAI-compatible server. |
| `translate_url` | *(per backend)* | e.g. `http://127.0.0.1:1234/v1` for LM Studio. |
| `translate_model` | `translategemma:4b` | e.g. `translategemma:12b`, `qwen3:8b`, `gpt-4o-mini`. |
| `translate_api_key` | | For `openai`; better kept in `STRDUB_TRANSLATE_API_KEY`. |
| `tts` | `xtts` | `xtts` (voice cloning, GPU) or `piper` (one voice, CPU). |
| `piper_voice` | *(first for the language)* | e.g. `de_DE-thorsten-medium`. |
| `separate` | `true` | Keep the background under the dub (Demucs). |
| `speaker_threshold` | `0.45` | Raise it to tell more speakers apart. |
| `port` | `7788` | Also change `PORT` in `extension/background.js` and `extension/manifest.json`. |
| `cache_hours`, `cache_mb` | `24`, `2048` | How long and how much finished work is kept. |
| `idle_minutes` | `15` | The server exits after this long without a dubbed video (0 = never). |

### Languages

The popup's **Dub language** menu lists the languages the voice models can speak; `target_lang` is the one used
until you pick another. The language decides the translation prompt, the voice's language, the speech check after
synthesis and the text clean-up before it. Switching it on an open video keeps the transcript and the speakers'
voices, redoes the translation and the voice from the playback position on, and holds the video until the new
language is ready.

- **XTTS v2** speaks English, Spanish, French, German, Italian, Portuguese, Polish, Turkish, Russian, Dutch,
  Czech, Arabic, Chinese, Hungarian, Korean, Japanese and Hindi.
- **Piper** covers 50+ languages with one fixed voice each (no cloning). To offer a language XTTS does not speak,
  download a Piper voice for it in `backend/`: `uv run python -m strdub.download --lang sw` (list the voices
  with `--list-voices --lang sw`). After a server restart the language appears in the menu.
- The translation models' language coverage varies; TranslateGemma covers 55 languages.

After changing the models, run `setup.cmd` again (or `uv run python -m strdub.download` in `backend/`) to fetch
what the new settings need.

### Memory

The default setup on an 8 GB GPU uses about 7.0 GB when idle and 7.9 GB at its peak: TranslateGemma 4B ~2.9 GB,
the PyTorch models (XTTS, Demucs, ECAPA) ~2 GB, and Whisper with the CUDA context the rest. To need less:
`tts = "piper"` (about 2 GB less), a smaller Whisper (`small`, `medium`), a translation model on another machine
or service, or `separate = false`.

## How it works

```
YouTube audio (yt-dlp, downloads ahead in the background)
  ├─► Silero VAD ─► speech windows ─► Whisper ─► sentences with word timestamps
  └─► Demucs ─► speech + background (music, ambience)
                  └─► ECAPA voiceprints ─► who is speaking? (6–12 s reference per speaker)
sentence ─► translation model ─► (a shorter dubbing translation if it would not fit)
translation ─► XTTS v2 in the speaker's voice / Piper ─► Whisper check ─► + background ─► Opus clip
```

The extension polls the server with the playback position. The server works forward from that position, one
step at a time: scan for speech, transcribe a window, translate and voice a sentence. It reports how far ahead
everything is ready (the *horizon*). The extension plays each clip at its sentence's start, lowers the original
around it, and holds the video when playback reaches the horizon.

### Code map

| | |
|---|---|
| `extension/content.js` | In the YouTube page: the ask card, clip timing, lowering the original, holding the video, subtitles. |
| `extension/background.js` | All traffic with the local server; starts it through the native messaging launcher. |
| `extension/popup.*` | Settings, server state, progress of the open video. |
| `extension/_locales/` | The extension's texts (`en`, `tr`). Add a folder to add a language. |
| `backend/strdub/config.py` | Every setting: defaults, `config.toml`, `STRDUB_*` environment variables. |
| `backend/strdub/server.py` | The HTTP API: `/health`, `/jobs/{id}`, `/jobs/{id}/clips/{n}`, `/shutdown`. |
| `backend/strdub/engine.py` | Jobs, scheduling, timing and fitting; the only module that ties the stages together. |
| `backend/strdub/source.py` | yt-dlp download, read while it is still downloading. |
| `backend/strdub/asr.py` | Speech windows (VAD), Whisper, splitting into sentences. |
| `backend/strdub/voice.py` | Demucs separation, ECAPA voiceprints, speaker clustering, reference clips. |
| `backend/strdub/translate.py` | Translation backends (`ollama`, `openai`) and their prompt. |
| `backend/strdub/tts.py` | Voice engines (`xtts`, `piper`) behind one interface. |
| `backend/strdub/textnorm.py` | Per-language clean-up before speech (numbers, currencies...). |
| `backend/strdub/audio.py`, `cache.py` | FFmpeg helpers; cache limits. |
| `backend/strdub/tray.py`, `native_host*.py` | Tray app; the launcher Chrome runs to start the server. |
| `backend/strdub/download.py` | Downloads the models the settings need. |

### Extending

- **A voice engine:** write a class with `name`, `cheap`, `clones`, `languages` and
  `synth(text, lang, speed, voice)` (see the `TTS` protocol in [`tts.py`](backend/strdub/tts.py)) and add a
  factory to `ENGINES`. Then `tts = "<name>"`.
- **A translation backend:** subclass `Translator` in [`translate.py`](backend/strdub/translate.py), implement
  `_complete(prompt)` (and `check()` to report problems), and add it to `make_translator`.
- **Text rules for a language:** add a function to `RULES` in [`textnorm.py`](backend/strdub/textnorm.py).
  Turkish has rules there because XTTS reads Turkish numbers with suffixes, decimals and currencies poorly.
- **An extension language:** copy `extension/_locales/en` to a folder named for the language and translate
  the messages; `{0}` marks a value the script fills in.

## Development

```
cd backend
uv run --with pytest python -m pytest tests
```

The tests cover settings, translation requests, text clean-up, cache rules, and the extension's messages (every
message used exists in every language). They need no GPU and no models. In the extension, check the scripts with
`node --check`. To see the extension's own log, set DevTools' console level to **Verbose**.

When YouTube changes something and downloads stop, updating yt-dlp usually fixes it:
`uv lock --upgrade-package yt-dlp`, then `uv sync`.

## Voice engine comparison

XTTS v2 was chosen after comparing it with Piper, Chatterbox and two Turkish F5-TTS fine-tunes on the same
Turkish sentences: intelligibility (transcribed back with Whisper), similarity to the original speaker (ECAPA),
speed and memory. Over 30 dubbed sentences from two videos, XTTS had 2.2% character errors and a similarity of
0.37, and it runs faster than real time (real-time factor 0.5–0.7). Chatterbox sounded closer to the speaker
(0.58) but ran 1.6–2.7× slower than real time; F5-TTS garbled short sentences (13% character errors).

## Limits

- Live streams are not supported (recordings of past streams are).
- People who speak very little (under 2 s in total) are read with the most similar speaker's voice.
- Where two people speak in the same sentence, the voice goes to one of them.
- Windows only for now: the tray app, the launcher and the CUDA setup are Windows-specific.

## Responsible use

StrDub is meant for watching videos yourself, in your language. It downloads the audio of the videos you dub
with [yt-dlp](https://github.com/yt-dlp/yt-dlp), which YouTube's Terms of Service do not permit. With XTTS it
imitates the voices of the people in the video. The dubbed audio stays in a local cache and is deleted after a
day. Do not publish it, and do not use StrDub to put words in a real person's mouth.

## License

StrDub's own code is under the [MIT License](LICENSE). The models are not part of this repository; they are
downloaded during setup and each comes with its own license. In particular, **XTTS v2 is under the Coqui Public
Model License, which allows non-commercial use only**, and TranslateGemma under the Gemma Terms of Use. See
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) for the models, the libraries and the bundled IBM Plex fonts.
