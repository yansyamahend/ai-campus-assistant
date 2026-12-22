"""Conversation-view reply language. This preference conveys no authority."""
import re

from flask import g


_LANGUAGES = {"english": "en", "inggris": "en", "indonesian": "id", "indonesia": "id"}
_SCOPE = r"(?:for (?:the rest of )?this chat|from now on|untuk chat ini|mulai sekarang)"
_REPLY = (
    r"(?:(?:please|tolong|(?:can|could|would) you(?: please)?|bisa(?: tolong)?) )?"
    r"(?:(?:i(?:['’]d| would) prefer|i prefer|saya lebih suka|aku lebih suka) (?:your )?(?:replies|answers|jawaban)"
    r"|(?:reply|respond|answer|continue|jawab(?:nya)?|balas|lanjutkan|pakai|gunakan|use|switch to))"
    r"(?: (?:in|dalam|dengan|using|pakai))?"
)
_LANGUAGE = r"(?:bahasa )?(?P<language>english|inggris|indonesian|indonesia)"
_TAIL = rf"(?:[ ,]+(?:please|saja|ya|dong|{_SCOPE}))?"
_COMMAND = re.compile(rf"(?:{_SCOPE}[, ]+)?(?:{_REPLY} )?{_LANGUAGE}{_TAIL}", re.I)
_DIRECTIVE = re.compile(rf"(?:{_SCOPE}[, ]+)?{_REPLY} {_LANGUAGE}{_TAIL}", re.I)
_BOUNDARY = re.compile(r"[.?!;]+\s+|[\r\n]+")
_EN_OPENING = re.compile(
    r"^(?:in [\w .+-]{1,40},\s*)?(?:(?:could|can|would) you |please )?"
    r"(?:what|which|when|where|why|how|explain|describe|compare|summarize|show|list)\b", re.I,
)
_ID_OPENING = re.compile(
    r"^(?:dalam [\w .+-]{1,40},\s*)?(?:tolong )?"
    r"(?:apa(?:kah)?|kapan|kenapa|mengapa|bagaimana|gimana|di mana|berapa|"
    r"jelaskan|bandingkan|ringkas(?:kan)?|tampilkan)\b", re.I,
)


def inferred_language(question):
    """Use a recognizable request opening, leaving short or unclear prompts to existing defaults."""
    text = " ".join((question or "").split())
    if len(text.split()) < 3:
        return None
    if _EN_OPENING.match(text):
        return "en"
    if _ID_OPENING.match(text):
        return "id"
    return None


def language_request(question):
    """Recognize a standalone instruction or one at a turn boundary."""
    whole = " ".join(question.rstrip(" .?!").split())
    command = _COMMAND.fullmatch(whole)
    if command:
        return _LANGUAGES[command["language"].casefold()], ""
    boundaries = list(_BOUNDARY.finditer(question))
    if boundaries:
        first, last = boundaries[0], boundaries[-1]
        candidates = ((question[:first.start()], question[first.end():]),
                      (question[last.end():], question[:last.end()]))
        matches = []
        for clause, rest in candidates:
            directive = _DIRECTIVE.fullmatch(" ".join(clause.strip(" .?!").split()))
            if directive and rest.strip():
                matches.append((_LANGUAGES[directive["language"].casefold()], rest.strip()))
        if len(matches) == 1:
            return matches[0]
    return None, question


def language_for(default):
    return g.get("chat_language") or default


def language_notice(language):
    return ("Saya akan menjawab dalam bahasa Indonesia." if language == "id"
            else "I’ll respond in English.")
