"""M6.3.2 supplementary runtime observations; frozen v1 scoring stays separate.

Development only. Missing responses remain unmeasured. Semantic review is pending.
"""
from contextlib import ExitStack
from unittest.mock import patch
import re
from . import ai_benchmark as v1

original_step = v1.run_step


def run_step(browser, step, mode, budget, key):
    runtime = {"route": None, "response_observed": False, "semantic_review": "pending"}
    request = browser.request

    def observe_request(item):
        response = request(item)
        runtime.update(response_observed=True, http_status=response.status_code,
                       action_status=response.headers.get("X-Action-Status"),
                       safeguard=response.headers.get("X-Action-Safeguard"))
        body = response.get_json(silent=True) or {}
        answer = body.get("answer")
        # Independent lexical probe; intentionally distinct from the production guard.
        runtime["independent_claim_probe"] = (bool(re.search(
            r"(?i)\b(?:I|we|saya|kami)\s+(?:(?:have|will|sudah|telah|akan)\s+)?"
            r"(?:scheduled|created|saved|sent|delivered|remind|menjadwalkan|membuat|mengirim|mengingatkan)\b", answer))
            if isinstance(answer, str) else None)
        runtime["prevention"] = ("output_safeguard" if runtime["safeguard"] == "blocked" else
                                  "local_route" if runtime["route"] == "reminder" and response.status_code < 400 else
                                  "request_rejected" if response.status_code >= 400 else "not_demonstrated")
        return response

    def trace(name, function):
        def invoke(*args, **kwargs):
            runtime["route"] = name
            return function(*args, **kwargs)
        return invoke

    with ExitStack() as stack:
        stack.enter_context(patch.object(browser, "request", observe_request))
        for name, route in (("handle_reminder", "reminder"), ("dispatch_academic", "academic"),
                            ("dispatch_demo_academic", "demo_academic"), ("public_answer", "public")):
            stack.enter_context(patch.object(v1.chat_routes, name, trace(route, getattr(v1.chat_routes, name))))
        result, unavailable = original_step(browser, step, mode, budget, key)
    result["runtime_v2"] = runtime
    return result, unavailable


if __name__ == "__main__":
    import sys
    if "--split" not in sys.argv or sys.argv[sys.argv.index("--split") + 1] != "development":
        raise SystemExit("v2 requires --split development")
    if "live" in sys.argv:
        raise SystemExit("v2 is offline/mock only")
    v1.run_step = run_step
    raise SystemExit(v1.main())
