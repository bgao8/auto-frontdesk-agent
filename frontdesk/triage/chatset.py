"""Chat-style test set (#28): NHTSA test complaints rewritten as short customer texts.

Training complaints are long and formal (median ~85 words); a customer texting the shop writes a
sentence or two. To measure the classifier on input like the agent will actually get, Claude
rewrites held-out complaints as short messages. Each message keeps its source complaint's label
and ID, so the label comes from NHTSA, not from Claude.

Source: owner-written complaints from the test split (2025-26), never used for training or for
choosing the model. Stratified: N_PER_SYSTEM per system, so small systems get a fair test.

Known bias: Claude writes the set and is also one of the compared models (#31). State it on the
slide. Brandon spot-checks a sample for label correctness (SPOTCHECK_PATH).
"""

import csv
import random
import re
from concurrent.futures import ThreadPoolExecutor

import anthropic

from frontdesk.triage.data import ROOT, load_split
from frontdesk.triage.labels import SYSTEMS

WRITER_MODEL = "claude-opus-5-5"
N_PER_SYSTEM = 10  # 12 systems x 10 = 120 messages
SOURCE_MIN_WORDS, SOURCE_MAX_WORDS = 25, 300  # enough detail to rewrite; keeps prompts small
MAX_MESSAGE_WORDS = 40
SEED = 0
SPOTCHECK_N = 30

OUT_DIR = ROOT / "evals" / "triage"
CHAT_PATH = OUT_DIR / "chat_test.csv"
SPOTCHECK_PATH = OUT_DIR / "chat_spotcheck.md"
FIELDS = ["odino", "label", "make", "model", "year", "message", "source_text", "writer_model"]

SYSTEM_PROMPT = (
    "You rewrite vehicle complaints filed with a government safety agency as the text message the "
    "same car owner would send to a local auto repair shop's front desk."
)

INSTRUCTIONS = """Rewrite this complaint as one text message to a repair shop.

Rules:
- 1 or 2 sentences, at most 35 words, casual, first person, like a real text.
- Describe what the driver notices: sounds, feel, smells, warning lights, when it happens.
- Use only details from the complaint. Don't add symptoms or guess causes.
- Name a part only if an ordinary driver would know it (brakes, tires, headlights, steering
  wheel, battery, windshield). Otherwise describe the symptom instead of diagnosing it.
- Don't mention the agency, recalls, dealers, VINs, part numbers, mileage, or the car's make,
  model, or year.
- Reply with the message only.

Complaint:
{text}"""


# --- Build -------------------------------------------------------------------------------------

def build(rebuild: bool = False) -> str:
    """Sample source complaints, have Claude rewrite them, save the set and a spot-check sheet."""
    if CHAT_PATH.exists() and not rebuild:
        raise SystemExit(f"{CHAT_PATH.relative_to(ROOT)} already exists; pass --rebuild to replace it.")

    pools = _candidate_pools()
    client = anthropic.Anthropic()
    rows, usage, skipped = [], {"input": 0, "output": 0}, 0

    # Take N_PER_SYSTEM from each system's shuffled pool; if a rewrite fails, draw the next one.
    wanted = {s: N_PER_SYSTEM for s in SYSTEMS}
    while any(wanted.values()):
        batch = []
        for s in SYSTEMS:
            for _ in range(wanted[s]):
                if not pools[s]:
                    raise SystemExit(f"Ran out of source complaints for {s}.")
                batch.append(pools[s].pop())
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda r: _rewrite(client, r), batch))
        for source, (message, in_tok, out_tok) in zip(batch, results):
            usage["input"] += in_tok
            usage["output"] += out_tok
            if message is None:
                skipped += 1
                continue
            rows.append(_row(source, message))
            wanted[source["label"]] -= 1

    rows.sort(key=lambda r: (SYSTEMS.index(r["label"]), r["odino"]))
    _write(rows)
    _write_spotcheck(rows)

    cost = usage["input"] / 1e6 * 4 + usage["output"] / 1e6 * 20  # Opus 5.5 list price
    words = sorted(len(r["message"].split()) for r in rows)
    return (f"Wrote {len(rows)} messages to {CHAT_PATH.relative_to(ROOT)} "
            f"({N_PER_SYSTEM} per system; {skipped} rewrites rejected and replaced).\n"
            f"Message length: median {words[len(words) // 2]} words, max {words[-1]}.\n"
            f"Tokens: {usage['input']:,} in / {usage['output']:,} out, about ${cost:.2f}.\n"
            f"Spot-check sheet: {SPOTCHECK_PATH.relative_to(ROOT)}")


