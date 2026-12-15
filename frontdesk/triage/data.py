"""NHTSA consumer complaints → cleaned, labeled train / val / test splits.

Pipeline (decisions in docs/classifier-decisions.md):
  1. Download the 5-year complaint files (2020-2024, 2025-2026) if missing.
  2. Group rows into complaints: one row per (complaint, component), so ODINO repeats.
  3. Keep vehicle and tire complaints (PROD_TYPE V/T); drop equipment and child seats.
  4. Label: NHTSA components → our 12 systems (labels.py). Unknown/other categories are ignored.
  5. Drop junk text ("See attached document", < MIN_WORDS words).
  6. Split by date received: train 2020-2023, val 2024, test 2025-2026.
     Single-system complaints → train/val/test. Multi-system ones → test_multi only.
  7. Tag who wrote it (CMPL_TYPE): "owner" = filed online by the owner (IVOQ); "staff" = NHTSA
     staff writing up a hotline call or letter ("The contact owns a ..."). Staff texts often
     contain NHTSA's own category names and dealer diagnoses, so only owner-written complaints
     are used for training (see baselines.py); val/test keep both and report them separately.
  8. Dedupe exact texts: conflicting labels are dropped; texts already in an earlier split are
     removed from later ones, so the model is never tested on a complaint it trained on.

Only the columns the classifier needs are kept: no names, cities, VINs, or dealer details.
"""

import csv
import io
import re
import urllib.request
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from frontdesk.triage.labels import systems_for

# retreiving dataset from NHTSA.gov
ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "nhtsa" / "raw"
OUT_DIR = ROOT / "data" / "nhtsa" / "processed"
URL = "https://static.nhtsa.gov/odi/ffdd/cmpl/COMPLAINTS_RECEIVED_{period}.zip"
PERIODS = ["2020-2024", "2025-2026"]

SPLIT_BY_YEAR = {2020: "train", 2021: "train", 2022: "train", 2023: "train", 2024: "val", 2025: "test", 2026: "test"}
SPLITS = ["train", "val", "test"]  # order matters for cross-split dedupe
KEEP_PROD_TYPES = {"V", "T"}
MIN_WORDS = 5
JUNK = re.compile(r"\W*see (the )?attached( \w+){0,4}\W*", re.I)  # whole text is just "see attached ..."

# 0-based column positions in the tab-delimited file (see the NHTSA field spec, CMPL.txt)
ODINO, MAKE, MODEL, YEAR, COMPDESC, LDATE, CDESCR, CMPL_TYPE, PROD_TYPE = 1, 3, 4, 5, 11, 16, 19, 20, 45
OWNER_TYPES = {"IVOQ"}  # complaint filed online by the owner; everything else is staff-written
FIELDS = ["odino", "received", "make", "model", "year", "source", "label", "text"]


@dataclass
class Complaint:
    odino: str
    received: str  # YYYY-MM-DD
    make: str
    model: str
    year: str
    prod_type: str
    source: str  # "owner" or "staff"
    text: str
    components: set[str] = field(default_factory=set)


def download(raw_dir: Path = RAW_DIR) -> list[Path]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for period in PERIODS:
        txt = raw_dir / f"COMPLAINTS_RECEIVED_{period}.txt"
        if not txt.exists():
            zpath = raw_dir / f"COMPLAINTS_RECEIVED_{period}.zip"
            if not zpath.exists():
                print(f"Downloading {period} complaints ...")
                urllib.request.urlretrieve(URL.format(period=period), zpath)
            with zipfile.ZipFile(zpath) as z:
                z.extract(txt.name, raw_dir)
        paths.append(txt)
    return paths


def read_complaints(lines) -> dict[str, Complaint]:
    """Group the file's rows (one per complaint x component) into complaints."""
    complaints: dict[str, Complaint] = {}
    for line in lines:
        f = line.rstrip("\r\n").split("\t")
        if len(f) <= PROD_TYPE:
            continue
        c = complaints.get(f[ODINO])
        if c is None:
            d = f[LDATE]
            c = complaints[f[ODINO]] = Complaint(
                odino=f[ODINO], received=f"{d[:4]}-{d[4:6]}-{d[6:8]}", make=f[MAKE], model=f[MODEL],
                year=f[YEAR], prod_type=f[PROD_TYPE].strip(),
                source="owner" if f[CMPL_TYPE].strip() in OWNER_TYPES else "staff", text=clean_text(f[CDESCR]),
            )
        c.components.add(f[COMPDESC])
    return complaints


