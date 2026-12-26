import os
import tempfile
import time
from pathlib import Path

import ffmpeg
import whisper
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from plc import process_text
from plc.ai_prompt import Answer
from plc.ai_rewriter import AIRewriter
from plc.ir import LatchStyle, PowerUp
from plc.transcription import WHISPER_PROMPT, suggest_corrections

app = FastAPI(title="Voice-to-Text API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ALLOWED_EXTENSIONS = {".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac"}
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100 MB
UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

model = None
MODEL_NAME = os.environ.get("WHISPER_MODEL", "base")

ai = AIRewriter()


def get_model():
    global model
    if model is None:
        print(f"Loading Whisper '{MODEL_NAME}' model... (first run downloads it)")
        model = whisper.load_model(MODEL_NAME)
        print(f"Whisper '{MODEL_NAME}' model loaded and ready.")
    return model


@app.on_event("startup")
async def startup():
    get_model()


@app.get("/api/health")
async def health():
    loaded = model is not None
    return {"status": "ok", "model": MODEL_NAME, "loaded": loaded, "ai_key_set": ai.has_key}


def convert_to_wav(input_path: str) -> str:
    output_path = input_path + ".converted.wav"
    try:
        (
            ffmpeg.input(input_path)
            .output(output_path, ar=16000, ac=1, acodec="pcm_s16le")
            .overwrite_output()
            .run(quiet=True)
        )
    except ffmpeg.Error as e:
        raise HTTPException(
            status_code=422,
            detail=f"FFmpeg failed to process the audio file: {e.stderr.decode() if e.stderr else 'unknown error'}",
        )
    return output_path


@app.post("/api/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    if not audio.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    ext = Path(audio.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext}'. Supported: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    content = await audio.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File exceeds 100 MB size limit")

    tmp = None
    wav_path = None
    try:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext, dir=str(UPLOAD_DIR))
        tmp.write(content)
        tmp.close()

        wav_path = convert_to_wav(tmp.name)

        whisper_model = get_model()
        start = time.time()
        result = whisper_model.transcribe(
            wav_path,
            language=None,
            task="transcribe",
            verbose=False,
            initial_prompt=WHISPER_PROMPT,
        )
        elapsed = round(time.time() - start, 2)

        segments = []
        for seg in result.get("segments", []):
            segments.append(
                {
                    "start": round(seg["start"], 2),
                    "end": round(seg["end"], 2),
                    "text": seg["text"].strip(),
                    "avg_logprob": round(seg.get("avg_logprob", 0), 3),
                }
            )

        detected_language = result.get("language", "en")
        full_text = result.get("text", "").strip()

        correction_result = suggest_corrections(full_text)

        return JSONResponse(
            {
                "text": full_text,
                "corrected_text": correction_result["corrected_text"],
                "corrections": correction_result["corrections"],
                "has_corrections": correction_result["has_corrections"],
                "segments": segments,
                "language": detected_language,
                "duration": elapsed,
                "model": MODEL_NAME,
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Transcription failed: {str(e)}")
    finally:
        if tmp and os.path.exists(tmp.name):
            os.unlink(tmp.name)
        if wav_path and os.path.exists(wav_path):
            os.unlink(wav_path)


class GenerateRequest(BaseModel):
    text: str
    latching: LatchStyle = LatchStyle.SEAL_IN
    power_up: PowerUp = PowerUp.INITIAL_VALUES


@app.post("/api/generate-ladder")
async def generate_ladder(req: GenerateRequest):
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="No text provided")

    try:
        result = process_text(req.text, req.latching, req.power_up)
        return JSONResponse(result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ladder generation failed: {str(e)}")


class InterpretRequest(BaseModel):
    text: str
    answers: list[Answer] = []
    agreed: bool = False  # the user has said that the text may be sent to Groq


@app.post("/api/interpret")
def interpret(req: InterpretRequest):
    """Lets the AI rewrite the text into sentences for the engine. It draws nothing: the user confirms the sentences first."""
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="No text provided")
    if not req.agreed:
        raise HTTPException(status_code=403, detail="Your text will be sent to Groq. Please agree first.")

    try:
        return JSONResponse(ai.interpret(req.text, req.answers))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"The text could not be interpreted: {type(e).__name__}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000)
