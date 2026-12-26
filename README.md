# PLC Voice Logic

Say or type what a machine should do, and get a ladder diagram (IEC 61131-3) for it.

- **Speech to text** runs on your own computer with OpenAI Whisper.
- **Your own rule-based engine** reads the text, builds the ladder and checks it. No AI ever makes a rung.
- **Groq (optional)** only helps with free wording: it turns any text into short, clear sentences for the engine. You check them before a ladder is drawn.

> Draft only. A qualified PLC engineer must check and test every ladder before use. Emergency stops need separate safety-rated hardware.

## How it works

1. Upload audio, record your voice, or type a text. Then click **Generate Ladder Logic**.
2. The engine tries first. If it can draw everything, you see the ladder and a button **Improve with AI**.
3. If the engine refuses a part, the text goes to Groq (the app asks you before the first time).
4. You see your text and the sentences of Groq side by side. You can edit them. If something is missing or unclear, you get questions with choices.
5. The ladder is drawn only after you click **Confirm and generate**.

Normal code checks every answer of Groq: no number, time or device may be lost or added, every sentence must come from your text, and the engine must accept it. If the engine cannot build a part, the app says which one.

Without a key, without internet or when the free limit is used up, the app works with the engine alone.

## Privacy

Voice is processed on this computer. Text is sent to Groq only when you use AI. Answers of Groq are remembered in `backend/ai_answers.json` on this computer, so the same text does not use the free limit twice.

## Requirements

| Component | Purpose |
|---|---|
| Python 3.10+ | Backend (FastAPI, engine, Whisper) |
| Node.js 18+ | Frontend |
| FFmpeg | Audio format conversion (must be on PATH) |
| CUDA GPU (optional) | Faster transcription; CPU works but is slower |

## Installation

```bash
cd backend
pip install -r requirements.txt

cd ../client
npm install
```

Whisper downloads its model on the first run (`base`; set the environment variable `WHISPER_MODEL` to use another one, for example `large-v3`).

### Key for Groq (optional)

1. Make a free key at https://console.groq.com/keys
2. Copy `backend/.env.example` to `backend/.env`
3. Put the key there: `GROQ_API_KEY=...`

`backend/.env` is not saved by Git. Never put the key anywhere else. `GROQ_MODEL` is optional (default `openai/gpt-oss-120b`).

## Running

```bash
npm run dev
```

This starts the backend (port 8000) and the page (port 5173). Open http://localhost:5173. Press Ctrl+C to stop both.

Microphone recording requires `localhost` or `127.0.0.1`.

## Tests

```bash
cd backend
python -m pytest tests
```

The tests use a fake Groq. They need no key and no internet.

## Architecture

```
backend/          Python FastAPI server
  main.py             API endpoints
  plc/                The engine: text -> program -> rungs -> drawing
    pipeline.py         Runs all steps
    ai_rewriter.py      Asks Groq, corrects, remembers answers
    ai_prompt.py        Rules, wording and examples for Groq
    ai_checks.py        Checks the answers of Groq in normal code
  tests/              Tests and the simulator

client/           React + Vite + Tailwind CSS
  src/App.tsx         The page
  src/components/     Audio, text, review of the AI sentences, ladder, tables
```

## API

| Request | What it does |
|---|---|
| `POST /api/transcribe` | Audio file (form field `audio`) to text |
| `POST /api/generate-ladder` | `{"text": "..."}` to ladder, drawing and checks. Uses only the engine |
| `POST /api/interpret` | `{"text": "...", "answers": [], "agreed": true}` to sentences, assumptions and questions. Uses Groq and draws nothing |
| `GET /api/health` | Whether the speech model is loaded and whether a key is set (never the key) |