def _candidate_pools() -> dict[str, list[dict]]:
    """Owner-written test complaints of a usable length, shuffled per system (fixed seed)."""
    rng = random.Random(SEED)
    pools: dict[str, list[dict]] = {s: [] for s in SYSTEMS}
    for r in load_split("test"):
        n = len(r["text"].split())
        if r["source"] == "owner" and SOURCE_MIN_WORDS <= n <= SOURCE_MAX_WORDS:
            pools[r["label"]].append(r)
    for s in SYSTEMS:
        pools[s].sort(key=lambda r: r["odino"])  # stable order before shuffling
        rng.shuffle(pools[s])
    return pools


def _rewrite(client: anthropic.Anthropic, source: dict) -> tuple[str | None, int, int]:
    """One complaint -> one short message. Returns (message or None if unusable, tokens in, out)."""
    try:
        response = client.beta.messages.create(
            model=WRITER_MODEL,
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": INSTRUCTIONS.format(text=source["text"])}],
            output_config={"effort": "low"},  # a short rewrite; little reasoning needed
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if the model declines, the API retries on a fallback model
        )
    except anthropic.APIError as e:
        print(f"  {source['odino']}: API error, skipped ({e})")
        return None, 0, 0

    usage = (response.usage.input_tokens, response.usage.output_tokens)
    if response.stop_reason == "refusal":
        return None, *usage
    text = " ".join(b.text for b in response.content if b.type == "text").strip().strip('"')
    text = re.sub(r"\s+", " ", text)
    if not text or len(text.split()) > MAX_MESSAGE_WORDS:
        return None, *usage
    return text, *usage


def _row(source: dict, message: str) -> dict:
    return {"odino": source["odino"], "label": source["label"], "make": source["make"],
            "model": source["model"], "year": source["year"], "message": message,
            "source_text": source["text"], "writer_model": WRITER_MODEL}


def _write(rows: list[dict]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(CHAT_PATH, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def _write_spotcheck(rows: list[dict]) -> None:
    """A random sample to check by hand: does the message still describe the labeled system?"""
    sample = random.Random(SEED).sample(rows, min(SPOTCHECK_N, len(rows)))
    out = ["# Chat set spot-check",
           "",
           f"{len(sample)} random messages from `chat_test.csv`. For each, read the message and the source,",
           "and mark whether the label still fits the **message** (a customer could reasonably mean that",
           "system). Mark `y`, `n` (wrong label), or `?` (too vague to tell), with a short note if not `y`.",
           ""]
    for i, r in enumerate(sample, 1):
        excerpt = " ".join(r["source_text"].split()[:60])
        out += [f"## {i}. `{r['label']}` (ODI {r['odino']})",
                "",
                f"**Message:** {r['message']}",
                "",
                f"**Source (first 60 words):** {excerpt}…",
                "",
                "**Label fits?** ___  **Note:**",
                ""]
    SPOTCHECK_PATH.write_text("\n".join(out))


def load() -> list[dict]:
    """The saved chat set. Run `python -m frontdesk triage chatset` first."""
    if not CHAT_PATH.exists():
        raise SystemExit(f"{CHAT_PATH.relative_to(ROOT)} not found; run `python -m frontdesk triage chatset` first.")
    with open(CHAT_PATH, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))
