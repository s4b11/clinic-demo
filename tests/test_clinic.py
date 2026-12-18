import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from clinic.app import app
from clinic.booking import Booking, Calendar, explicit_interrupt, is_ack, local_intent
from clinic.metrics import Trace, report, stats
from clinic.providers import Sarvam, audio_input, stt_message


class BookingTests(unittest.TestCase):
    def test_three_languages_offer_then_confirm(self):
        fixtures = [
            ("en-IN", "Book Thursday at 4 PM", "yes"),
            ("hi-IN", "शुक्रवार शाम 5 बजे अपॉइंटमेंट चाहिए", "हाँ"),
            ("ml-IN", "വെള്ളിയാഴ്ച വൈകിട്ട് 5 മണിക്ക് അപ്പോയിന്റ്മെന്റ് വേണം", "അതെ ഉറപ്പിക്കൂ"),
        ]
        for lang, request, yes in fixtures:
            with self.subTest(lang=lang):
                state = Booking(Calendar(), lang)
                _, offer = state.act(local_intent(request), "OTHER")
                self.assertIsNone(offer)
                self.assertTrue(state.pending)
                _, booked = state.act(local_intent(yes), "OTHER")
                _, repeated = state.act(local_intent(yes), "OTHER")
                self.assertEqual(booked, repeated)
                self.assertTrue(booked["reference"])
                self.assertEqual(len(state.calendar.reservations), 1)

    def test_only_one_caller_gets_last_slot(self):
        calendar = Calendar()
        first, second = Booking(calendar, "en-IN"), Booking(calendar, "en-IN")
        first.act("FRI5", "OTHER")
        second.act("FRI5", "OTHER")
        self.assertIsNotNone(first.act("CONFIRM", "OTHER")[1])
        self.assertIsNone(second.act("CONFIRM", "OTHER")[1])
        self.assertEqual(len(calendar.reservations), 1)

    def test_invalid_time_and_cancel_do_not_reserve_stale_slot(self):
        state = Booking(Calendar(), "en-IN")
        self.assertEqual(local_intent("I am satisfied"), "OTHER")
        self.assertEqual(local_intent("Friday at eight"), "UNAVAILABLE")
        self.assertEqual(local_intent("Friday at 5:30 PM"), "UNAVAILABLE")
        self.assertEqual(local_intent("Friday at 5 or 8 PM"), "UNAVAILABLE")
        self.assertEqual(local_intent("Friday at 5am"), "UNAVAILABLE")
        self.assertEqual(local_intent("Monday instead"), "UNAVAILABLE")
        self.assertEqual(local_intent("not Friday"), "UNAVAILABLE")
        self.assertEqual(local_intent("Friday शाम 5 बजे appointment चाहिए"), "FRI5")
        self.assertEqual(local_intent("No, 4 p.m. instead"), "THU4")
        self.assertEqual(local_intent("Schedule it for 4 a.m."), "UNAVAILABLE")
        self.assertEqual(local_intent("Not 4 p.m."), "UNAVAILABLE")
        state.act(local_intent("Friday at 5"), "OTHER")
        state.act(local_intent("cancel that"), "OTHER")
        self.assertIsNone(state.act(local_intent("yes"), "OTHER")[1])
        self.assertEqual(len(state.calendar.reservations), 0)

    def test_backchannel_and_interrupt_are_not_the_same(self):
        for text in ("hmm.", "mm-hmm.", "hmm, hmm", "हम्म।", "ഉം"):
            self.assertTrue(is_ack(text))
            self.assertFalse(explicit_interrupt(text))
        for text in ("hmm, no, Friday instead", "रुकिए, शुक्रवार", "നിർത്തൂ, വെള്ളിയാഴ്ച"):
            self.assertFalse(is_ack(text))
            self.assertTrue(explicit_interrupt(text))

    def test_failed_move_preserves_the_current_booking(self):
        calendar = Calendar()
        caller = Booking(calendar, "en-IN")
        caller.act("SAT6", "OTHER")
        original = caller.act("CONFIRM", "OTHER")[1]
        caller.act("THU4", "OTHER")
        calendar.reserve("THU4", "other caller")
        self.assertIsNone(caller.act("CONFIRM", "OTHER")[1])
        self.assertEqual(caller.act("CONFIRM", "OTHER")[1], original)

    def test_only_an_explicit_acceptance_confirms_the_pending_slot(self):
        self.assertEqual(local_intent("Yeah, please go with Saturday six p m.", "SAT6"), "CONFIRM")
        self.assertEqual(local_intent("Yeah, please go with Saturday at 6:00 PM then.", "SAT6"), "CONFIRM")
        self.assertEqual(local_intent("Yeah, please go with Saturday six p m."), "SAT6")
        self.assertEqual(local_intent("Yeah, please go with Friday five p m.", "SAT6"), "FRI5")
        self.assertEqual(local_intent("Yeah, what about Saturday at four p.m.?", "SAT6"), "UNAVAILABLE")
        self.assertEqual(local_intent("Yeah, what about Saturday at six p.m.?", "SAT6"), "SAT6")
        self.assertNotEqual(local_intent("Yeah, don't book it.", "SAT6"), "CONFIRM")


class ContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_sarvam_requests_and_stream_parsing_with_fake_transport(self):
        history = []

        def handle(request):
            history.append((request, json.loads(request.content)))
            if request.url.path == "/v2/chat/completions":
                return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"HOURS ML"}}]}\n\ndata: [DONE]\n\n')
            return httpx.Response(200, headers={"content-type": "audio/pcm"}, content=b"\x01\x00\x02\x00")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        service = Sarvam("fake-key", client=client)
        self.addAsyncCleanup(service.close)
        events = []
        self.assertEqual(await service.classify("തുറക്കുന്ന സമയം?", events.append), ("HOURS", "ml-IN"))
        self.assertEqual(events, ["llm_first"])
        self.assertEqual([chunk async for chunk in service.synthesize("ഡെമോ", "ml-IN")], [b"\x01\x00\x02\x00"])
        self.assertEqual(history[0][0].headers.get("Authorization"), "Bearer fake-key")
        self.assertEqual(history[0][1]["model"], "sarvam-105b-conversations")
        self.assertTrue(history[0][1]["stream"])
        self.assertEqual(history[1][0].url.path, "/text-to-speech/stream")
        self.assertEqual(history[1][0].headers.get("api-subscription-key"), "fake-key")
        self.assertEqual(history[1][1]["language_code"], "ml-IN")
        self.assertEqual(history[1][1]["output_audio_codec"], "linear16")
        self.assertEqual(history[1][1]["speech_sample_rate"], 16000)

    async def test_realtime_socket_query_and_audio_contract(self):
        service = Sarvam("fake-key")
        self.addAsyncCleanup(service.close)
        with patch("clinic.providers.connect", new_callable=AsyncMock) as dial:
            dial.return_value = "fake-speech-socket"
            self.assertEqual(await service.speech_socket(), "fake-speech-socket")
        url, = dial.call_args.args
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/speech-to-text-realtime/ws")
        self.assertEqual(query["language_code"], ["auto"])
        self.assertEqual(query["model"], ["saaras:v4"])
        self.assertEqual(dial.call_args.kwargs["additional_headers"], {"Api-Subscription-Key": "fake-key"})
        self.assertEqual(json.loads(audio_input(b"\x00\x00")), {"event": "audio_input", "audio": "AAA="})
        self.assertEqual(stt_message('{"event":"transcript.final","text":" हाँ "}')[:2], ("transcript.final", "हाँ"))
        self.assertEqual(stt_message('{"event":"transcript.final","language":"hi-IN"}')[3], "hi-IN")


