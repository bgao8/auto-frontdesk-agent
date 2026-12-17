"""LLM zero-shot baseline (#31): why train a model instead of just asking the LLM?

Claude picks one of the 12 systems from a short description of each, with no examples and no
training. It's the same model the agent runs on, so this is the real alternative: let the agent
decide the system itself and drop the classifier.

Every model is scored on exactly the same messages:
- chat: all 120 chat-style messages
- test: a random N_TEST owner-written complaints from NHTSA test (2025-26)

Chat is classified twice to measure consistency (does the same message get the same answer?).
The prompt was written once and not tuned on these sets. A refusal or failed call counts as wrong.

Known bias: an LLM from the same family wrote the chat messages, which may favor this baseline.
Predictions are saved, so scoring again is free; pass rerun=True to call the API again.
"""

import json
import random
import time
from concurrent.futures import ThreadPoolExecutor

import anthropic
import numpy as np
from scipy.stats import binomtest

from frontdesk import config
from frontdesk.tools.triage_symptom import REFER_OUT, SYSTEM_TO_SERVICES
from frontdesk.triage import chatset, evaluate, tfidf
from frontdesk.triage.data import load_split
from frontdesk.triage.keywords import KeywordClassifier
from frontdesk.triage.labels import SYSTEMS

MODEL = config.AGENT_MODEL
EFFORT = "low"  # a one-word answer; little reasoning needed
PRICE_IN, PRICE_OUT = 2.00, 10.00  # Claude Sonnet 5.5, $ per million tokens
N_TEST = 500
SEED = 0
WORKERS = 8
RESULT_PATH = evaluate.RESULTS_DIR / "zeroshot.json"

# The same category merges the trained model's labels come from (labels.py), in plain words.
DESCRIPTIONS = {
    "brakes": "service brakes, ABS, parking brake",
    "body_safety": "airbags, seat belts, seats, body structure, doors, latches and locks",
    "driver_assist": "collision avoidance and automatic braking, lane keeping, backup camera, "
                     "stability and traction control, cruise and speed control",
    "electrical": "battery, wiring, dashboard, screens and other electrical systems",
    "engine": "engine and engine cooling",
    "fuel": "fuel system, and hybrid or electric propulsion",
    "lighting": "exterior lights",
    "powertrain": "transmission, clutch, driveline, axles",
    "steering": "steering system",
    "suspension": "suspension system",
    "tires_wheels": "tires and wheels",
    "visibility": "windshield, windows, mirrors, wipers, defroster",
}
assert set(DESCRIPTIONS) == set(SYSTEMS)

SYSTEM_PROMPT = (
    "You classify a vehicle owner's description of a problem into the one vehicle system most "
    "likely at fault.\n\nSystems:\n" + "\n".join(f"- {s}: {DESCRIPTIONS[s]}" for s in SYSTEMS)
)
SCHEMA = {
    "type": "object",
    "properties": {"system": {"type": "string", "enum": SYSTEMS}},
    "required": ["system"],
    "additionalProperties": False,
}


# --- Calling the model --------------------------------------------------------------------------

def classify(client: anthropic.Anthropic, text: str) -> dict:
    """One message -> {"system" (None if it failed), "ms", "input", "output", "error"}."""
    started = time.perf_counter()
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": text}],
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except anthropic.APIError as e:
        return {"system": None, "ms": None, "input": 0, "output": 0, "error": type(e).__name__}
    result = {"system": None, "ms": (time.perf_counter() - started) * 1000, "error": None,
              "input": response.usage.input_tokens, "output": response.usage.output_tokens}
    if response.stop_reason != "end_turn":
        return {**result, "error": response.stop_reason}
    answer = "".join(b.text for b in response.content if b.type == "text")
    return {**result, "system": json.loads(answer)["system"]}


def _classify_all(client, texts: list[str]) -> list[dict]:
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(lambda t: classify(client, t), texts))


def _test_sample() -> list[dict]:
    rows = sorted((r for r in load_split("test") if r["source"] == "owner"), key=lambda r: r["odino"])
    return random.Random(SEED).sample(rows, N_TEST)


# --- Scoring ------------------------------------------------------------------------------------

def _starting_job(system: str | None) -> tuple:
    """What the agent would do with this prediction. Two systems with the same job are equally useful."""
    if system in REFER_OUT:
        return ("refer_out",)
    return tuple(SYSTEM_TO_SERVICES.get(system, ("no_answer",)))


def _score(labels: list[str], predicted: list[str | None]) -> dict:
    answers = [p or "no_answer" for p in predicted]
    jobs = np.mean([_starting_job(t) == _starting_job(p) for t, p in zip(labels, predicted)])
    return {"metrics": evaluate.evaluate(labels, answers), "service_accuracy": float(jobs)}


