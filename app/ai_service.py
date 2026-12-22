import logging
import re
from time import perf_counter

from groq import APIError, APITimeoutError, Groq, RateLimitError
import httpx

from .action_reliability import guard_public_answer, misleading_action
from .ai_context import json_text
from .ai_grounding import applicable_evidence, evidence_notice, model_links, reference_markers, safe_evidence_text
from .ai_knowledge import campus_unavailable, decimal_classroom_codes, identifiers
from .ai_prompt import SYSTEM_PROMPT
from .ai_tools import InvalidToolCall, TOOL_SCHEMAS, dispatch_public, validate_call
from .intent_diagnostics import attempt_scope, completion_metadata, observation, provider_response


MAX_INPUT_TOKENS = 14_000
MAX_COMPLETION_TOKENS = 768
MAX_ANSWER_CHARS = 4000


class ChatError(Exception):
    def __init__(self, message, status=503, retry_after=None, *, provider_reason=None):
        self.message = message
        self.status = status
        self.retry_after = retry_after
        self.provider_reason = provider_reason


def _groq(key):
    # SDK debug output can include raw requests and exception bodies.
    for name in ("groq", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    timeout = httpx.Timeout(8, connect=3)
    return Groq(
        api_key=key, base_url="https://api.groq.com", max_retries=0, timeout=timeout,
        http_client=httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False,
                                 event_hooks={"response": [provider_response]}),
    )


class References:
    def __init__(self):
        self.entries = {}

    def add(self, results, *, for_provider=False):
        data = []
        for item in results:
            if item.key not in self.entries:
                self.entries[item.key] = (len(self.entries) + 1, item)
            number, _ = self.entries[item.key]
            row = {"reference": number, "title": item.title, "excerpt": item.content}
            if item.campus or not for_provider:
                row["campus"] = item.campus
            if not for_provider:
                row.update(source=item.source_name, updated_at=item.updated_at)
            data.append(row)
        return data

    def cited_by(self, answer):
        cited = reference_markers(answer)
        return [{
            "reference": number, "title": item.title, "source_name": item.source_name,
            "source_url": item.source_url, "updated_at": item.updated_at,
            **({"campus": item.campus} if item.campus else {}),
        } for number, item in self.entries.values() if f"[{number}]" in cited]

    def validate_markers(self, answer):
        available = {f"[{number}]" for number, _ in self.entries.values()}
        return reference_markers(answer) <= available


def model_options(model):
    if model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}:
        return {"include_reasoning": False, "reasoning_effort": "low"}
    return {}


def planned_input_tokens(messages, options):
    # UTF-8 JSON bytes conservatively bound byte-based tokenizers. The
    # allowance covers provider message framing and schema translation.
    return len(json_text({"messages": messages, **options}).encode("utf-8")) + 512


def _complete(client, model, turns, current, continuation, quota, *, allow_tools=True, language=None):
    options = model_options(model)
    if not continuation and allow_tools:
        options.update(tools=TOOL_SCHEMAS, tool_choice="auto")

    history = [
        {"role": role, "content": text}
        for turn in turns
        for role, text in zip(("user", "assistant"), turn)
    ]
    instruction = {"id": "Reply in Indonesian.", "en": "Reply in English."}.get(language)
    system = {"role": "system", "content": f"{SYSTEM_PROMPT}\n{instruction}" if instruction else SYSTEM_PROMPT}
    while True:
        messages = [system, *history, current, *continuation]
        planned_input = planned_input_tokens(messages, options)
        if planned_input <= MAX_INPUT_TOKENS:
            break
        if not history:
            raise ChatError("This chat is too long to answer. Try a shorter message.", 400)
        del history[:2]
    quota.completion(planned_input + MAX_COMPLETION_TOKENS)
    return request_completion(client, model, messages, options, MAX_COMPLETION_TOKENS)


