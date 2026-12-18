from dataclasses import dataclass, field
from math import ceil
from time import perf_counter

SPANS = {
    "stt_tail": ("speech_end", "final"),
    "llm_first": ("llm_start", "llm_first"),
    "llm_total": ("llm_start", "llm_end"),
    "booking_state": ("tool_start", "tool_end"),
    "tts_first_pcm": ("tts_start", "pcm_sent"),
    "turn_to_first_reply": ("turn_start", "reply"),
    "vad_end_to_first_pcm": ("speech_end", "pcm_sent"),
    "vad_end_to_playback_ack": ("speech_end", "playback_ack"),
    "typed_to_first_pcm": ("typed", "pcm_sent"),
    "first_pcm_to_playback_ack": ("pcm_sent", "playback_ack"),
    "barge_request_to_stop_ack": ("barge", "stop_ack"),
}


def stats(values):
    values = sorted(values)
    count = len(values)
    return {"n": count, **{
        name: round(values[ceil(count * q) - 1], 1) if count else None
        for name, q in (("p50", .50), ("p95", .95))
    }}


@dataclass
class Trace:
    id: int
    source: str
    times: dict = field(default_factory=dict)
    outcome: str = "running"
    language: str = "en-IN"

    def mark(self, name, at=None):
        self.times.setdefault(name, perf_counter() if at is None else at)

    def spans(self):
        return {
            span: round((self.times[end] - self.times[start]) * 1000, 2)
            for span, (start, end) in SPANS.items()
            if start in self.times and end in self.times and self.times[end] >= self.times[start]
        }


def report(traces):
    outcomes = {}
    turns = []
    for trace in traces:
        outcomes[trace.outcome] = outcomes.get(trace.outcome, 0) + 1
        turns.append({"id": trace.id, "source": trace.source, "language": trace.language, "outcome": trace.outcome, "ms": trace.spans()})
    completed = [turn for turn in turns if turn["outcome"] == "complete"]
    stages = {}
    for stage in SPANS:
        group = turns if stage == "barge_request_to_stop_ack" else completed
        stages[stage] = stats(turn["ms"][stage] for turn in group if stage in turn["ms"])
    return {"outcomes": outcomes, "stages": stages, "turns": turns}