class MetricsTests(unittest.TestCase):
    def test_nearest_rank_and_incomplete_exclusion(self):
        self.assertEqual(stats(range(1, 21)), {"n": 20, "p50": 10, "p95": 19})
        ok = Trace(1, "text", {"llm_start": 1, "llm_first": 1.08}, "complete")
        interrupted = Trace(2, "text", {"llm_start": 2, "llm_first": 3, "barge": 4, "stop_ack": 4.02}, "interrupted")
        result = report([ok, interrupted])
        self.assertEqual(result["stages"]["llm_first"], {"n": 1, "p50": 80, "p95": 80})
        self.assertEqual(result["stages"]["barge_request_to_stop_ack"]["p95"], 20)



class SimulatedSpeechSocket:
    def __init__(self, turns=None):
        self.events = asyncio.Queue()
        self.turns = iter(turns or (
            ("Thursday", "Thursday at 4 PM", "en-IN"),
            ("hmm", "hmm", "en-IN"),
            ("Wait", "Wait, Friday at 5 PM instead", "en-IN"),
        ))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.events.get())

    async def send(self, raw):
        if json.loads(raw)["event"] == "audio_input":
            partial, final, language = next(self.turns)
            await self.events.put({"event": "vad.speech_start"})
            await self.events.put({"event": "transcript.partial", "text": partial})
            await self.events.put({"event": "vad.speech_end"})
            await self.events.put({"event": "transcript.final", "text": final, "language": language})

    async def close(self):
        pass


class SimulatedSarvam:
    def __init__(self, key):
        self.speech = SimulatedSpeechSocket()

    async def speech_socket(self):
        return self.speech

    async def classify(self, text, mark):
        mark("llm_first")
        if "ഓപ്പണിങ് ഹവേഴ്സ്" in text:
            return "HOURS", "en-IN"
        return "LIST", "hi-IN" if text.startswith("Shaniwar") else None

    async def synthesize(self, text, language):
        yield bytes(320)

    async def close(self):
        pass