def _paired(labels, a, b) -> dict:
    """McNemar's exact test: on messages where only one model is right, is the split lopsided?"""
    only_a = sum(x == t != y for t, x, y in zip(labels, a, b))
    only_b = sum(y == t != x for t, x, y in zip(labels, a, b))
    p = binomtest(only_a, only_a + only_b).pvalue if only_a + only_b else 1.0
    return {"only_tfidf_right": only_a, "only_llm_right": only_b, "p_value": float(p)}


def run(rerun: bool = False) -> str:
    chat, test = chatset.load(), _test_sample()
    sets = {"chat": ([r["message"] for r in chat], [r["label"] for r in chat], [r["odino"] for r in chat]),
            "test": ([r["text"] for r in test], [r["label"] for r in test], [r["odino"] for r in test])}

    saved = json.loads(RESULT_PATH.read_text()) if RESULT_PATH.exists() and not rerun else None
    if saved:
        calls = saved["calls"]
        if any(calls[k + "_ids"] != sets[k][2] for k in sets):
            raise SystemExit("Saved predictions are for different messages; pass --rerun.")
    else:
        client = anthropic.Anthropic(max_retries=5)
        calls = {"chat": _classify_all(client, sets["chat"][0]),
                 "chat_repeat": _classify_all(client, sets["chat"][0]),
                 "test": _classify_all(client, sets["test"][0]),
                 "chat_ids": sets["chat"][2], "test_ids": sets["test"][2]}

    train = [r for r in load_split("train") if r["source"] == "owner"]
    keywords = KeywordClassifier().fit([r["text"] for r in train], [r["label"] for r in train])
    pipe = tfidf.load()

    scores = {}
    for name, (texts, labels, _) in sets.items():
        trained = pipe.predict(texts).tolist()
        llm = [c["system"] for c in calls[name]]
        scores[name] = {"n": len(texts),
                        "keywords": _score(labels, keywords.predict(texts)),
                        "tfidf": _score(labels, trained),
                        "llm": {**_score(labels, llm), **_usage(calls[name])},
                        "tfidf_vs_llm": _paired(labels, trained, llm)}
    pairs = list(zip(calls["chat"], calls["chat_repeat"]))
    agreement = sum(a["system"] == b["system"] and a["system"] is not None for a, b in pairs) / len(pairs)

    everything = calls["chat"] + calls["chat_repeat"] + calls["test"]
    spent = sum(c["input"] * PRICE_IN + c["output"] * PRICE_OUT for c in everything) / 1e6
    settings = saved["settings"] if saved else {"model": MODEL, "effort": EFFORT, "seed": SEED}
    evaluate.save("zeroshot", {"settings": settings, "cost_usd": spent, "chat_agreement": agreement,
                               "scores": scores, "calls": calls})
    return _report(settings, scores, agreement, spent)


def _usage(calls: list[dict]) -> dict:
    ms = [c["ms"] for c in calls if c["ms"] is not None]
    cost = sum(c["input"] * PRICE_IN + c["output"] * PRICE_OUT for c in calls) / 1e6
    return {"failed": sum(c["system"] is None for c in calls),
            "cost_per_1000_usd": cost / len(calls) * 1000,
            "median_ms": float(np.median(ms)), "p95_ms": float(np.percentile(ms, 95))}


def _report(settings, scores, agreement, spent) -> str:
    names = {"keywords": "Keyword rules", "tfidf": "TF-IDF + log. reg.", "llm": "Claude zero-shot"}
    out = [f"Zero-shot: {settings['model']}, effort {settings['effort']}"]
    for name, s in scores.items():
        out += [f"\n{name} (n = {s['n']}, same messages for every model)",
                f"{'model':20}{'accuracy':>10}{'macro-F1':>10}{'right job':>11}"]
        out += [f"{label:20}{s[k]['metrics']['accuracy']:>10.1%}{s[k]['metrics']['macro_f1']:>10.3f}"
                f"{s[k]['service_accuracy']:>11.1%}" for k, label in names.items()]
        v, u = s["tfidf_vs_llm"], s["llm"]
        out += [f"Only TF-IDF right: {v['only_tfidf_right']}, only Claude right: {v['only_llm_right']} "
                f"(McNemar p = {v['p_value']:.3f})",
                f"Claude: ${u['cost_per_1000_usd']:.2f} per 1,000, median {u['median_ms']:,.0f} ms, "
                f"p95 {u['p95_ms']:,.0f} ms, {u['failed']} failed",
                "Claude's most common confusions:\n" + evaluate.top_confusions(s["llm"]["metrics"], k=5)]
    out.append(f"\nSame answer on a second run of chat: {agreement:.1%}. Total API cost: ${spent:.2f}.")
    return "\n".join(out)
