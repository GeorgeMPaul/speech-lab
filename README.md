# Speech Elf

A private web app for speech-language pathologists (SLPs). Runs on your own computer
(Windows or Mac), with a personal login for each user. Four tools:

1. **Transcribe** — upload one or many audio files (Tamil or English) at once.
   Each file is transcribed in turn, its transcript streaming in live, and each
   gets its own editable, downloadable text. A **timeline** with clips cuts a recording as an
   audio or video editor does (split, trim, remove, undo, zoom), before or after
   transcription: it stays one recording with one transcript. Correct the text line
   by line beside its times, with **replay controls** (replay a line, repeat, slow
   down, skip back). **Pick the model**: Whisper small, medium
   or large-v3, or one of five [other local models](#tamil-indic-and-verbatim-models).
   **Verbatim** style, the default, aims to keep informal Tamil, repeats and fillers, and
   shows pauses with their length, such as `(2.4)`, and clear held sounds, such as `s::o`.
   Words the model was unsure of are underlined. **Plain** leaves pauses out.
   For recordings with two or three people, **Speakers** labels each line `S1`, `S2` or
   `S3`, and a name typed once changes them all.
   Auto uses the Whisper model set in `config.env` only for English in Plain style.
   Tamil results also come with a **Tanglish** (Tamil written in English letters)
   version. Download as Word (`.docx`), PDF or text, with your corrections or
   as the model first wrote it, individually or all together. The **edited audio**, with only
   the clips you kept, downloads as MP3 or WAV. Powered by
   [faster-whisper](https://github.com/SYSTRAN/faster-whisper) running locally.
2. **Text to IPA** — convert English or Tamil text to the International Phonetic
   Alphabet, with a word-by-word breakdown (plus Tanglish for Tamil). Powered by
   [phonemizer](https://github.com/bootphon/phonemizer) + espeak-ng, fully offline.
3. **Morphology** — SALT-style morphological analysis of a transcript (English
   or Tamil). The text is split into utterances (speaker labels like `C:` are
   recognised); each word gets its part of speech, lemma, tense and
   morphological features, with per-utterance **noun and verb counts** and a
   summary report (utterances, total words, MLU in words/morphemes,
   type–token ratio, noun:verb ratio, tense distribution). English uses
   [spaCy](https://spacy.io); Tamil uses either
   [Stanza](https://stanfordnlp.github.io/stanza/) (default, no extra install)
   or [ThamizhiMorph](https://github.com/sarves/thamizhi-morph) FSTs
   (more detailed morpheme analysis — needs [Foma](https://fomafst.github.io/)'s
   `flookup` on PATH, or set `THAMIZHI_FLOOKUP`; the FST models download
   automatically on first use). Language models download once on first
   analysis, then everything runs offline. Each speaker is summarised separately, and
   fillers, immediate repeats and broken-off words can be left out, as in SALT. Tamil tense
   is read from the verb endings (`backend/tamil_verbs.py`), written and spoken.
4. **Text extraction** (OCR) — pull the text out of uploaded documents, whether they're *digital*
   PDFs (with a real text layer) or *scanned* pages and photos. Every page is
   classified: digital pages are read straight from the embedded text layer
   (perfect, instant) via [PyMuPDF](https://pymupdf.readthedocs.io), scans are
   rendered, cleaned up and OCR'd. **Two engines, switchable in the UI** —
   [Tesseract](https://github.com/tesseract-ocr/tesseract) (fast, best on
   printed text, gives word-level confidence) and
   [EasyOCR](https://github.com/JaidedAI/EasyOCR) (better on photos and messy
   scans). Everything is configurable from the page: languages, engine, DPI,
   page range, image cleanup (deskew / denoise / contrast / binarize /
   sharpen / invert), plus one-click presets (Clean scan · Photo · Dense text ·
   Faint/handwriting). Results carry the **full record** — per-page text,
   block/line/word geometry, per-word confidence, skew and rotation angles,
   detected script and orientation, confidence histograms and low-confidence
   word lists — viewable as text, a page-by-page breakdown, a sortable word
   table, a **box overlay drawn on the page image**, or raw JSON. Download as
   `.txt`, `.json`, or a **searchable PDF** with an invisible text layer.

The **Text to IPA** and **Morphology** tabs also support **live dictation**:
pick the language, press the mic button and speak — short clips are cut at
natural pauses and transcribed by this server's own Whisper models, so the
text appears as you talk and nothing leaves the machine. Works in any browser.
Set `DICTATION_MODEL=small|medium|large` to trade speed for accuracy
(default `small`).

Each tab has a short **How to use this**, closed until you open it. The app starts in
dark mode; the sun or moon button switches, and the browser remembers the choice.

**Privacy:** audio, text and documents are processed only on this machine. No
cloud APIs, no API keys, no recurring cost. Internet is needed once to install
dependencies and download the Whisper model — and afterwards only if you use
the app from another device. Nothing on the pages loads
from the internet either.

---

## Easy install (Windows and Mac)

For using Speech Elf on your own computer, without any technical steps. The files are on
the [releases page](https://github.com/GeorgeMPaul/speech-lab/releases/latest).

| | Windows | Mac |
|---|---|---|
| Needs | Windows 10 or 11, 64-bit | Apple chip (M1 or later), macOS 15 or later |
| File | `Speech-Elf-Setup.exe` | `Speech-Elf.dmg` |
| Install | Open it. No administrator password is needed. | Open it and drag Speech Elf onto Applications. |
| The first time | If Windows says it protected your PC: **More info**, then **Run anyway**. | If macOS refuses: **System Settings > Privacy & Security > Open Anyway**. |

Both warnings appear because the files carry no paid certificate. Only continue with a file
from the releases page above.

Then start Speech Elf. A small window opens, and the browser asks for a name, a password and
an authenticator app, and downloads the speech models once (1 to 3.6 GB). After that it
works without the internet. Keep the small window open while you use it.

Forgot the password, or have a new phone? Press **Forgot password or new phone** in the small
window. Your recovery key then opens what you saved before. **Speech models** adds another size,
such as a smaller one if transcription is slow.

Only this computer can open it. Accounts and models are kept in `%LOCALAPPDATA%\Speech Elf`
or `~/Library/Application Support/Speech Elf`; a new version keeps them. On Windows the
uninstaller asks whether to delete them. On a Mac, delete that folder yourself. EasyOCR,
Verbatim Whisper (English) and the models that need a Hugging Face login are not included. English
is transcribed with Whisper, which leaves out most uh and um.

`installer/build.py` makes these files, and `.github/workflows/installers.yml` builds them
and tries them out on a Windows and a Mac computer.

## Quick start (Windows)

Everything runs on your own computer. You need 64-bit Windows 10 or 11, about 8 GB
of free memory for the most accurate model, about 15 GB of free disk space, and
a phone with an authenticator app such as Google Authenticator.

**Set up, once**

1. Install [Python 3.12, 3.13 or 3.14](https://www.python.org/downloads/) — tick **"Add Python to PATH"** during install.
2. On this page choose **Code → Download ZIP**, and unzip it somewhere that isn't
   copied to a cloud (not OneDrive, Google Drive or Dropbox).
3. *(For Text to IPA)* Install [eSpeak NG](https://github.com/espeak-ng/espeak-ng/releases) — the `.msi` installer, with its defaults.
4. *(For Text extraction)* Install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) — see below.
5. Double-click **`run.bat`**. The first start downloads several GB and can take a long time.
6. In the black window, choose a username and a password of at least 12 characters,
   then scan the QR code with the authenticator app.
7. The browser opens <http://localhost:8000>, which only this computer can open. If
   it doesn't load yet, wait a minute and refresh. Sign in and save the recovery
   key: it is shown once.
8. Try a short recording without patient data. The speech model (about 3 GB)
   finishes downloading before the first transcript appears.

**Each time:** double-click `run.bat` and keep its window open. Close it to stop. (Under
its own Windows account, press a key in the window instead; see [Security](#security).)

**With no internet at all:** use `run-offline.bat`. Use each model once with
`run.bat` first, so that it is on the computer.

**Less than 8 GB of free memory:** open `config.env` (made at the first start) in Notepad
and change `large` to `medium` on both lines.

**Forgotten password:** run `.venv\Scripts\python backend\auth.py add YOUR-USERNAME`
in this folder. You need the recovery key to open what you saved before.

**Keep patient data safe:** turn on BitLocker or device encryption, lock the screen, and
remember that downloaded transcripts are ordinary files that Speech Elf no longer protects.

## Quick start (Mac)

```bash
brew install espeak-ng
brew install tesseract tesseract-lang   # Text extraction (tesseract-lang adds Tamil etc.)
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
python backend/auth.py setup            # password + authenticator app
cd backend && uvicorn main:app --host 127.0.0.1 --port 8000
# app at http://localhost:8000
```

## Setting up Text extraction

The Text extraction tab works with either engine — install one, or both and switch between
them in the UI. The tab tells you exactly what's missing and how to fix it, so
you can also just open it and read the notice.

**Tesseract** (recommended — fast, word-level confidence, searchable-PDF export)

- **Windows:** run the [UB Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki).
  On the *Additional language data* screen, tick every language you'll scan
  (**Tamil** and **English** at minimum). The installer does **not** add
  Tesseract to `PATH`, so set the path in `config.env`:
  `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe`
- **Mac:** `brew install tesseract tesseract-lang`
- Adding a language later: drop its `.traineddata` file into the `tessdata`
  folder (get them from [tessdata_best](https://github.com/tesseract-ocr/tessdata_best)).

**EasyOCR** (a second opinion on curved or low-contrast text; it can't read Tamil, so
those pages go to Tesseract)

- `pip install easyocr` — no system install. It reuses the PyTorch that Stanza
  already pulls in, and downloads a detector + recogniser model the first time
  you use each language, then runs offline. Slower than Tesseract on CPU.

Optional: `pip install opencv-python-headless` gives better denoising and a
faster Otsu threshold. Without it, Pillow + NumPy do the same jobs slightly
more slowly.

**Which settings to use.** Start from a preset:

| Preset | Use it for |
|---|---|
| **Clean scan** | Flatbed scans of printed pages. Tesseract, 300 DPI, deskew + binarize. |
| **Photo / phone camera** | Photographed pages — uneven light, slight angle. Tesseract, denoise, extra contrast. |
| **Dense text** | Small print, journals, multi-column reports. 400 DPI, automatic layout analysis. |
| **Faint / handwriting-ish** | Pale photocopies, forms, block handwriting. Slowest, most aggressive cleanup. |

Then tweak anything: **Document handling** decides whether an existing PDF text
layer is trusted (`Auto`), ignored (`Read every page as a scan` — useful when a PDF has a bad
OCR layer already baked in), or used exclusively (`Text layer only` — instant,
never runs OCR). Under **Advanced**, `PSM` controls how the page is segmented
(6 = one uniform block, 11 = sparse/scattered text), and **Min confidence**
drops words the engine isn't sure about.

Every scanned page is first turned upright, evened out where light falls unevenly, and
freed of table lines. Ruled tables come out with a tab between columns. If a page is
plainly in a language you didn't pick, that language is added and the result says so.
Multi-page TIFFs are read in full.

## Configuration — `config.env`

Loaded automatically by `run.bat`. Key settings:

- `WHISPER_MODEL` — model used when "Auto" is chosen: `small` | `medium` | `large`.
- `WARMUP_MODEL` — pre-load a model at startup so the first transcription
  isn't a slow cold start.
- `THAMIZHI_FLOOKUP` — path to Foma's `flookup` for the ThamizhiMorph engine.
- `TESSERACT_CMD` — path to `tesseract.exe` (needed on Windows; the installer
  doesn't add it to `PATH`).
- `OCR_ENGINE` — what "Auto" resolves to: `auto` | `tesseract` | `easyocr`.
- `OCR_DPI` — default render resolution for scanned pages (the UI overrides it).
- `OCR_MAX_PAGES` / `OCR_MAX_PIXELS` / `MAX_OCR_MB` / `MAX_AUDIO_HOURS` — safety limits.
- `EASYOCR_MODEL_DIR` — where EasyOCR caches its downloaded models.

## Using it from another device

On its own, `run.bat` serves this computer only. [Tailscale](https://tailscale.com)
can give it an address (yours will differ), <https://your-computer.your-tailnet.ts.net>,
in one of two ways. Either way, traffic is encrypted all the way to this computer, so no
company in between can read it. The address works while Tailscale and Speech Elf are both
running, and everyone still needs a Speech Elf account that you approve.

| | Private network | Open to the internet (Funnel) |
|---|---|---|
| Who can open the sign-in page | People you share this computer with in Tailscale | Anyone |
| What they install | Tailscale | Nothing |
| Turn it on | `go-private.bat` | `go-public.bat` |

**Open to the internet.** Read [Security](#security) first. `go-public.bat` needs the
separate Windows account and asks you to type PUBLIC. Until it has run, Speech Elf refuses
every visitor who comes from the internet, even if Funnel itself is on. Then send people the
address: they choose **Create an account**, and you approve them under **People**.

**Private network**

- **Let someone in:** [Tailscale machines](https://console.tailscale.com/admin/machines) →
  the menu beside this computer → **Share** → enter their email. They install Tailscale
  and accept. Then they create a Speech Elf account, which you approve.
- **Let them reach Speech Elf only**, not other ports on this computer: set that in the
  Tailscale access rules (`autogroup:shared`, `tcp:443`).
- **Take access away:** the same **Share** window → **Revoke invite**, and
  `auth.py remove <name>`.
- **Check which one is on:** the **People** page says so. `tailscale serve status` shows
  `tailnet only` or `Funnel on`.

## User accounts

Nothing works without signing in: every page, upload and result needs it, on
this computer as well as from outside. The first account is made when
`run.bat` starts, and that person approves everyone else.

- **New person:** they choose **Create an account** on the sign-in page, pick a
  password and link an authenticator app (Google Authenticator, Microsoft
  Authenticator, ...). They get an approval code.
- **Forgotten password or lost phone:** the same, through **Forgot password or lost
  phone**. The old login keeps working until the reset is approved.
- **Approving:** open **People** at the top of the app. It shows how many requests
  are waiting; there are no emails. Speak to the person, type the code they give
  you, and approve. The code proves the request is really theirs.
- **Asked on a public website (optional):** see below. These requests show a name and
  email address instead of a code.
- **If the approver is locked out:** run `add` with their name on this computer.

```
.venv\Scripts\python backend\auth.py add meera      # add or reset someone right here
.venv\Scripts\python backend\auth.py list
.venv\Scripts\python backend\auth.py remove meera
```

If Speech Elf runs under its own Windows account, type
`set SPEECH_ELF_DATA=C:\ProgramData\SpeechElf\data` in the same window first.

### Accounts asked for on a public website (optional)

People can ask for an account on a website before they can reach this computer.
This is off unless `website.key` exists, so a copy you run for yourself never
contacts a website. It also can't work while Speech Elf runs under its own Windows account,
which blocks outgoing connections, and it isn't needed once the sign-in page is public: people
then create their account in the app.

- **What the website sees:** nothing readable. The visitor's browser hashes the
  password, makes the authenticator key and encrypts it all for this computer
  (P-256 ECDH, HKDF-SHA256, AES-256-GCM). The website keeps the sealed request for up
  to 14 days.
- **Collecting:** this computer asks the website for requests every 5 minutes and
  when **People** is opened. It signs each call (Ed25519), saves the requests here and
  then deletes them there. Nothing connects in. `run-offline.bat` never does this.
- **Approving:** there is no approval code, so approve only a person *and* an exact
  email address you recognise. On a private network, then share this computer with that
  address in Tailscale.
- **Limits:** such a request can only become a new account. It can't reset a login or
  replace an existing name.
- **What you rely on:** the website supplies the encrypting page, so whoever can change
  the website could change that page. Protect that account with two-step login.
- **Set up:** `.venv\Scripts\python backend\website.py setup https://example.org` makes
  `website.key` and prints the two public keys for the website. Keep the file private.
  If it is lost or seen by someone else, delete it, run this again and update the website.

### How it works

- Passwords: at least 12 characters, stored only as salted PBKDF2-SHA256 hashes
  (600,000 rounds). The authenticator keys in `users.json` have to be readable by
  the app, so protect that file like a password.
- Each authenticator code works once.
- After 5 wrong tries on an account there is a wait of 1 minute, doubling to 15.
  Tries from outside, on this computer and on a device you have signed in on before are
  counted separately, so a stranger can't lock you out of your own device. 20 wrong
  tries from one address block that address.
- You are signed out after 60 minutes without use, after 12 hours in any case,
  and whenever the server restarts.
- **Only the uploader has their files.** The server keeps no recordings or
  transcripts: an upload is on this computer's disk only while it is processed.
  Saved copies are in the uploader's own browser, encrypted. Each person gets a
  recovery key at their first sign-in, shown once. After a password reset, only
  that key opens their earlier copies; nobody else, the approver included, can.
  Without it they are lost. Saved copies don't move between browsers.
- This means no routine access for whoever runs the computer, not that access is
  impossible: a file has to be readable here while it is being transcribed.
- **Backups:** `users.json` also holds everyone's locked keys, so losing it would make every
  saved transcript unreadable. The app keeps a copy for each day it changes, the last 30, in
  `backups` beside it. Set `BACKUP_DIR` in `config.env` for a second copy on another drive.
  To restore: stop the app, copy the newest good one over `users.json`, and start it again.
  Protect these copies like a password. A person you remove stays in older copies.
- `logs/login.log` records sign-ins, failures and blocks with time and address.

---

## Security

**Run it under its own Windows account.** Do this before anyone else can reach it.
Open PowerShell with "Run as administrator" in this folder:

```
powershell -ExecutionPolicy Bypass -File windows\isolate.ps1
```

From then on `run.bat` starts Speech Elf as the Windows user `SpeechElf`, which can't open
your private files, change the program or connect out. Use every model once before
this, and run it again after you add a model or move the folder. Closing the `run.bat`
window then doesn't stop Speech Elf: press a key in that window, or run
`schtasks /end /tn "Speech Elf"`. `-Undo` at the end of the command reverses it. Files outside your own user folder
that every user of the computer may read, on a second drive for example, stay readable.

**Before `go-public.bat`:** have someone independent test the app, make sure your ethics
approval covers a public sign-in page, turn on BitLocker, and keep the computer updated.

**Turn public access off at once:** `go-private.bat`. To stop everything, press a key in the `run.bat` window.

**See what is going on:** the **People** page lists wrong tries, blocks and sign-ins
from new addresses in the last 7 days, and can remove a person, sign everyone out and
stop new requests. Everyone is shown their own last sign-in.

**Security updates:** `run.bat` checks once a week and tells you. To check now:
`.venv\Scripts\python backend\check_updates.py`.

**Found a flaw?** Please tell the owner privately, not in a public issue.

---

## Choosing a Whisper model

Set via `WHISPER_MODEL` in `config.env`.

| Model    | Download | RAM needed | Tamil quality | Speed on CPU         |
|----------|----------|------------|---------------|----------------------|
| `small`  | ~480 MB  | ~2 GB      | Good          | ~1× realtime         |
| `medium` | ~1.5 GB  | ~4 GB      | Very good     | Slower (~3× audio length) |
| `large`  | ~3 GB    | ~8 GB      | Best          | Slowest              |

**Recommendation:** `large` for Tamil accuracy if the machine has 8 GB+ RAM;
otherwise `medium`.

### Tamil, Indic and verbatim models

Five more local models are in the same **Accuracy model** list. A model that
isn't on this computer is greyed out. For Tamil and mixed
recordings, "Auto" uses the first of these that is installed: IndicConformer Tamil,
Indic-Transcribe, IndicConformer. For English in Verbatim style it uses Verbatim
Whisper, or Whisper if that isn't installed. In Plain style it uses Whisper for English. Whisper leaves out nearly every "uh" and
many repeats.

In a test on public recordings, Whisper large-v3 wrote 0 of 17 "uh" and "um" sounds and
Verbatim Whisper wrote all of them. On slurred speech (cerebral palsy, one speaker,
224 words) Verbatim Whisper got 70 words wrong and Whisper large-v3 got 30. Compare
both when speech is slurred. (Those transcripts were partly made with Whisper, which
favours it.)

IndicConformer Tamil also checks the pauses: the voice detector takes some quiet
speech for silence, and a silence with words in it isn't shown as a pause. Install
it even if you use another model. `PAUSE_SECONDS` in `config.env` sets the shortest
pause shown (default 0.5).

| Model | Languages | Licence | Folder in `backend/models/` |
|---|---|---|---|
| Verbatim Whisper ([JacobLinCool/whisper-large-v3-turbo-verbatim-1](https://huggingface.co/JacobLinCool/whisper-large-v3-turbo-verbatim-1)) | English | MIT | `whisper-verbatim-en` |
| Tamil Whisper ([vasista22/whisper-tamil-large-v2](https://huggingface.co/vasista22/whisper-tamil-large-v2)) | Tamil | Apache 2.0 | `whisper-tamil-large-v2` |
| IndicConformer Tamil ([OpenVoiceOS export](https://huggingface.co/OpenVoiceOS-Model-Exports/ai4bharat-indicconformer-ta-onnx) of [ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large](https://huggingface.co/ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large)) | Tamil | MIT | `indic-conformer-ta` |
| IndicConformer ([ai4bharat/indic-conformer-600m-multilingual](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual)) | Tamil (as set up here) | MIT | `indic-conformer-600m` |
| Indic-Transcribe ([bodhan-ai/indic-transcribe-core](https://huggingface.co/bodhan-ai/indic-transcribe-core)) | Tamil, English | Indic Open Model License v1.0 | `indic-transcribe-core` |

- The IndicConformer models and Indic-Transcribe ignore the **Spelling key**.
- Indic-Transcribe's licence needs the makers' permission to host it for other
  people, unless you're a nonprofit, government or academic user.

Versions used, for citing or downloading again (the last two need `hf auth login`
and their terms accepted):

```
OpenVoiceOS-Model-Exports/ai4bharat-indicconformer-ta-onnx  10e43940d12106763c3aebe1922b70d37fc0c6fd
JacobLinCool/whisper-large-v3-turbo-verbatim-1 c7430ca44055c70c9a13d6bcfcdf62baa3cb2902
vasista22/whisper-tamil-large-v2               3a873037a83df3ef2f62cc40ea38f6568db194d9
ai4bharat/indic-conformer-600m-multilingual    2a77d305038dfc502fd9464e7d028b90381976cb
bodhan-ai/indic-transcribe-core                fbc3f7fa0c35b68b5a1ee08f5dfd7c4d8099b0f0
```

`hf download <model> --revision <version> --local-dir backend/models/<folder>`
fetches all but the two Whisper models as they are. Those must also be converted, in a
separate environment with `transformers<5`, `torch` and `ctranslate2`. Their
downloads have no `tokenizer.json`; save one there first with
`WhisperTokenizerFast.from_pretrained(folder).backend_tokenizer.save(...)`:

```
ct2-transformers-converter --model <download folder> --output_dir backend/models/whisper-tamil-large-v2 --copy_files tokenizer.json preprocessor_config.json --quantization float16
ct2-transformers-converter --model <download folder> --output_dir backend/models/whisper-verbatim-en --copy_files tokenizer.json preprocessor_config.json --quantization int8
```

### Telling speakers apart

This needs two small models (about 32 MB) in `backend/models/speakers/`. Voices are
compared only within one recording, and nothing about a voice is kept.

| Save as | Download | SHA-256 |
|---|---|---|
| `segmentation.onnx` | `model.onnx` from [sherpa-onnx-pyannote-segmentation-3-0.tar.bz2](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models) (pyannote segmentation 3.0, MIT) | `220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079` |
| `voices.onnx` | [wespeaker_en_voxceleb_resnet34_LM.onnx](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) (WeSpeaker, CC BY 4.0) | `ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b` |

### Comparing the models

```
cd backend
..\.venv\Scripts\python compare_models.py run "C:\path\recording.mp4"
```

This writes `comparison/comparison.html` with every model's output side by side,
speed and memory. Network access is blocked while the models run. For error
rates, save a hand-checked transcript as `comparison/reference/<recording>.txt`
and run `compare_models.py report`. The folder holds full transcripts, so
protect it like the recordings. Git ignores it.

---

## Project structure

```
speech-lab/
├── backend/
│   ├── main.py            # FastAPI app + session auth + static file serving
│   ├── auth.py            # user accounts (users.json), two-step login, sessions + CLI
│   ├── media.py           # opens recordings safely
│   ├── pdf.py             # transcripts as PDF (fonts/: Noto, SIL Open Font License)
│   ├── check_updates.py   # security updates for the packages
│   ├── first_start.py     # first account and model download of the installed version
│   ├── places.py          # where the models are kept
│   ├── website.py         # collects accounts asked for on a public website (optional)
│   ├── marks.py           # pause and long-sound marks, kept out of word counts
│   ├── speakers.py        # tells up to three speakers apart
│   ├── transcription.py   # faster-whisper wrapper (lazy-loaded models)
│   ├── ipa.py             # phonemizer/espeak-ng wrapper, Tamil auto-detect
│   ├── tanglish.py        # Tamil → Tanglish romanization
│   ├── morphology.py      # SALT-style analysis (spaCy / Stanza)
│   ├── thamizhi.py        # ThamizhiMorph FST engine
│   ├── ocr.py             # reads documents (Tesseract / EasyOCR)
│   └── requirements.txt
├── frontend/
│   ├── index.html         # the four tools, no build step
│   ├── login.html         # sign-in page
│   ├── setup.html, setup.js  # first start of the installed version
│   ├── account.html       # ask for an account or a reset
│   ├── people.html        # approve requests
│   ├── theme.js           # dark or light, and the button that switches
│   ├── notify.js          # notifications and questions
│   ├── vault.js           # encrypts each person's saved copies in the browser
│   ├── fonts/             # lettering, served locally (SIL Open Font License)
│   ├── styles.css
│   ├── docx.js            # makes Word documents in the browser
│   ├── download.js        # the Download button and its menu
│   ├── lines.js           # correcting the transcript line by line, and undo
│   ├── timeline.js        # cutting a recording into clips
│   ├── replay.js          # playback controls for each recording
│   └── app.js
├── config.example.env     # copied to config.env at the first start
├── config.env             # model and path settings (not committed)
├── run.bat                # Windows launcher (this computer only)
├── run-offline.bat        # the same, without contacting the internet
├── go-public.bat          # opens the sign-in page to the internet (off by default)
├── go-private.bat         # closes it again
├── installer/             # makes the Windows and Mac installers (see Easy install)
├── windows/isolate.ps1    # runs the app under its own Windows account
└── tests/                 # attacks on the app, with made-up people
```

## API

| Method | Path              | Body                                  | Returns |
|--------|-------------------|---------------------------------------|---------|
| POST   | `/api/transcribe` | multipart: `file`, `language` (auto/ta/en/mix), `model`, `hotwords`, `verbatim` (true/false), `people` (1 to 3, 0 if not known), optional `start` and `end` in seconds (`2,14` and `8,` keep 2–8 and 14 to the end) | NDJSON stream → `{language, duration, text, segments[]}` |
| POST   | `/api/dictate`    | multipart: `file` (short mic clip), `language`, `hotwords` | `{text, language, tanglish}` |
| POST   | `/api/audio` | multipart: `file`, `kind` (`mp3`/`wav`), `start`, `end` | the kept parts as one audio file |
| POST   | `/api/transcript/pdf` | JSON: `{items: [{title, about, text, tanglish}]}` | PDF |
| POST   | `/api/ipa`        | JSON: `{text, language}` (auto/ta/en) | `{language, ipa, words[]}` |
| POST   | `/api/morphology` | JSON: `{text, language, tamil_engine}` (auto/ta/en · stanza/thamizhi) | `{language, engine, utterances[], summary}` |
| POST   | `/api/login`      | JSON: `{username, password, code}`    | session cookie |
| POST   | `/api/logout`     | —                                     | clears session |
| GET    | `/api/me`         | —                                     | current user |
| GET    | `/api/health`     | —                                     | model status |

## Notes & limits

- Supported uploads: audio (MP3, WAV, M4A, OGG, FLAC, AAC…) and video (MP4,
  MOV, MKV…) — the audio track is extracted automatically (PyAV, no ffmpeg
  install needed). Max upload 200 MB (`MAX_UPLOAD_MB`).
- The first transcription after starting the server is slower (model loads
  into memory once) — use `WARMUP_MODEL` to avoid this.
- Long silences are skipped automatically (VAD filter), which speeds up
  therapy-session recordings considerably.
- Tamil IPA comes from espeak-ng's Tamil rules. Tamil script is largely
  phonetic, so quality is good, but exact narrow transcription of dialectal
  variation isn't captured — fine for therapy worksheet use.
- The server binds to `127.0.0.1` (this computer only). See "Using it from another device".
