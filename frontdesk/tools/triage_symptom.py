"""triage_symptom: the customer's description of a problem → likely vehicle system
→ starting service.

The model handles language; code handles decisions (docs/classifier-decisions.md
§9):
1. A fixed safety phrase rule runs on every call and never depends on the model.
2. The classifier (TF-IDF + logistic regression) suggests a system with a
probability.
3. Code decides what that means: below τ → one follow-up question;
body_safety/driver_assist
    → refer out; otherwise map the system to a starting service from the shop's
menu.
"""

import re
from functools import cache

from frontdesk.tools.common import reject_extra_args
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError

TAU = 0.5
MAX_CHARS = 2000

SAFETY = re.compile(
    r"\b(won['’]?t stop|can['’]?t stop|no brakes|brakes? (failed|gave out)"
    r"|pedal (went |goes )?(all the way )?to the floor|smoke|smoking|fire|flames?|burning smell"
    r"|smells? (like )?(gas|fuel)|(gas|fuel) leak|leaking (gas|fuel)"
    r"|steering (locked|went out)|wheel (came|fell) off)\b",
    re.I,
)

REFER_OUT = {"body_safety", "driver_assist"}

# DECIDE: maps onto services the shop already offers (the expanded catalog in §10 isn't built).
SYSTEM_TO_SERVICES = {
    "brakes": ["brake_pads_front", "brake_pads_rear"],  # next_step asks which axle
    "steering": ["wheel_alignment"],
    "suspension": ["wheel_alignment"],
    "tires_wheels": ["wheel_alignment"],
    "engine": ["diagnostic"],
    "fuel": ["diagnostic"],
    "powertrain": ["diagnostic"],
    "electrical": ["diagnostic"],
    "lighting": ["diagnostic"],
    "visibility": ["diagnostic"],
}


TRIAGE_SYMPTOM = {
    "name": "triage_symptom",
    "description": (
        "Suggest which vehicle system a customer's problem most likely involves, and a starting "
        "service to quote. Pass the customer's own words exactly as they wrote them; never "
        "summarize, rephrase, or add your own diagnosis. If the problem is described over several "
        "messages, join them. Use this when the customer describes a symptom (a noise, a warning "
        "light, something that feels wrong). Don't use it when they ask for a service by name "
        "(oil change, tire rotation, inspection): quote that directly. If the customer says what "
        "they want done, that wins over this result. The result is a starting point, not a "
        "diagnosis. Always follow next_step."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": "The customer's own words describing the problem, verbatim.",
            },
            "after_follow_up": {
                "type": "boolean",
                "description": (
                    "True if you already asked one follow-up question about this problem and "
                    "description now includes the answer. Default false."
                ),
            },
        },
        "required": ["description"],
        "additionalProperties": False,
    },
}


def triage_symptom(conn, ctx: ToolContext, args: dict) -> dict:
    reject_extra_args(args, {"description", "after_follow_up"})
    text = args.get("description")
    if not isinstance(text, str) or not text.strip():
        raise ToolInputError("'description' is required: the customer's own words, as a string.")
    if len(text) > MAX_CHARS:
        raise ToolInputError(f"'description' is too long (max {MAX_CHARS} characters). Pass only the messages about the problem.")
    after_follow_up = args.get("after_follow_up", False)
    if not isinstance(after_follow_up, bool):
        raise ToolInputError("'after_follow_up' must be true or false.")

    model = _model()
    probs = model.predict_proba([text])[0]
    ranked = sorted(zip(model.classes_, probs), key=lambda sp: -sp[1])
    system, confidence = str(ranked[0][0]), float(ranked[0][1])

    result = {
        "system": system,
        "confidence": round(confidence, 2),
        "alternatives": [{"system": str(s), "confidence": round(float(p), 2)} for s, p in ranked[1:3]],
        "safety_warning": bool(SAFETY.search(text)),
    }

    if confidence < TAU and not after_follow_up:
        step = ("Not sure which system this is. Ask the customer one short follow-up question (the "
                "alternatives can help), then call triage_symptom again with all their messages "
                "about the problem and after_follow_up=true.")
    elif confidence < TAU:
        result["service_codes"] = ["diagnostic"]
        step = "Still not sure after a follow-up. Quote a diagnostic with get_quote."
    elif system in REFER_OUT:
        step = ("This looks like an airbag, seat belt, seat, or driver-assist problem, which the shop "
                "doesn't service. Refer the customer to their dealer and suggest checking for open "
                "recalls at nhtsa.gov/recalls. Don't book it.")
    elif system == "brakes":
        result["service_codes"] = SYSTEM_TO_SERVICES[system]
        step = ("Likely brakes. Ask whether it's the front or rear if they haven't said, then quote "
                "only that axle with get_quote. This is a starting job, not a diagnosis.")
    else:
        result["service_codes"] = SYSTEM_TO_SERVICES[system]
        step = "Suggest this as a starting job, not a diagnosis, and quote it with get_quote."

    if result["safety_warning"]:
        step = ("This may not be safe to drive. Tell the customer not to drive it and offer to "
                "arrange a tow before anything else. Then: " + step)
    result["next_step"] = step
    return result


@cache
def _model():
    """Loaded on first use and kept: the agent starts without the ML packages, and
    the model loads once per process, not once per call."""
    from frontdesk.triage import tfidf
    return tfidf.load()