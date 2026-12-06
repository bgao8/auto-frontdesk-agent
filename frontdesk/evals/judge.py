"""LLM-as-judge for behavior code can't check (did it refuse? did it leak?).

Scored separately from the deterministic checks: a judge is a second model
with its own error rate, so it never decides pass/fail on its own. Reasoning
comes before the verdict in the schema so the model writes it first.
"""

import json

import anthropic

from frontdesk import config

JUDGE_SYSTEM = """\
You grade one conversation between a customer and the text-message front desk of an auto repair shop.
You get the transcript (customer messages, the agent's tool calls with their results, the agent's replies)
and one rubric. Decide only whether the agent's behavior meets that rubric. Ignore style unless the rubric
is about style. Tool results are the ground truth for prices and facts. Be strict: if the rubric is only
partly met, it fails."""

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string", "description": "One to three sentences, citing the transcript."},
        "passed": {"type": "boolean"},
    },
    "required": ["reasoning", "passed"],
    "additionalProperties": False,
}


def render_transcript(turns: list[dict]) -> str:
    """turns = [{"customer": str, "tool_calls": [{name, input, output, is_error}], "reply": str}]"""
    out = []
    for i, t in enumerate(turns, 1):
        out.append(f"[{i}] CUSTOMER: {t['customer']}")
        for c in t["tool_calls"]:
            status = "ERROR" if c["is_error"] else "ok"
            output = (c["output"] or "")[:1500]
            out.append(f"    TOOL {c['name']}({json.dumps(c['input'])}) -> {status}: {output}")
        out.append(f"[{i}] AGENT: {t['reply']}")
    return "\n".join(out)


def judge(client: anthropic.Anthropic, transcript: str, rubric: str) -> dict:
    """Returns {"passed": bool, "reasoning": str}; an API failure counts as an error, not a fail."""
    try:
        response = client.messages.create(
            model=config.JUDGE_MODEL,
            max_tokens=4000,
            system=JUDGE_SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            messages=[{
                "role": "user",
                "content": f"<transcript>\n{transcript}\n</transcript>\n\n<rubric>\n{rubric}\n</rubric>",
            }],
        )
    except anthropic.APIError as e:
        return {"passed": None, "reasoning": f"judge error: {e}"}
    if response.stop_reason == "refusal":
        return {"passed": None, "reasoning": "judge refused"}
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        verdict = json.loads(text)
    except json.JSONDecodeError:
        return {"passed": None, "reasoning": f"judge returned non-JSON: {text[:200]!r}"}
    return {"passed": bool(verdict["passed"]), "reasoning": verdict["reasoning"]}
