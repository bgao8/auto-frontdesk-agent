"""Keyword-rule baseline: the non-ML alternative.

Each system has a hand-written list of words and phrases. A message scores one point per
phrase it contains (whole words, case-insensitive); the highest-scoring system wins.
Ties go to the system that's more common in training data; no hits at all → the most common
system. `coverage` reports how often any keyword matched, so the fallback's effect is visible.
"""

import re
from collections import Counter

KEYWORDS: dict[str, list[str]] = {
    "brakes": ["brake", "brakes", "braking", "abs", "rotor", "rotors", "brake pads", "caliper",
               "calipers", "parking brake", "brake pedal", "stopping distance"],
    "body_safety": ["airbag", "airbags", "air bag", "air bags", "seat belt", "seatbelt", "seat belts",
                    "seatbelts", "seat", "seats", "door", "doors", "latch", "hood", "frame", "rust",
                    "trunk", "liftgate", "tailgate"],
    "driver_assist": ["collision", "emergency braking", "automatic braking", "phantom braking", "lane",
                      "lane assist", "lane keep", "cruise control", "adaptive cruise", "backup camera",
                      "rear camera", "rearview camera", "blind spot", "stability control",
                      "traction control", "sudden acceleration", "unintended acceleration", "sensor"],
    "electrical": ["electrical", "battery", "alternator", "fuse", "wiring", "screen", "display",
                   "radio", "infotainment", "dashboard", "instrument cluster", "power windows",
                   "key fob", "warning lights"],
    "engine": ["engine", "motor", "stall", "stalled", "stalls", "stalling", "oil", "overheat",
               "overheating", "coolant", "misfire", "check engine", "timing chain", "turbo",
               "head gasket", "piston"],
    "fuel": ["fuel", "gas", "gasoline", "fuel pump", "injector", "injectors", "diesel", "fuel leak",
             "gas tank", "fuel tank", "hybrid", "evap", "fumes"],
    "lighting": ["headlight", "headlights", "taillight", "taillights", "tail light", "brake light",
                 "brake lights", "turn signal", "turn signals", "bulb", "high beam", "high beams",
                 "low beam", "fog light", "daytime running"],
    "powertrain": ["transmission", "shift", "shifts", "shifting", "gear", "gears", "clutch",
                   "drivetrain", "axle", "cvt", "differential", "transfer case", "downshift",
                   "jerks", "lurches"],
    "steering": ["steering", "steer", "power steering", "steering wheel", "tie rod", "rack and pinion",
                 "pulls to the", "hard to turn"],
    "suspension": ["suspension", "strut", "struts", "shock", "shocks", "control arm", "ball joint",
                   "coil spring", "sway bar", "bushing", "bushings", "clunk", "bouncy"],
    "tires_wheels": ["tire", "tires", "tyre", "tyres", "wheel", "wheels", "lug", "lug nut", "rim",
                     "rims", "blowout", "flat tire", "tread", "tire pressure", "tpms", "sidewall"],
    "visibility": ["wiper", "wipers", "windshield", "mirror", "mirrors", "defrost", "defroster",
                   "washer", "fog up", "fogging", "visibility", "sun visor"],
}

_PATTERNS = {
    system: re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(words, key=len, reverse=True)) + r")\b", re.I)
    for system, words in KEYWORDS.items()
}


class KeywordClassifier:
    def __init__(self) -> None:
        self.priority: list[str] = list(KEYWORDS)  # tie-break order, set by fit()
        self.coverage: float | None = None

    def fit(self, texts: list[str], labels: list[str]) -> "KeywordClassifier":
        """No learning: only records class frequency, for tie-breaks and the no-hit fallback."""
        counts = Counter(labels)
        self.priority = sorted(KEYWORDS, key=lambda s: -counts[s])
        return self

    def scores(self, text: str) -> dict[str, int]:
        return {s: len(p.findall(text)) for s, p in _PATTERNS.items()}

    def predict(self, texts: list[str]) -> list[str]:
        preds, hits = [], 0
        for text in texts:
            sc = self.scores(text)
            best = max(sc.values())
            hits += best > 0
            preds.append(next(s for s in self.priority if sc[s] == best))
        self.coverage = hits / len(texts) if texts else None
        return preds
