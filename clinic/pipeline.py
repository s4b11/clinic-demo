import asyncio
import base64
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from time import perf_counter

from pipecat.frames.frames import DataFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.workers.runner import WorkerRunner
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor

from .booking import Booking, explicit_interrupt, is_ack, local_intent, reply_language
from .metrics import Trace, report
from .providers import PCM_RATE, Sarvam, audio_input, stt_message


@dataclass
class MicFrame(DataFrame):
    data: bytes


@dataclass
class MicControl(DataFrame):
    enabled: bool


@dataclass
class Stop(DataFrame):
    pass


@dataclass
class Words(DataFrame):
    text: str
    source: str
    final: bool = True
    received: float = 0
    speech_end: float | None = None
    language: str | None = None


class Transcriber(FrameProcessor):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.socket = None
        self.listener = None
        self.speech_end = None

    async def listen(self):
        socket = self.socket
        try:
            async for raw in socket:
                event, text, received, language = stt_message(raw)
                if event == "vad.speech_start":
                    self.speech_end = None
                elif event == "vad.speech_end":
                    self.speech_end = received
                elif event in {"transcript.partial", "transcript.final"}:
                    final = event == "transcript.final"
                    if text:
                        await self.push_frame(Words(text[:400], "mic", final, received, self.speech_end if final else None, language))
                    if final:
                        self.speech_end = None
                elif event == "error":
                    await self.session.send("error", code="speech_service", message="Sarvam speech recognition reported an error. Check the key, quota and browser microphone.")
        except Exception:
            if self.socket is socket:
                await self.session.send("error", code="speech_disconnected", message="Sarvam microphone stream disconnected. Restart the microphone or use typed input.")
        finally:
            if self.socket is socket:
                self.socket, self.listener, self.speech_end = None, None, None
                await socket.close()
                await self.session.send("mic", enabled=False)

    async def stop(self):
        socket, listener = self.socket, self.listener
        self.socket, self.listener, self.speech_end = None, None, None
        if listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        if socket:
            await socket.close()

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, MicControl):
            if frame.enabled:
                if not self.socket:
                    try:
                        self.socket = await self.session.provider.speech_socket()
                        self.listener = asyncio.create_task(self.listen())
                        await self.session.send("mic", enabled=True)
                    except Exception:
                        await self.session.send("error", code="speech_connect", message="Could not start Sarvam speech recognition. Check the key, quota, and network.")
                        await self.session.send("mic", enabled=False)
            else:
                await self.stop()
                await self.session.send("mic", enabled=False)
        elif isinstance(frame, MicFrame):
            if self.socket:
                try:
                    await self.socket.send(audio_input(frame.data))
                except Exception:
                    await self.stop()
                    await self.session.send("mic", enabled=False)
        else:
            await self.push_frame(frame, direction)


class TurnPolicy(FrameProcessor):
    def __init__(self, session):
        super().__init__()
        self.session = session

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, Stop):
            self.session.booking.pending = None
            await self.session.interrupt()
            return
        if not isinstance(frame, Words):
            await self.push_frame(frame, direction)
            return
        if not frame.final:
            await self.session.send("partial", text=frame.text)
            if not is_ack(frame.text) and explicit_interrupt(frame.text):
                await self.session.interrupt()
            return
        if is_ack(frame.text):
            await self.session.send("backchannel", text=frame.text)
            return
        await self.session.start_response(frame)