def clean_text(text: str) -> str:
    return " ".join(text.split())


def is_junk(text: str) -> bool:
    return len(text.split()) < MIN_WORDS or bool(JUNK.fullmatch(text))


def dedupe_key(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower())


def build(complaints: dict[str, Complaint]) -> tuple[dict[str, list[dict]], Counter]:
    """Label, filter, split, and dedupe. Returns rows per split and counts of what was dropped."""
    dropped: Counter = Counter()
    splits: dict[str, list[dict]] = {s: [] for s in [*SPLITS, "test_multi"]}

    for c in complaints.values():
        if c.prod_type not in KEEP_PROD_TYPES:
            dropped["not a vehicle/tire complaint"] += 1
            continue
        systems = systems_for(c.components)
        if not systems:
            dropped["no usable label (unknown/other only)"] += 1
            continue
        if is_junk(c.text):
            dropped["junk or too-short text"] += 1
            continue
        split = SPLIT_BY_YEAR.get(int(c.received[:4]))
        if split is None:
            dropped["received outside 2020-2026"] += 1
            continue
        row = {"odino": c.odino, "received": c.received, "make": c.make, "model": c.model,
               "year": c.year, "source": c.source, "label": "|".join(sorted(systems)), "text": c.text}
        if len(systems) == 1:
            splits[split].append(row)
        elif split == "test":
            splits["test_multi"].append(row)
        else:
            dropped["multi-system (train/val; not used)"] += 1

    # Within each split: identical text with different labels is contradictory → drop all copies;
    # identical text with the same label → keep one.
    for name, rows in splits.items():
        labels_by_key: dict[str, set[str]] = {}
        for r in rows:
            labels_by_key.setdefault(dedupe_key(r["text"]), set()).add(r["label"])
        seen, kept = set(), []
        for r in rows:
            k = dedupe_key(r["text"])
            if len(labels_by_key[k]) > 1:
                dropped["duplicate text, conflicting labels"] += 1
            elif k in seen:
                dropped["duplicate text"] += 1
            else:
                seen.add(k)
                kept.append(r)
        splits[name] = kept

    # Across splits: a text already in an earlier split can't be evaluated on again.
    earlier: set[str] = set()
    for name in [*SPLITS, "test_multi"]:
        before = len(splits[name])
        splits[name] = [r for r in splits[name] if dedupe_key(r["text"]) not in earlier]
        dropped[f"text already in an earlier split ({name})"] += before - len(splits[name])
        if name in SPLITS:
            earlier |= {dedupe_key(r["text"]) for r in splits[name]}

    for rows in splits.values():
        rows.sort(key=lambda r: (r["received"], r["odino"]))
    return splits, +dropped


def write(splits: dict[str, list[dict]], out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        with open(out_dir / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)


def summarize(splits: dict[str, list[dict]], dropped: Counter) -> str:
    out = io.StringIO()
    out.write("Dropped:\n")
    for reason, n in dropped.most_common():
        out.write(f"  {n:8d}  {reason}\n")
    names = [*SPLITS, "test_multi"]
    out.write("\n" + f"{'':16}" + "".join(f"{n:>12}" for n in names) + "\n")
    counts = {n: Counter(r["label"] for r in splits[n]) for n in SPLITS}
    for system in sorted(set().union(*counts.values()), key=lambda s: -counts["train"][s]):
        out.write(f"{system:16}" + "".join(f"{counts[n][system]:>12}" for n in SPLITS) + "\n")
    out.write(f"{'TOTAL':16}" + "".join(f"{len(splits[n]):>12}" for n in names) + "\n")
    for source in ("owner", "staff"):
        out.write(f"{'  ' + source + '-written':16}"
                  + "".join(f"{sum(r['source'] == source for r in splits[n]):>12}" for n in names) + "\n")
    return out.getvalue()


def run() -> str:
    complaints: dict[str, Complaint] = {}
    for path in download():
        with open(path, encoding="utf-8") as fh:
            complaints.update(read_complaints(fh))
    splits, dropped = build(complaints)
    write(splits)
    summary = summarize(splits, dropped)
    (OUT_DIR / "summary.txt").write_text(summary)
    return summary


def load_split(name: str, out_dir: Path = OUT_DIR) -> list[dict]:
    """Rows of one processed split (train, val, test, test_multi). Run `triage data` first."""
    path = out_dir / f"{name}.csv"
    if not path.exists():
        raise SystemExit(f"{path} not found; run `python -m frontdesk triage data` first.")
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))