class AppTests(unittest.TestCase):
    def setUp(self):
        self.calendar = Calendar()
        self.enterContext(patch("clinic.app.calendar", self.calendar))
        self.enterContext(patch("clinic.app.KEY", "test-not-a-key"))
        self.enterContext(patch("clinic.pipeline.Sarvam", SimulatedSarvam))

    def get_event(self, socket, kind):
        for _ in range(30):
            event = socket.receive_json()
            if event["type"] == kind:
                return event
        self.fail(f"did not receive {kind}")

    def test_typed_barge_in_hmm_and_corrected_booking(self):
        with TestClient(app) as client:
            self.assertIn("Clinic Voice Lab", client.get("/").text)
            with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as socket:
                socket.send_json({"type": "start"})
                self.get_event(socket, "ready")
                socket.send_json({"type": "text", "text": "Book Thursday at 4 PM"})
                first = self.get_event(socket, "assistant")
                self.assertIn("Thursday", first["text"])
                self.get_event(socket, "audio")
                self.get_event(socket, "done")
                socket.send_json({"type": "text", "text": "hmm"})
                self.get_event(socket, "backchannel")
                socket.send_json({"type": "text", "text": "Wait, Friday at 5 PM instead"})
                self.assertEqual(self.get_event(socket, "interrupt")["id"], first["id"])
                socket.send_json({"type": "stop_ack", "id": first["id"]})
                revised = self.get_event(socket, "assistant")
                self.assertIn("Friday", revised["text"])
                self.get_event(socket, "done")
                socket.send_json({"type": "playback_done", "id": revised["id"]})
                socket.send_json({"type": "text", "text": "yes"})
                self.assertEqual(self.get_event(socket, "assistant")["booking"]["slot"], "FRI5")
                self.get_event(socket, "done")
                result = self.get_event(socket, "metrics")
                self.assertEqual(result["outcomes"]["interrupted"], 1)
                self.assertEqual(result["stages"]["llm_first"]["n"], 2)

    def test_mic_to_pcm_without_provider_contact(self):
        with TestClient(app) as client:
            with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as socket:
                socket.send_json({"type": "start"})
                self.get_event(socket, "ready")
                socket.send_json({"type": "mic", "enabled": True})
                self.assertTrue(self.get_event(socket, "mic")["enabled"])
                socket.send_bytes(bytes(3200))
                self.assertEqual(self.get_event(socket, "partial")["text"], "Thursday")
                self.assertEqual(self.get_event(socket, "caller")["source"], "mic")
                first = self.get_event(socket, "assistant")
                self.assertIn("Thursday", first["text"])
                self.assertEqual(self.get_event(socket, "audio")["sample_rate"], 16000)
                self.get_event(socket, "done")
                result = self.get_event(socket, "metrics")
                self.assertEqual(result["stages"]["stt_tail"]["n"], 1)
                self.assertEqual(result["stages"]["vad_end_to_first_pcm"]["n"], 1)
                socket.send_bytes(bytes(3200))
                self.assertEqual(socket.receive_json()["type"], "partial")
                self.assertEqual(socket.receive_json()["type"], "backchannel")
                socket.send_bytes(bytes(3200))
                self.assertEqual(socket.receive_json()["text"], "Wait")
                self.assertEqual(socket.receive_json(), {"type": "interrupt", "id": first["id"]})
                self.assertIn("Friday", self.get_event(socket, "assistant")["text"])

    def test_stop_and_unsupported_correction_clear_the_offer(self):
        with TestClient(app) as client, client.websocket_connect("/ws") as socket:
            socket.send_json({"type": "start"})
            self.get_event(socket, "ready")
            for correction in ({"type": "stop"}, {"type": "text", "text": "Wait, Monday instead"}):
                socket.send_json({"type": "text", "text": "Thursday at 4 PM"})
                offer = self.get_event(socket, "assistant")
                self.assertIn("Thursday", offer["text"])
                self.get_event(socket, "done")
                socket.send_json(correction)
                self.assertEqual(self.get_event(socket, "interrupt")["id"], offer["id"])
                if correction["type"] == "text":
                    self.assertIn("don't have that time", self.get_event(socket, "assistant")["text"])
                socket.send_json({"type": "text", "text": "yes"})
                answer = self.get_event(socket, "assistant")
                self.assertIsNone(answer["booking"])
                self.assertIn("Which day or time", answer["text"])

    def test_receptionist_conversation_and_reschedule(self):
        with TestClient(app) as client, client.websocket_connect("/ws") as socket:
            socket.send_json({"type": "start"})
            self.get_event(socket, "ready")
            def say(text):
                socket.send_json({"type": "text", "text": text})
                reply = self.get_event(socket, "assistant")
                self.get_event(socket, "done")
                socket.send_json({"type": "playback_done", "id": reply["id"]})
                return reply

            self.assertIn("hear you", say("Hello, can you hear me?")["text"])
            self.assertIn("hear you", say("Okay, so can you hear me?")["text"])
            self.assertIn("Thursday", say("Okay, so I need an appointment. So what should I do?")["text"])
            self.assertIn("don't have that time", say("Yeah, can I get an appointment for Sunday 4 p.m.")["text"])
            offer = say("Then I will go for Saturday 6 p.m.")
            self.assertIn("Saturday at 6 PM", offer["text"])
            self.assertIsNone(offer["booking"])
            self.assertIn("hear you", say("Are you there?")["text"])
            booked = say("Yeah")["booking"]
            self.assertEqual(booked["slot"], "SAT6")
            for request in ("No no no, please schedule it for the 4 p.m.", "Schedule it for 4 p.m. then."):
                revised = say(request)
                self.assertIn("move your appointment to Thursday at 4 PM", revised["text"])
                self.assertIsNone(revised["booking"])
                self.assertEqual(set(self.calendar.reservations), {"SAT6"})
            moved = say("That works.")["booking"]
            self.assertEqual(moved, {"slot": "THU4", "reference": booked["reference"]})
            self.assertEqual(set(self.calendar.reservations), {"THU4"})

    def test_conversational_confirmations_book_once(self):
        for confirmation in ("Yeah yeah, please do that.", "Yeah, please go with Saturday six p m.", "Yeah, do it."):
            calendar = Calendar()
            with (
                self.subTest(confirmation=confirmation),
                patch("clinic.app.calendar", calendar),
                TestClient(app) as client,
                client.websocket_connect("/ws") as socket,
            ):
                socket.send_json({"type": "start"})
                self.get_event(socket, "ready")
                for request in ("Actually, can I have it for Sunday?", "Yeah, what about Saturday at four p.m.?"):
                    socket.send_json({"type": "text", "text": request})
                    reply = self.get_event(socket, "assistant")
                    self.assertIn("don't have that time", reply["text"])
                    self.assertIsNone(reply["booking"])
                    self.get_event(socket, "done")
                socket.send_json({"type": "text", "text": "Then I would like to choose Saturday at six p.m."})
                offer = self.get_event(socket, "assistant")
                self.assertIn("Shall I book", offer["text"])
                self.assertIsNone(offer["booking"])
                self.get_event(socket, "done")
                socket.send_json({"type": "text", "text": confirmation})
                booking = self.get_event(socket, "assistant")["booking"]
                self.assertEqual(booking["slot"], "SAT6")
                self.get_event(socket, "done")
                socket.send_json({"type": "text", "text": "Yeah, do it."})
                self.assertEqual(self.get_event(socket, "assistant")["booking"], booking)
                self.assertEqual(set(calendar.reservations), {"SAT6"})

    def test_spoken_language_switch_keeps_booking_and_voice_in_sync(self):
        speech = SimulatedSpeechSocket((
            ("Shaniwar", "Shaniwar shaam 6 baje appointment chahiye.", "en-IN"),
            ("hmm", "hmm", "en-IN"),
            ("yes", "yes", "en-IN"),
            ("വ്യാഴാഴ്ച", "വ്യാഴാഴ്ച വൈകിട്ട് 4 മണിക്ക് മാറ്റൂ", "ml-IN"),
            ("അതെ", "അതെ", "ml-IN"),
            ("വാട്ട്", "വാട്ട് ആർ യുവർ ഓപ്പണിങ് ഹവേഴ്സ്?", "ml-IN"),
        ))
        voiced = []

        async def synthesize(provider, text, language):
            voiced.append((text, language))
            yield bytes(320)

        with (
            patch.object(SimulatedSarvam, "speech_socket", return_value=speech),
            patch.object(SimulatedSarvam, "synthesize", synthesize),
            TestClient(app) as client,
            client.websocket_connect("/ws") as socket,
        ):
            socket.send_json({"type": "start"})
            self.get_event(socket, "ready")
            socket.send_json({"type": "mic", "enabled": True})
            self.get_event(socket, "mic")

            def spoken(language, text):
                socket.send_bytes(bytes(3200))
                reply = self.get_event(socket, "assistant")
                self.assertEqual(reply["language"], language)
                self.assertIn(text, reply["text"])
                self.get_event(socket, "done")
                self.assertEqual(voiced[-1], (reply["text"], language))
                socket.send_json({"type": "playback_done", "id": reply["id"]})
                return reply["booking"]

            self.assertIsNone(spoken("hi-IN", "शनिवार"))
            socket.send_bytes(bytes(3200))
            self.assertEqual(self.get_event(socket, "backchannel")["text"], "hmm")
            original = spoken("hi-IN", "शनिवार")
            self.assertEqual(original["slot"], "SAT6")
            self.assertIsNone(spoken("ml-IN", "വ്യാഴാഴ്ച"))
            moved = spoken("ml-IN", "വ്യാഴാഴ്ച")
            self.assertEqual(moved, {"slot": "THU4", "reference": original["reference"]})
            self.assertIsNone(spoken("en-IN", "We're open"))
            self.assertEqual(set(self.calendar.reservations), {"THU4"})

    def test_reject_cross_origin(self):
        from starlette.websockets import WebSocketDisconnect
        with TestClient(app) as client:
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("/ws", headers={"Origin": "https://example.invalid"}):
                    pass


if __name__ == "__main__":
    unittest.main()
