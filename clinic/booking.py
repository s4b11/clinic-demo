import re
import secrets
import unicodedata

LANGUAGES = {"en-IN": "English", "hi-IN": "Hindi", "ml-IN": "Malayalam"}
SLOTS = {
    "THU4": ("Thursday at 4 PM", "गुरुवार शाम 4 बजे", "വ്യാഴാഴ്ച വൈകിട്ട് 4 മണി"),
    "FRI5": ("Friday at 5 PM", "शुक्रवार शाम 5 बजे", "വെള്ളിയാഴ്ച വൈകിട്ട് 5 മണി"),
    "SAT6": ("Saturday at 6 PM", "शनिवार शाम 6 बजे", "ശനിയാഴ്ച വൈകിട്ട് 6 മണി"),
}
DAY_PATTERNS = {
    "THU4": r"\b(?:thursday|thurs|guru[vw]a+r|vyazh[a-z]+)\b|गुरुवार|बृहस्पतिवार|വ്യാഴാഴ്ച",
    "FRI5": r"\b(?:friday|fri|shukra[vw]a+r|velli[a-z]+)\b|शुक्रवार|വെള്ളിയാഴ്ച",
    "SAT6": r"\b(?:saturday|sat|shani[vw]a+r|shaniyaazhcha)\b|शनिवार|ശനിയാഴ്ച",
    "UNAVAILABLE": r"\b(?:monday|mon|tuesday|tue|wednesday|wed|sunday|sun|som[vw]a+r|mangal[vw]a+r|budh[vw]a+r|ravi[vw]a+r)\b|सोमवार|मंगलवार|बुधवार|रविवार|തിങ്കൾ|ചൊവ്വ|ബുധൻ|ഞായർ",
}
TIME_PATTERNS = {
    "THU4": r"4|४|൪|four|chaar|naalu|चार|നാല്|നാലു",
    "FRI5": r"5|५|൫|five|paanch|anchu|पाँच|पांच|पाँचों|അഞ്ച്|അഞ്ചു",
    "SAT6": r"6|६|൬|six|chhe|cheh|aaru|छह|छः|ആറ്|ആറു",
}
COPY = {
    "en-IN": {
        "hello": "Hi! How can I help?",
        "hearing": "Yes, I can hear you. How can I help?",
        "list": "I have {slots}. Which works for you?",
        "offer": "{slot} is available. Shall I book that for you?",
        "move_offer": "I can move your appointment to {slot}. Does that work for you?",
        "booked": "You're booked for {slot}. Your reference is {ref}.",
        "moved": "I've moved your appointment to {slot}. Your reference is {ref}.",
        "repeat": "You're already booked for {slot}. Your reference is {ref}.",
        "nothing": "Which day or time would you like?",
        "declined": "No problem. What time works better for you?",
        "unavailable": "Sorry, I don't have that time. {list}",
        "hours": "We're open from 9 AM to 7 PM, Monday to Saturday.",
        "unknown": "Sorry, I didn't catch that. Would you like to book an appointment or check our hours?",
        "stop": "Of course. What would you like to change?",
    },
    "hi-IN": {
        "hello": "नमस्ते! मैं आपकी कैसे मदद करूँ?",
        "hearing": "हाँ, आपकी आवाज़ आ रही है। बताइए, मैं कैसे मदद करूँ?",
        "move_offer": "मैं आपका अपॉइंटमेंट {slot} पर कर सकता हूँ। क्या यह समय ठीक है?",
        "moved": "आपका अपॉइंटमेंट अब {slot} के लिए है। बुकिंग नंबर {ref} है।",
        "list": "उपलब्ध समय हैं: {slots}। आपको कौन सा दिन चाहिए?",
        "offer": "{slot} का समय खाली है। क्या मैं आपका अपॉइंटमेंट पक्का कर दूँ?",
        "booked": "{slot} के लिए आपका अपॉइंटमेंट पक्का है। बुकिंग नंबर {ref} है।",
        "repeat": "आपका अपॉइंटमेंट पहले से {slot} के लिए पक्का है। बुकिंग नंबर {ref} है।",
        "nothing": "अभी पुष्टि के लिए कोई अपॉइंटमेंट नहीं है। कृपया उपलब्ध दिन चुनिए।",
        "declined": "मैंने कोई अपॉइंटमेंट बुक नहीं किया। आप कौन सा उपलब्ध दिन चाहेंगे?",
        "unavailable": "यह समय उपलब्ध नहीं है। {list}",
        "hours": "यह काल्पनिक क्लिनिक सोमवार से शनिवार, सुबह 9 से शाम 7 बजे तक खुला है।",
        "unknown": "क्लिनिक की जानकारी से मैं इसकी पुष्टि नहीं कर सकता। मैं समय या अपॉइंटमेंट में मदद कर सकता हूँ।",
        "stop": "मैं रुक गया। अब आप क्या करना चाहेंगे?",
    },
    "ml-IN": {
        "hello": "നമസ്കാരം! എങ്ങനെ സഹായിക്കാം?",
        "hearing": "അതെ, കേൾക്കുന്നുണ്ട്. എങ്ങനെ സഹായിക്കാം?",
        "move_offer": "അപ്പോയിന്റ്മെന്റ് {slot} എന്ന സമയത്തേക്ക് മാറ്റാം. അത് ശരിയാണോ?",
        "moved": "അപ്പോയിന്റ്മെന്റ് {slot} എന്ന സമയത്തേക്ക് മാറ്റി. ബുക്കിംഗ് നമ്പർ {ref} ആണ്.",
        "list": "ഒഴിവുള്ള സമയങ്ങൾ: {slots}. ഏത് ദിവസമാണ് വേണ്ടത്?",
        "offer": "{slot} ഒഴിവുണ്ട്. അപ്പോയിന്റ്മെന്റ് ഉറപ്പിക്കട്ടെ?",
        "booked": "{slot} എന്ന സമയത്തേക്ക് അപ്പോയിന്റ്മെന്റ് ഉറപ്പിച്ചു. ബുക്കിംഗ് നമ്പർ {ref}.",
        "repeat": "നിങ്ങളുടെ അപ്പോയിന്റ്മെന്റ് {slot} എന്ന സമയത്തേക്ക് ഉറപ്പിച്ചിട്ടുണ്ട്. ബുക്കിംഗ് നമ്പർ {ref}.",
        "nothing": "ഇപ്പോൾ ഉറപ്പിക്കാൻ അപ്പോയിന്റ്മെന്റ് ഒന്നുമില്ല. ഒഴിവുള്ള ഒരു ദിവസം തിരഞ്ഞെടുക്കൂ.",
        "declined": "ഒന്നും ബുക്ക് ചെയ്തിട്ടില്ല. ഒഴിവുള്ള ഏത് ദിവസമാണ് വേണ്ടത്?",
        "unavailable": "ആ സമയം ഒഴിവില്ല. {list}",
        "hours": "ഈ സാങ്കൽപ്പിക ക്ലിനിക്ക് തിങ്കൾ മുതൽ ശനി വരെ രാവിലെ 9 മുതൽ വൈകിട്ട് 7 വരെ തുറക്കും.",
        "unknown": "ക്ലിനിക്കിന്റെ വിവരങ്ങളിൽ അത് സ്ഥിരീകരിക്കാൻ കഴിയില്ല. തുറക്കുന്ന സമയവും അപ്പോയിന്റ്മെന്റും സംബന്ധിച്ച് സഹായിക്കാം.",
        "stop": "നിർത്തി. ഇനി എന്താണ് ചെയ്യേണ്ടത്?",
    },
}
CONFIRM = {
    "that works", "sounds good", "go ahead", "confirm", "confirm it", "confirm booking",
    "do it", "do that", "book it", "book that", "go with it", "go with that",
    "हाँ", "हां", "जी हाँ", "ठीक है", "पक्का कर दीजिए", "हाँ पक्का कर दीजिए", "haan", "haan ji",
    "അതെ", "ശരി", "ഉറപ്പിക്കൂ", "അതെ ഉറപ്പിക്കൂ", "ശരി ഉറപ്പിക്കൂ", "athe", "shari",
}
AFFIRMATION = re.compile(r"^(?:(?:yes|yeah|yep|sure|okay|ok) )+")
YES = {"yes", "yeah", "yep", "sure", "okay", "ok"}
ACK = {"hmm", "hm", "hmmm", "hmmmm", "mhm", "mm", "mmm", "uh huh", "uhhuh", "aha", "ah", "oh", "हूँ", "हूं", "हम्म", "हम्म्म", "ह्म्म", "हम्", "जी", "ഉം", "ഉമ്മ", "ഹും", "ഹ്മ്മ്", "ആ"}
DECLINE = {"no", "no thanks", "not now", "नहीं", "नही", "नहीं धन्यवाद", "വേണ്ട", "ഇല്ല"}
STOP = {"stop", "wait", "hold on", "रुको", "रुकिए", "एक मिनट", "നിർത്തൂ", "നിർത്തു", "ഒരു മിനിറ്റ്"}
INTENTS = {"LIST", "HOURS", "OTHER"}
DAY = re.compile("|".join(f"(?P<{slot}>{pattern})" for slot, pattern in DAY_PATTERNS.items()))
CLOCK = re.compile(
    rf"(?<!\w)(?:\d+|{'|'.join(TIME_PATTERNS.values())}|one|two|three|seven|eight|nine|ten|eleven|twelve|एक|दो|तीन|सात|आठ|नौ|दस|ഏഴ്|എട്ട്|ഒമ്പത്|പത്ത്)(?!\w)"
)
MORNING = re.compile(r"\b(?:am|a m|morning|noon|midnight)\b|सुबह|രാവിലെ")