def request_completion(client, model, messages, options, max_completion_tokens):
    reserved = planned_input_tokens(messages, options) + max_completion_tokens
    request_kind = "structured" if "response_format" in options else "chat"
    with attempt_scope(reserved, request_kind) as record:
        started = perf_counter()
        reason = None
        try:
            result = client.chat.completions.create(
                model=model, messages=messages, max_completion_tokens=max_completion_tokens, **options,
            )
            completion_metadata(record, result)
            choice, = result.choices
            message = choice.message
            if (message.role != "assistant" or not isinstance(choice.finish_reason, str)
                    or (message.tool_calls is not None and not isinstance(message.tool_calls, list))):
                raise ValueError()
            return choice
        except RateLimitError as error:
            reason = "provider_rate_limit"
            provider_response(error.response)
            wait = min(86400, max(1, record.get("rate_limits", {}).get("retry-after", 60)))
            raise ChatError("The AI provider is busy. Try again shortly.", 429, wait, provider_reason=reason) from None
        except (APITimeoutError, httpx.TimeoutException):
            reason = "provider_timeout"
            raise ChatError("The AI provider took too long to respond. Try again.", 504, provider_reason=reason) from None
        except (APIError, httpx.HTTPError) as error:
            reason = "provider_api_error"
            response = getattr(error, "response", None)
            if response is not None:
                provider_response(response)
            raise ChatError("The AI provider could not answer right now. Try again later.",
                            provider_reason=reason) from None
        except (ValueError, TypeError, AttributeError):
            reason = "invalid_structured_response"
            raise ChatError("The AI provider could not answer right now. Try again later.",
                            provider_reason=reason) from None
        except Exception:
            reason = "provider_client_exception"
            raise
        finally:
            observation("provider", "failed" if reason else "returned", reason=reason,
                        latency_ms=round((perf_counter() - started) * 1000, 3), **record)


