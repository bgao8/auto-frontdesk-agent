"""The classifier's label set: 12 vehicle systems, merged from NHTSA's component categories.

NHTSA tags each complaint with components like "SERVICE BRAKES, HYDRAULIC:FOUNDATION COMPONENTS".
We use only the top level (before the first ':'), and merge variants into one system.
Categories not listed here (UNKNOWN OR OTHER, EQUIPMENT, TRAILER HITCHES, ...) carry no
information about which system failed and are ignored.
"""

SYSTEMS = [
    "brakes",
    "body_safety",
    "driver_assist",
    "electrical",
    "engine",
    "fuel",
    "lighting",
    "powertrain",
    "steering",
    "suspension",
    "tires_wheels",
    "visibility",
]

NHTSA_TO_SYSTEM = {
    "SERVICE BRAKES": "brakes",
    "SERVICE BRAKES, HYDRAULIC": "brakes",
    "SERVICE BRAKES, AIR": "brakes",
    "SERVICE BRAKES, ELECTRIC": "brakes",
    "PARKING BRAKE": "brakes",
    "AIR BAGS": "body_safety",
    "SEAT BELTS": "body_safety",
    "SEATS": "body_safety",
    "STRUCTURE": "body_safety",
    "LATCHES/LOCKS/LINKAGES": "body_safety",
    "FORWARD COLLISION AVOIDANCE": "driver_assist",
    "LANE DEPARTURE": "driver_assist",
    "BACK OVER PREVENTION": "driver_assist",
    "ELECTRONIC STABILITY CONTROL (ESC)": "driver_assist",
    "ELECTRONIC STABILITY CONTROL": "driver_assist",
    "TRACTION CONTROL SYSTEM": "driver_assist",
    "VEHICLE SPEED CONTROL": "driver_assist",
    "ELECTRICAL SYSTEM": "electrical",
    "ENGINE": "engine",
    "ENGINE AND ENGINE COOLING": "engine",
    "FUEL/PROPULSION SYSTEM": "fuel",
    "FUEL SYSTEM, GASOLINE": "fuel",
    "FUEL SYSTEM, DIESEL": "fuel",
    "FUEL SYSTEM, OTHER": "fuel",
    "HYBRID PROPULSION SYSTEM": "fuel",
    "EXTERIOR LIGHTING": "lighting",
    "POWER TRAIN": "powertrain",
    "STEERING": "steering",
    "SUSPENSION": "suspension",
    "TIRES": "tires_wheels",
    "WHEELS": "tires_wheels",
    "VISIBILITY": "visibility",
    "VISIBILITY/WIPER": "visibility",
}

assert set(NHTSA_TO_SYSTEM.values()) == set(SYSTEMS)


def systems_for(components: set[str]) -> set[str]:
    """Map a complaint's NHTSA component strings to our systems; unmapped categories are ignored."""
    tops = {c.split(":")[0].strip().upper() for c in components}
    return {NHTSA_TO_SYSTEM[t] for t in tops if t in NHTSA_TO_SYSTEM}
