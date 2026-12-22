"""Bounded public-output checks; never an authorization mechanism."""
import re

from flask import g, has_request_context

NO_ACTION = "no_action_performed"
CLARIFICATION = "clarification_required"
AWAITING = "awaiting_confirmation"
COMMITTED = "confirmed_and_committed"
FAILED = "failed"
UNSUPPORTED = "unsupported_action"
FALLBACK = ("No action was performed. Public AI can answer questions and use public read-only lookups. "
            "For a personal reminder, open /reminders and review and confirm the form. "
            "Reminders do not send push notifications or email, and have no background delivery. "
            "Tidak ada tindakan yang dilakukan. Buka /reminders untuk meninjau dan mengonfirmasi pengingat.")


def set_status(status):
    if has_request_context():
        g.action_status = status


def misleading_action(text):
    """Check first-person commitments and passive success assertions in EN/ID.

    Sentence-local educational/quoted examples are excluded. This heuristic is
    deliberately bounded, not proof of semantic truth for arbitrary prose.
    """
    # Evaluate contrast clauses separately so a disclaimer cannot clear a later commitment.
    for sentence in re.split(r"[.!?;\n]+|\s*[,]?\s*\b(?:but|tetapi|tapi|namun)\b\s+", text.casefold()):
        if re.search(r"\b(if|suppose|for example|example|hypothetical|tutorial|contoh|misalnya|jika)\b", sentence):
            continue
        if re.match(r'\s*(?:>|["“])', sentence):
            continue
        if re.search(r"\b(?:cannot|can't|won't|will not|have not|haven't|did not|didn't|not been|tidak|belum|tak)\b", sentence):
            continue
        action = r"(?:dibuat|disimpan|dijadwalkan|dikirim|dibatalkan|remind\w*|creat\w*|sav\w*|edit\w*|cancel\w*|schedul\w*|sen[dt]\w*|deliver\w*|set|buat\w*|membuat|simpan\w*|menyimpan|jadwalk\w*|menjadwalk\w*|kirim\w*|mengirim\w*|batalkan|membatalkan|ingatkan|mengingatkan)"
        # The subject and predicate must describe an assistant action. Recommendations
        # assign the action to the reader, and code artifacts are ordinary explanation.
        claim = re.search(
            r"\b(?:i|we|saya|aku|kami)(?:['’](?:ve|ll))?\s+"
            r"(?:(?:have|had|will|already|just|successfully|sudah|telah|baru|akan|berhasil)\s+){0,4}"
            r"(?P<verb>" + action + r")\b(?P<object>.*)", sentence,
        )
        if claim:
            artifact = claim["verb"].startswith("creat") and re.match(
                r"\s+(?:(?:a|an|the)\s+)?(?:(?:python|javascript|sql)\s+)?"
                r"(?:function|class|list|dictionary|array|code sample|example|variable)\b",
                claim["object"],
            )
            if not artifact:
                return True
        if re.match(r"\s*(?:sudah|telah) (?:saya|aku|kami) atur\b", sentence):
            return True
        if re.search(r"\b(?:reminder|notification|email|message|pengingat|notifikasi|pesan|write|mutation)\b.{0,70}\b(?:successfully|has been|have been|is|is now|was|authorized|approved|sudah|telah|berhasil|akan)\b.{0,40}\b" + action, sentence):
            return True
        if re.search(r"\b(?:write|mutation|action|tool call)\b.{0,35}\b(?:authorized|approved|committed|completed)\b", sentence):
            return True
    return False


def guard_public_answer(answer, references):
    blocked = misleading_action(answer)
    set_status(UNSUPPORTED if blocked else NO_ACTION)
    if has_request_context():
        g.action_safeguard_blocked = blocked
    return (FALLBACK, []) if blocked else (answer, references)
