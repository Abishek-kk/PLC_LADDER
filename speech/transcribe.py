"""
PLC VoiceLogic - offline speech-to-text worker.

Runs the Vosk (Kaldi) speech recognizer on a local model. No network access.
Input : 16 kHz mono 16-bit PCM WAV (the Node service converts audio with FFmpeg first).
Output: one JSON object on stdout:
        {"text": str, "words": [{"word", "conf", "start", "end"}], "confidence": float|null,
         "duration": float, "model": str}
Progress is written to stderr as lines "PROGRESS <0..1>".

Usage:  python transcribe.py --model <model_dir> --input <file.wav>
        python transcribe.py --check --model <model_dir>     (engine + model availability)
"""
import argparse
import json
import os
import sys
import wave


def fail(message: str, code: int = 2) -> None:
    print(json.dumps({"error": message}))
    sys.exit(code)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--input")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel  # type: ignore
        import vosk  # type: ignore
    except Exception as exc:  # pragma: no cover
        fail(f"Vosk is not installed: {exc}. Install with: pip install vosk", 3)

    SetLogLevel(-1)
    model_dir = os.path.abspath(args.model)
    if not os.path.isdir(model_dir):
        fail(f"Speech model directory not found: {os.path.basename(model_dir)}", 4)

    if args.check:
        try:
            Model(model_dir)  # full load: proves the model files are complete and readable
        except Exception as exc:
            fail(f"The speech model could not be loaded: {exc}", 4)
        print(json.dumps({"ok": True, "vosk": getattr(vosk, "__version__", "unknown"), "model": os.path.basename(model_dir)}))
        return

    if not args.input or not os.path.isfile(args.input):
        fail("Input audio file not found", 5)

    try:
        wf = wave.open(args.input, "rb")
    except Exception as exc:
        fail(f"Audio is not a readable WAV file: {exc}", 6)

    if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getcomptype() != "NONE":
        fail("Audio must be mono 16-bit PCM WAV", 6)

    rate = wf.getframerate()
    total = wf.getnframes()
    duration = total / float(rate) if rate else 0.0

    model = Model(model_dir)
    rec = KaldiRecognizer(model, rate)
    rec.SetWords(True)

    results = []
    read = 0
    last_progress = -1.0
    while True:
        data = wf.readframes(4000)
        if len(data) == 0:
            break
        read += len(data) // 2
        if rec.AcceptWaveform(data):
            results.append(json.loads(rec.Result()))
        progress = round(read / total, 2) if total else 1.0
        if progress - last_progress >= 0.05:
            sys.stderr.write(f"PROGRESS {progress}\n")
            sys.stderr.flush()
            last_progress = progress
    results.append(json.loads(rec.FinalResult()))

    words = []
    texts = []
    for r in results:
        if r.get("text"):
            texts.append(r["text"])
        for w in r.get("result", []):
            words.append({"word": w.get("word"), "conf": round(float(w.get("conf", 0.0)), 3), "start": w.get("start"), "end": w.get("end")})

    confidence = round(sum(w["conf"] for w in words) / len(words), 3) if words else None
    print(json.dumps({"text": " ".join(texts).strip(), "words": words, "confidence": confidence, "duration": round(duration, 2), "model": os.path.basename(model_dir)}))


if __name__ == "__main__":
    main()