class Session:
    def __init__(self, ws, calendar, key):
        self.ws = ws
        self.provider = Sarvam(key)
        self.booking = Booking(calendar, "en-IN")
        self.transcriber = Transcriber(self)
        pipeline = Pipeline([self.transcriber, TurnPolicy(self)])
        self.task = PipelineWorker(pipeline, idle_timeout_secs=None, enable_rtvi=False, enable_turn_tracking=False)
        self.runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        self.worker = None
        self.traces = deque(maxlen=200)
        self.trace_id = 0
        self.active = None
        self.response = None
        self.send_lock = asyncio.Lock()
        self.closing = False

    async def send(self, event, **fields):
        async with self.send_lock:
            if not self.closing:
                await self.ws.send_json({"type": event, **fields})

    async def start(self):
        await self.runner.add_workers(self.task)
        self.worker = asyncio.create_task(self.runner.run())
        await self.send("ready")
        await self.send("metrics", **report(self.traces))

    async def close(self):
        self.closing = True
        if self.worker:
            with suppress(Exception):
                await self.task.cancel()
                await asyncio.wait_for(asyncio.gather(self.worker, return_exceptions=True), timeout=2)
        if self.response:
            self.response.cancel()
            await asyncio.gather(self.response, return_exceptions=True)
        await self.transcriber.stop()
        await self.provider.close()

    async def interrupt(self):
        if not self.active:
            return
        trace = self.active
        self.active = None
        trace.outcome = "interrupted"
        trace.mark("barge")
        running = self.response and not self.response.done()
        if running:
            self.response.cancel()
        await self.send("interrupt", id=trace.id)
        if running:
            await asyncio.gather(self.response, return_exceptions=True)
        await self.send("metrics", **report(self.traces))

    async def start_response(self, frame):
        await self.interrupt()
        direct = local_intent(frame.text, self.booking.pending)
        if direct not in {"CONFIRM", "HELLO", "HEARING"}:
            self.booking.pending = None
        await self.send("caller", text=frame.text, source=frame.source)
        self.trace_id += 1
        trace = Trace(self.trace_id, frame.source, language=self.booking.lang)
        trace.mark("turn_start", frame.received)
        trace.mark("final", frame.received)
        if frame.speech_end:
            trace.mark("speech_end", frame.speech_end)
        if frame.source == "text":
            trace.mark("typed", frame.received)
        self.active = trace
        self.traces.append(trace)
        self.response = asyncio.create_task(self.respond(frame, direct, trace))

    def current(self, trace):
        return self.active is trace

    async def speak(self, text, trace):
        trace.mark("tts_start")
        has_audio = False
        async with asyncio.timeout(15):
            async for chunk in self.provider.synthesize(text, trace.language):
                if not self.current(trace):
                    return
                trace.mark("pcm_sent")
                has_audio = True
                await self.send("audio", id=trace.id, sample_rate=PCM_RATE, pcm=base64.b64encode(chunk).decode("ascii"))
                await asyncio.sleep(0)
        if not has_audio:
            raise RuntimeError("Sarvam TTS returned no audio")

    async def respond(self, frame, direct, trace):
        try:
            await self.send("thinking", id=trace.id)
            trace.mark("llm_start")
            async with asyncio.timeout(10):
                inferred, language = await self.provider.classify(frame.text, trace.mark)
            trace.mark("llm_end")
            if not self.current(trace):
                return
            trace.language = reply_language(frame.text, frame.language, language, direct, self.booking.lang)
            self.booking.lang = trace.language
            trace.mark("tool_start")
            text, booking = self.booking.act(direct, inferred)
            trace.mark("tool_end")
            trace.mark("reply")
            await self.send("assistant", id=trace.id, text=text, booking=booking, language=trace.language)
            await self.speak(text, trace)
            trace.outcome = "complete"
            await self.send("done", id=trace.id)
        except Exception:
            trace.outcome = "failed"
            self.active = None
            await self.send("error", id=trace.id, code="turn_failed", message="This turn could not finish. Check Sarvam credentials, quota or connection. A confirmed booking shown in the transcript remains valid.")
            await self.send("done", id=trace.id)
        await self.send("metrics", **report(self.traces))

    async def ingest(self, message):
        kind = message.get("type")
        if kind == "text":
            text = message.get("text", "")
            if isinstance(text, str) and text.strip():
                await self.task.queue_frame(Words(text.strip()[:400], "text", True, perf_counter()))
        elif kind == "mic":
            await self.task.queue_frame(MicControl(message.get("enabled") is True))
        elif kind == "stop":
            await self.task.queue_frame(Stop())
        elif kind in {"playback_ack", "playback_done", "stop_ack"}:
            ident = message.get("id")
            trace = next((trace for trace in reversed(self.traces) if trace.id == ident), None)
            if trace:
                if kind == "stop_ack" and trace.outcome == "interrupted":
                    trace.mark("stop_ack")
                elif kind == "playback_ack" and "pcm_sent" in trace.times and trace.outcome != "interrupted":
                    trace.mark("playback_ack")
                elif kind == "playback_done" and self.current(trace) and trace.outcome in {"complete", "failed"}:
                    self.active = None
                await self.send("metrics", **report(self.traces))