def normalize(text):
    text = unicodedata.normalize("NFKC", text.casefold())
    return " ".join(re.sub(r"[.,!?;:।…-]+", " ", text).split())


def is_ack(text):
    value = normalize(text)
    return not value or value in ACK or bool(re.fullmatch(r"h?m{2,}(?: h?m{2,})*", value))


def reply_language(text, detected, classified, intent, current):
    if intent in {"CONFIRM", "DECLINE", "STOP"} or re.fullmatch(r"[\d ]+(?:a m|p m|am|pm)?", normalize(text)):
        return current
    if classified in LANGUAGES:
        return classified
    if re.search(r"[\u0d00-\u0d7f]", text):
        return "ml-IN"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi-IN"
    return detected if isinstance(detected, str) and detected in LANGUAGES else current


def explicit_interrupt(text):
    value = normalize(text)
    return (
        value in STOP
        or bool(re.search(r"(?<!\w)(wait|stop|actually|instead|no|रुकिए|रुको|नहीं|നിർത്തൂ|വേണ്ട)(?!\w)", value))
        or bool(re.search(r"(?<!\w)(change|बदलिए|മാറ്റൂ)(?!\w)", value))
    )


def local_intent(text, pending=None):
    text = re.sub(r"(?<!\d)(\d{1,2}):[0०൦]{2}(?!\d)", r"\1", text)
    value = re.sub(r"(\d)(?=[ap]\s?m\b)", r"\1 ", normalize(text))
    if re.fullmatch(r"(?:(?:hello|hi|hey|okay|ok|so) )*(?:can you hear me(?: now| okay| clearly)?|do you hear me|are you there|क्या आप मुझे सुन सकते हैं|കേൾക്കുന്നുണ്ടോ)", value):
        return "HEARING"
    if value in {"hello", "hi", "hey", "नमस्ते", "നമസ്കാരം"}:
        return "HELLO"
    reply = AFFIRMATION.sub("", value.removesuffix(" please")).removeprefix("please ")
    if reply in CONFIRM or reply in YES:
        return "CONFIRM"
    if value in DECLINE or re.fullmatch(r"(?:no )+no", value):
        return "DECLINE"
    if value in STOP:
        return "STOP"
    if re.search(r"(?<!\w)(cancel|रद्द|റദ്ദാക്കണം)(?!\w)", value):
        return "DECLINE"
    if re.search(r"(?<!\w)(discount|छूट|കിഴിവ്)(?!\w)", value):
        return "OTHER"
    if re.search(r"(?<!\w)(hours|opening|open|close|समय\s+क्या|खुला|खुलते|തുറക്കുന്ന|തുറക്കും)(?!\w)", value):
        return "HOURS"
    matches = list(DAY.finditer(value))
    if matches:
        last = matches[-1]
        tail = value[last.end():]
        slot = last.lastgroup
        if slot == "UNAVAILABLE" or MORNING.search(tail):
            return "UNAVAILABLE"
        clocks = CLOCK.findall(tail)
        if clocks and (len(clocks) != 1 or not re.fullmatch(TIME_PATTERNS[slot], clocks[0])):
            return "UNAVAILABLE"
        if re.search(r"\b(?:not|no)\s+(?:this\s+)?$", value[:last.start()]):
            return "UNAVAILABLE"
        if slot == pending and re.fullmatch(
            rf"(?:go with|book|confirm) (?:{DAY_PATTERNS[slot]})(?: (?:at )?(?:{TIME_PATTERNS[slot]})(?: (?:pm|p m))?)?",
            reply.removesuffix(" then"),
        ):
            return "CONFIRM"
        return slot
    clocks = CLOCK.findall(value)
    if clocks and (re.search(r"\b(?:at|pm|p m|am|a m|schedule|book|instead)\b|बजे|മണി", value) or CLOCK.fullmatch(value)):
        if len(clocks) == 1 and not MORNING.search(value) and not re.search(r"\bnot\b", value):
            return next((slot for slot, pattern in TIME_PATTERNS.items() if re.fullmatch(pattern, clocks[0])), "UNAVAILABLE")
        return "UNAVAILABLE"
    if re.search(r"(?<!\w)(available|availability|slots?|book|appointment|अपॉइंटमेंट|उपलब्ध|അപ്പോയിന്റ്മെന്റ്|ഒഴിവുള്ള|ബുക്ക്)(?!\w)", value):
        return "LIST"
    return "OTHER"


