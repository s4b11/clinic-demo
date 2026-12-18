# Clinic Voice Lab

A local clinic appointment demo in **English, Hindi and Malayalam**. Pipecat runs the voice pipeline. Sááras streams speech recognition, Sarvam's conversation LLM classifies the request and language, and Bulbul streams the reply as PCM audio.

## Run on Windows

Use Python 3.11 or newer and desktop Chrome or Edge. These commands use Python 3.13, which was used to verify the pinned dependencies. From PowerShell in this folder:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn clinic.app:app --host 127.0.0.1 --port 8000
```

Run `py -0p` to see installed versions and adjust `-3.13` if needed. Run `Invoke-RestMethod http://127.0.0.1:8000/health` to check that the server is up.

On macOS or Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn clinic.app:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000> after configuring Sarvam and select **Start session**. The reply language starts on Auto and follows the caller.

## Enable Sarvam

If `.env` already exists, keep it. Otherwise, copy `.env.example` to `.env` and set `SARVAM_API_KEY`. The project's `.env` takes precedence over values inherited from the shell. Restart the server and check that `/health` reports `sarvam_configured: true`. Keep `.env` out of Git and recordings. Start the session, enable the microphone, and grant browser permission. Use headphones to reduce echo. Typed input and quick buttons use the live LLM and TTS. The microphone adds streaming STT.

The app uses your Sarvam account's credits. Appointments are held in server memory and reset when the server restarts. Run the server on loopback.

## Latency measurements

The [latency note](LATENCY.md) describes how timings are measured. The [live Sarvam replay baseline](benchmarks/replay-timings.json) measures STT, LLM and TTS across three synthetic speech turns each in English and Hindi. The app's JSON export contains timing metadata.

## How it works

```text
Browser mic → 16 kHz PCM → app.py WebSocket
  → Transcriber (Sááras v4) → TurnPolicy (hmm or interruption?)
  → Session (intent and language → local booking decision → Bulbul v3 audio)
  → browser playback and timing acknowledgments
```

- `clinic/pipeline.py` contains two Pipecat frame processors and per-session orchestration. Raw VAD marks timing. An early partial with a clear correction or stop cue can cancel output. Other substantive utterances interrupt at the final transcript. A standalone acknowledgment preserves audio and the pending offer.
- `clinic/providers.py` holds the Sarvam realtime STT WebSocket, V2 streaming LLM, and HTTP streamed TTS adapters. One LLM call classifies the request and its language. Local rules choose the reply and handle the booking, then TTS streams that reply.
- `clinic/booking.py` handles greetings, hearing checks, and casual confirmations. A time-only request can match a fixed slot, and the agent says the full day and time before asking for confirmation. When moving an appointment, the old slot stays booked until the caller confirms the replacement. The move keeps the booking reference.
- `web/` is plain HTML, CSS and JavaScript. The audio worklet prepares microphone PCM. On interruption, the browser explicitly stops or discards queued audio; server-side streaming is cancelled and each response is tagged so stale audio cannot start later.
- `clinic/metrics.py` measures monotonic server-side intervals. STT tail is receipt of the provider VAD end event to receipt of final text. Playback ACK is a scheduling round trip, not acoustic playback measured on a microphone. Missing stages show no sample instead of zero.
- Sááras reports the language on completed utterances. The agent also checks the transcript so it can recognize Hindi or Malayalam written in Latin letters. Short English confirmations and backchannels keep the current language. Each timing export records the reply language per turn.

## Tests

Windows:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

macOS / Linux:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The unit and WebSocket tests cover multilingual booking, stale offers, slot contention, timing calculations, cross-origin rejection, and simulated Sarvam streams. They run without a key.

## References

- [Pipecat pipelines](https://docs.pipecat.ai/pipecat/learn/pipeline)
- [Sarvam realtime STT](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming)
- [Sarvam V2 streaming chat](https://docs.sarvam.ai/api-reference/chat/chat-completions-v2)
- [Sarvam HTTP streaming TTS](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/streaming-api/http-stream)
