# Toward a one-second reply

**Target.** Aim for a median near 1,000 ms from the caller's last speech to the first audible, meaningful reply. Report p95 alongside it. A booking acknowledgment follows the actual commit.

**Live provider replay.** A synthesized appointment request per language was replayed three times at real-time speed through Sarvam STT, the streaming LLM and TTS. Figures are server-side milliseconds. Each language has three completed turns. With three samples, nearest-rank p95 is the slowest observation.

| Stage | English p50 / p95 | Hindi p50 / p95 |
| --- | ---: | ---: |
| STT tail, VAD event received to final text | 255.6 / 268.9 | 168.5 / 172.3 |
| LLM first visible token | 114.4 / 197.8 | 115.0 / 188.6 |
| TTS request to first PCM chunk | 378.9 / 414.1 | 372.1 / 398.1 |
| VAD event received to first PCM chunk | 802.4 / 824.8 | 662.8 / 760.1 |

The whole-turn row is timed directly. It excludes the time before the server receives the VAD event and the time to audible playback. The [replay traces](benchmarks/replay-timings.json) contain timings only.

**What I would cut first.** Measure actual speech end and first audible output on one client clock, then locate endpointing on that timeline. The demo configures 480 ms of silence for endpointing, so test a shorter wait on utterances that sound complete. TTS was the largest span visible in the server replay. Compare its current HTTP stream with a warmed persistent TTS connection or a faster voice model using the same prompts. Measure one change at a time across clean and noisy English and Hindi samples.

**Acceptance checks.** Compare whole-turn p50/p95, early cutoffs, booking accuracy, false stops on “hmm” and stop latency on real corrections. Keep interrupted, failed and cold-start turns identifiable. Count missing spans as missing. Require confirmation for a corrected slot and verify that cancelled audio never resumes.
