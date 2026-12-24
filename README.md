# Voice to Text — Whisper Large-v3

A web application that converts spoken audio to text using the OpenAI Whisper Large-v3 model running locally. Upload an audio file or record your voice directly in the browser, and get an accurate transcription with no external API calls.

## Features

- **Audio Upload** — drag-and-drop or browse for WAV, MP3, M4A, WebM files (up to 100 MB)
- **Live Voice Recording** — record from your microphone with start, pause, resume and stop controls; real-time audio visualizer and timer
- **Accurate Transcription** — powered by Whisper Large-v3 running locally on your machine
- **Multilingual** — automatic language detection; supports English and many other languages
- **Results** — view, edit, copy to clipboard, or download the transcript as a TXT file; timed segments for longer audio
- **Fully Offline** — after installation, no internet connection required; no data leaves your machine

## Requirements

| Component | Purpose |
|---|---|
| Python 3.9+ | Backend (FastAPI + Whisper) |
| Node.js 18+ | Frontend build |
| FFmpeg | Audio format conversion (must be on PATH) |
| CUDA GPU (optional) | Faster transcription; CPU works but is slower |

## Installation

### 1. Backend (Python)

```bash
cd backend
pip install -r requirements.txt
```

This will download the Whisper Large-v3 model (~3 GB) on first run.

### 2. Frontend (Node.js)

```bash
cd client
npm install
```

## Running

Start both the backend and frontend:

```bash
# Terminal 1 — Backend (port 8000)
cd backend
python main.py

# Terminal 2 — Frontend (port 5173)
cd client
npm run dev
```

Open http://localhost:5173 in your browser. The frontend proxies API requests to the backend at port 8000.

Microphone recording requires `localhost` or `127.0.0.1`.

## Architecture

```
backend/      Python FastAPI server
  main.py         API endpoint: POST /api/transcribe, GET /api/health
  requirements.txt

client/       React + Vite + Tailwind CSS frontend
  src/
    App.tsx             Main application with mode selector
    components/
      AudioUpload.tsx       Drag-and-drop file upload with preview
      VoiceRecorder.tsx     Microphone recording with visualizer
      TranscriptionResult.tsx   Editable transcript with copy/download
```

## API

### `POST /api/transcribe`

Upload an audio file as multipart form data (`audio` field).

Response:

```json
{
  "text": "The full transcribed text.",
  "segments": [
    { "start": 0.0, "end": 2.5, "text": "The full" },
    { "start": 2.5, "end": 4.8, "text": "transcribed text." }
  ],
  "language": "en",
  "duration": 3.21,
  "model": "large-v3"
}
```

### `GET /api/health`

Returns model status.
