# PLC VoiceLogic – Offline Voice-to-Ladder Programming Platform

Describe how a machine should operate, by speaking into the browser, uploading a recording or typing. The application transcribes speech **offline** with Vosk. You review and correct the text, and a **deterministic, rule-based** engine builds one validated logic model (IR). The editable ladder diagram, the IEC 61131-3 Structured Text, the validator, the simulator and every export are generated from that one model.

- No generative AI and no cloud services. No ChatGPT, OpenAI, Gemini, Claude, Ollama or API keys.
- Speech recognition uses Vosk, a conventional statistical speech recogniser that runs locally. Interpretation, logic construction, validation and code generation are rule-based and repeatable: the same input always gives the same output.
- After installation, the application works without internet access. It makes no CDN, font or other external requests.

> **Not a safety tool.** Generated logic must be reviewed and tested by qualified personnel. Safety functions such as emergency stops and guard monitoring must be built with safety-rated hardware. The simulator is a software model and is not connected to a PLC.

## Requirements

| Component | Tested version | Purpose |
|---|---|---|
| Node.js | 24.5 (22.13+ or 23.4+ required for `node:sqlite`) | Backend, build, tests |
| Python | 3.14 (3.9 or newer) | Vosk speech worker |
| Vosk (pip) | 0.3.45 | Offline speech recognition |
| Vosk model | vosk-model-small-en-us-0.15 | English acoustic and language model |
| FFmpeg / FFprobe | 9.0 (any recent build) | Audio validation and conversion to 16 kHz mono PCM |
| Microsoft Edge or Chrome | current | User interface (MediaRecorder for recording) |

## Installation (one time, with internet)

```bash
npm install                                   # all workspaces
pip install -r speech/requirements.txt        # Vosk
# Download a Vosk model once and unpack it into speech/models/, e.g.
#   speech/models/vosk-model-small-en-us-0.15/am/...
# (or set VOSK_MODEL_PATH to the unpacked folder)
# Install FFmpeg and make sure ffmpeg and ffprobe are on PATH
# (or set FFMPEG_PATH / FFPROBE_PATH)
```

The application never downloads models by itself. **Settings → Load and verify model** checks the installation.

## Running

```bash
npm run dev        # backend http://127.0.0.1:5000 + frontend http://127.0.0.1:5173
# or, production style (one process, serves the built UI):
npm run build && npm start      # http://127.0.0.1:5000
```

Open http://localhost:5173 (dev) or http://localhost:5000 (start). Microphone access requires `localhost` or `127.0.0.1`. The backend binds to 127.0.0.1 only.

Optional environment variables: `PORT`, `HOST`, `PLC_STORAGE_DIR`, `VOSK_MODEL_PATH`, `PYTHON_PATH`, `FFMPEG_PATH`, `FFPROBE_PATH`.

## Testing

```bash
npm test           # core (parser, engine, ladder, validator, simulator, consistency) + server (API, speech pipeline)
npm run test:e2e   # builds the UI and runs Playwright against the real backend, in the installed Microsoft Edge
npm run typecheck
```

The speech tests use real audio fixtures in `server/test/fixtures`, recorded offline with Windows text-to-speech and converted with FFmpeg: WAV, MP3, M4A, OGG, WebM, silent, corrupted and truncated files. The end-to-end recording test feeds `start_stop.wav` to the browser as a fake microphone, so recording → upload → Vosk → review runs for real. A network guard test checks that no outbound connections are attempted.

## Architecture

```
core/     Shared, framework-free TypeScript engine (used by the server and the browser)
  ir/          Zod schema of the intermediate representation, editing operations, IR hash, instruction registry
  parser/      normalisation, lexicon (keyword dictionaries), grammar and condition parsing, clarification issues
  engine/      rule engine: parser result → validated IR (seal-in, TON/TOF/TP, CTU, set/reset, interlocks)
  codegen/     deterministic IEC 61131-3 Structured Text generator
  ladder/      SVG ladder renderer (the same SVG is shown in the editor and exported as SVG/PNG/PDF)
  validator/   static validation, codes V001–V100
  simulator/   scan-cycle simulator (IEC TON/TOF/TP/CTU/CTD semantics, edge detection)
  adapters/    compiler adapters: IEC 61131-3 implemented; Siemens, Rockwell, Mitsubishi, Schneider and Omron declared, not implemented
server/   Express REST API, SQLite (node:sqlite), Vosk worker, FFmpeg conversion, exports (pdfkit, resvg)
  src/controllers, services, routes, schemas, database/migrations, utils
client/   React + Vite + Tailwind + Zustand + React Router + Lucide UI
speech/   transcribe.py (Vosk worker), requirements.txt, models/
```

The engines live in `core/`, so the browser (live validation, simulation, code preview) and the server (authoritative generation, validation, exports) run the same code. The spec's `server/src/engines` and `adapters` folders are therefore provided by `core/src`. The server services are thin wrappers around it.

**Consistency:** the Structured Text header contains the hash of the IR it was generated from. The validator (V100) and the code editor compare it with the current model. Manually edited code is stored and labelled as manually modified and is never executed.

## Supported instructions

Implemented end to end (IR, ladder, ST, validation, simulation):

- **Basic ladder:** NO/NC contacts, output coil, negated coil, internal relay, set/reset coils, series and parallel branches (nested), seal-in/latching
- **Logic:** AND, OR, NOT
- **Edges:** rising (P / R_TRIG) and falling (N / F_TRIG) contacts
- **Timers:** TON, TOF, TP, plus done bit (.Q) and elapsed time (.ET)
- **Counters:** CTU (with reset), CTD (with load), done bit and current value (.CV)
- **Comparisons:** EQ, NE, GT, GE, LT, LE
- **Math and data:** ADD, SUB, MUL, DIV, MOD (with a division-by-zero guard), MOVE
- **Patterns:** start/stop with seal-in, permissives and interlocks, forward/reverse interlock check, alarm/fault latch, emergency-stop as standard logic

Planned (listed in Documentation, not offered or generated): XOR/XNOR, retentive timer (TONR), CTUD box, ABS, scaling, bit operations, sequencers and state machines, star-delta, PID, high-speed counters and communication instructions. The parser reports unsupported requests, such as PID, flashing, communication, motion, analog setpoints, star-delta and sequencers, instead of approximating them.

## Data and security

- SQLite database in `server/storage/plcvoicelogic.db` (WAL, foreign keys, transactions). Audio is kept in `server/storage/audio/` with UUID file names. Backups go to `server/storage/backups/` (Settings → Create backup).
- Uploads: extension allow-list, magic-byte check, 25 MB limit, single file, FFprobe validation. FFmpeg runs without a shell and paths are protected against traversal.
- Strict Content Security Policy (`'self'` only), JSON body limit, and error responses without filesystem paths.
- Autosave runs about 1.2 s after each edit, with a local draft for recovery after an interruption and named versions you can restore.

## Known limitations

- Only the generic IEC 61131-3 target is implemented. Vendor adapters are architecture only, and no vendor project files are produced.
- English instructions only, with the bundled small English model.
- One program (MAIN) per project in the editor. The IR supports more.
- The test suite uses Vitest (a Jest-compatible API) instead of a separate Jest installation.
