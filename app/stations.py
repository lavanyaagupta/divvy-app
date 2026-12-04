"""Rules for deciding what counts as a real docking station and how full it is."""

NON_STATION_WORDS = ("public rack", "corral", "overflow")


def is_real_station(name, capacity) -> bool:
    """Public racks, corrals and overflow areas report zero bikes by design, so they are excluded."""
    if not capacity or capacity <= 0:
        return False
    lowered = (name or "").lower()
    return not any(word in lowered for word in NON_STATION_WORDS)


def classify(bikes, installed, renting, low_threshold) -> str:
    if installed is False or renting is False:
        return "offline"
    if bikes is None:
        return "offline"
    if bikes == 0:
        return "empty"
    if bikes <= low_threshold:
        return "low"
    return "ok"


def summarize(rows) -> dict:
    counts = {"empty": 0, "low": 0, "ok": 0, "offline": 0}
    for row in rows:
        counts[row["state"]] += 1
    return counts
