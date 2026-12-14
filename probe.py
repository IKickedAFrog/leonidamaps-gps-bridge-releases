"""GPS compatibility checks use only synthetic snapshot bytes, isolated from the live feed."""
import hashlib
import json
import re

SEED = re.compile(r"[0-9a-f]{32}")


def response(seed, normalize):
    if type(seed) is not str or not SEED.fullmatch(seed):
        raise ValueError("Expected a 128-bit seed")
    random = bytes.fromhex(seed)
    x, y, z = (int.from_bytes(random[i:i+2], "big") - 32768 for i in (0, 2, 4))
    speed = random[6]
    manual = [x + random[7] + 1, y]
    mission = [x, y - random[8] - 1]
    source = dict(v=1, xyz=[x,y,z], heading=random[9], waypointObservation=1)
    observed = []
    # Both arrival orders, a paused frame, independent clears, an invalid fix and a waiting frame.
    order = [0, 2, 1, 3, 4, 5, 6] if random[10] % 2 else [0, 1, 2, 3, 4, 5, 6]
    for index, case in enumerate(order):
        status = ("tracking", "tracking", "tracking", "paused", "tracking", "tracking", "waiting")[case]
        frame = dict(source, seq=random[11] + index, status=status,
                     waypoint=manual if case in (1,3) else None,
                     missionWaypoint=mission if case in (2,3,4,6) else None,
                     vehicleSpeedMps=speed)
        if case == 5:
            frame["heading"] = 361 + random[12]
        sample = normalize(json.dumps(frame).encode("ascii"), 1)
        observed.append(None if sample is None else [sample[key] for key in (
            "seq", "status", "xyz", "waypoint", "missionWaypoint", "vehicleSpeedMps")])
    payload = json.dumps(observed, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def batch(source, destination, normalize):
    # Frozen Windows GUI executables have no stdout. Explicit files also work on Linux.
    with source.open("rb") as stream:
        raw = stream.read(100001)
    if len(raw) > 100000:
        raise ValueError("Batch too large")
    seeds = json.loads(raw)
    if not isinstance(seeds, list) or not 1 <= len(seeds) <= 2048:
        raise ValueError("Expected 1 to 2048 seeds")
    answers = [response(seed, normalize) for seed in seeds]
    with destination.open("x", encoding="ascii") as stream:
        json.dump(answers, stream)