class Calendar:
    def __init__(self):
        self.reservations = {}

    def reserve(self, slot, session, previous=None):
        if slot in self.reservations:
            owner, ref = self.reservations[slot]
            return ref if owner == session else None
        ref = previous[1] if previous else secrets.token_hex(2).upper()
        self.reservations[slot] = (session, ref)
        if previous:
            del self.reservations[previous[0]]
        return ref


class Booking:
    def __init__(self, calendar, language):
        self.calendar = calendar
        self.lang = language
        self.session = secrets.token_hex(8)
        self.pending = None
        self.confirmed = None

    @property
    def index(self):
        return list(LANGUAGES).index(self.lang)

    def listing(self):
        allowed = [values[self.index] for slot, values in SLOTS.items() if slot not in self.calendar.reservations]
        if allowed:
            slots = ", ".join(allowed)
            if self.lang == "en-IN" and len(allowed) > 1:
                slots = " or ".join((", ".join(allowed[:-1]), allowed[-1]))
            return COPY[self.lang]["list"].format(slots=slots)
        return {
            "en-IN": "Sorry, all the appointments are booked.",
            "hi-IN": "डेमो क्लिनिक में अभी कोई समय उपलब्ध नहीं है।",
            "ml-IN": "ഡെമോ ക്ലിനിക്കിൽ ഇപ്പോൾ ഒഴിവുള്ള സമയം ഇല്ല.",
        }[self.lang]

    def act(self, direct, inferred):
        copy = COPY[self.lang]
        if direct in {"HELLO", "HEARING"}:
            return copy[direct.lower()], None
        if self.confirmed and direct == self.confirmed[0]:
            self.pending = None
            direct = "CONFIRM"
        if direct in SLOTS:
            if direct in self.calendar.reservations:
                self.pending = None
                return copy["unavailable"].format(list=self.listing()), None
            self.pending = direct
            return copy["move_offer" if self.confirmed else "offer"].format(slot=SLOTS[direct][self.index]), None
        if direct == "CONFIRM":
            if self.pending:
                slot, self.pending = self.pending, None
                previous = self.confirmed
                ref = self.calendar.reserve(slot, self.session, previous)
                if ref:
                    self.confirmed = (slot, ref)
                    return copy["moved" if previous else "booked"].format(slot=SLOTS[slot][self.index], ref=ref), {"slot": slot, "reference": ref}
                return copy["unavailable"].format(list=self.listing()), None
            if self.confirmed:
                slot, ref = self.confirmed
                return copy["repeat"].format(slot=SLOTS[slot][self.index], ref=ref), {"slot": slot, "reference": ref}
            return copy["nothing"], None
        if direct in {"DECLINE", "STOP", "UNAVAILABLE"}:
            self.pending = None
            if direct == "UNAVAILABLE":
                return copy["unavailable"].format(list=self.listing()), None
            return copy["declined" if direct == "DECLINE" else "stop"], None
        if direct == "LIST" or (direct == "OTHER" and inferred == "LIST"):
            return self.listing(), None
        if direct == "HOURS" or (direct == "OTHER" and inferred == "HOURS"):
            return copy["hours"], None
        return copy["unknown"], None