def _tool_response(choice, knowledge, campus, references, question, *, research_trial=False):
    from .public_boundaries import navigation_codes

    if choice.finish_reason != "tool_calls" or len(choice.message.tool_calls) != 1:
        raise InvalidToolCall()
    call, = choice.message.tool_calls
    if (call.type != "function" or not isinstance(call.id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", call.id)):
        raise InvalidToolCall()
    function = call.function
    query, campus_hint = validate_call(function.name, function.arguments)
    classroom = function.name == "find_classroom"
    catalog = classroom or function.name == "get_courses"
    requested_codes = identifiers(question) if catalog else []
    proposed_codes = identifiers(query) if catalog else []
    decimal_query = decimal_classroom_codes(query) if classroom else []
    if classroom:
        requested_codes = navigation_codes(question) or requested_codes
        proposed_codes += decimal_query
    if not campus and (campus_hint or catalog):
        status, results = "campus_required", []
    elif (requested_codes or decimal_query) and proposed_codes != requested_codes:
        status, results = "no_verified_match", []
    else:
        status, results = dispatch_public(function.name, function.arguments, knowledge, campus)
    if campus and function.name == "find_classroom" and status == "no_verified_match":
        return None
    return [
        {"role": "assistant", "tool_calls": [{
            "id": call.id, "type": "function",
            "function": {"name": function.name, "arguments": function.arguments},
        }]},
        {"role": "tool", "tool_call_id": call.id, "content": json_text({
            "status": status, "references": references.add(results, for_provider=not research_trial),
        })},
    ]


def reviewed_answer(question, knowledge, campus, planned):
    """Render reviewed public evidence directly without another provider completion."""
    from .public_boundaries import educational_answer

    if planned.concept:
        return educational_answer(planned.concept, planned.language), []
    if planned.policy or planned.grounded:
        return _reviewed_articles(question, knowledge.search(question, campus), campus, planned.language,
                                  policy=planned.policy)
    else:
        status, evidence = dispatch_public(planned.tool, json_text(planned.arguments), knowledge, campus)
        observation("public_answer", "catalog", reason=status)
        idn = planned.language == "id"
        if status == "campus_required":
            return ("Ruang tersebut berada di kampus mana?" if idn else "Which campus is the room on?"), []
        if status == "selected_campus_conflict":
            return ("Nama kampus berbeda. Pilih satu kampus." if idn
                    else "The campus names conflict. Please choose one campus."), []
        if status != "found":
            label = campus.name if campus else planned.arguments.get("campus")
            if planned.tool == "find_classroom" and label:
                return campus_unavailable(question, label, classroom=status == "no_verified_match", language=planned.language), []
            return ("Belum ada hasil terverifikasi dalam katalog." if idn
                    else "The reviewed catalog has no verified match."), []
    if planned.tool == "search_campus_info":
        return _reviewed_articles(question, evidence, campus, planned.language)
    return _render_evidence(evidence)


def policy_unverified(language):
    return evidence_notice(language, policy=True)


def _render_evidence(evidence, notice=None):
    references = References()
    rows = references.add(evidence)
    answer = "\n".join(f"{safe_evidence_text(row['title'])}: {safe_evidence_text(row['excerpt'])} [{row['reference']}]"
                       for row in rows)
    answer = f"{notice}\n\n{answer}" if notice else answer
    return guard_public_answer(answer, references.cited_by(answer))


def _reviewed_articles(question, evidence, campus, language, *, policy=False):
    evidence, conflict = applicable_evidence(question, evidence, campus, policy=policy)
    observation("public_answer", "reviewed" if evidence else "abstained",
                reason="reviewed_evidence_conflict" if conflict else
                "reviewed_evidence_available" if evidence else "reviewed_evidence_missing")
    if not evidence:
        return evidence_notice(language, policy=policy, conflict=conflict), []
    notice = evidence_notice(language, conflict=conflict, partial=True)
    return _render_evidence(evidence, notice)


def answer_chat(key, model, question, turns, knowledge, campus, quota, *, planned=None, language=None,
                research_trial=False):
    from .chat_language import inferred_language
    from .public_boundaries import (
        campus_facts, campus_policy, campus_policy_claim, navigation_code, navigation_codes,
        navigation_request, programming_explanation, source_summary,
    )

    if planned is not None and (planned.policy or planned.grounded or planned.tool == "find_classroom"):
        return reviewed_answer(question, knowledge, campus, planned)
    language = language or (inferred_language(question) if not research_trial else None) or (
        planned.language if planned else None
    )
    reply_language = language or ("id" if re.search(r"\b(?:kampus|syarat|berapa|ruang|kapan|di mana)\b", question, re.I) else "en")
    if not research_trial:
        room = navigation_code(question)
        if room:
            from .intent_router import PublicPlan
            return reviewed_answer(question, knowledge, campus, PublicPlan("find_classroom", {"query": room}, reply_language))
        if len(navigation_codes(question)) > 1:
            return ("Pilih satu kode ruang." if reply_language == "id" else "Which room code should I look up?"), []
    references = References()
    educational = planned is not None and planned.educational
    if not research_trial and not educational and source_summary(question):
        return _reviewed_articles(question, knowledge.search(question, campus), campus, reply_language)
    evidence = knowledge.search(question, campus) if not educational and (planned is None or not planned.tool) else []
    lookup_status = None
    if planned is not None and planned.tool:
        lookup_status, evidence = dispatch_public(
            planned.tool, json_text(planned.arguments), knowledge, campus,
        )
    if not research_trial and not educational and (planned is None or not planned.tool):
        policy = campus_policy(question, bool(campus))
        if policy or campus_facts(question) and not navigation_request(question):
            return _reviewed_articles(question, evidence, campus, reply_language, policy=policy)
    current = {"role": "user", "content": json_text({
        "question": question,
        "selected_campus": campus.name if campus else None,
        "references": references.add(evidence, for_provider=not research_trial),
        **({"lookup_status": lookup_status} if lookup_status else {}),
    })}
    # One optional local lookup followed by one final completion, with no SDK retries.
    allow_tools = planned is None and (
        research_trial or campus is not None or bool(evidence) or not programming_explanation(question)
    )
    observation("response_generation", "public", reason="educational" if educational else "public_chat")
    with _groq(key) as client:
        choice = _complete(client, model, turns, current, [], quota, allow_tools=allow_tools,
                           language=language)
        if choice.message.tool_calls and allow_tools:
            try:
                continuation = _tool_response(choice, knowledge, campus, references, question, research_trial=research_trial)
            except (InvalidToolCall, TypeError, AttributeError):
                raise ChatError("The AI could not complete a public lookup. Try rephrasing your question.", 502) from None
            if continuation is None:
                return campus_unavailable(question, campus.name, classroom=True, language=language), []
            choice = _complete(client, model, turns, current, continuation, quota, language=language)
    answer = choice.message.content
    if (choice.message.tool_calls or choice.finish_reason != "stop"
            or not isinstance(answer, str) or not answer.strip()):
        observation("public_answer", "failed", reason="incomplete_completion")
        raise ChatError("The AI returned an incomplete response. Try again.", 502)
    try:
        answer = answer.strip()[:MAX_ANSWER_CHARS]
        answer.encode("utf-8")
    except UnicodeError:
        observation("public_answer", "failed", reason="incomplete_completion")
        raise ChatError("The AI returned an incomplete response. Try again.", 502) from None
    citations = references.cited_by(answer)
    if research_trial or misleading_action(answer):
        return guard_public_answer(answer, citations)
    if not references.validate_markers(answer) or model_links(answer):
        observation("public_answer", "abstained", reason="invalid_reference")
        return evidence_notice(reply_language), []
    if not citations and (campus_policy_claim(answer, bool(campus)) or campus_facts(answer)):
        observation("public_answer", "abstained", reason="unverified_campus_policy")
        return policy_unverified(reply_language), []
    if citations:
        numbers = {reference["reference"] for reference in citations}
        cited = [item for number, item in references.entries.values() if number in numbers]
        if all(item.key[0] != "article" for item in cited):
            return _render_evidence(cited)
        return _reviewed_articles(question, cited, campus, reply_language)
    return guard_public_answer(answer, citations)
