"""What the browser's end screen draws, read back from the show's own log so that what is shown is what was logged
(invariant 6). `learnt` is the `show_end` field as written; `bits` adds the mode and the operator's rating per bit,
which the browser never learns during the show."""


def end_summary(rows: list[dict]) -> dict:
    if not rows:
        return {}  # the show died before it wrote a log: nothing to draw
    out: dict = {}
    end = next((r for r in rows if r["event"] == "show_end"), None)
    if end is not None and "learnt" in end:
        out["learnt"] = end["learnt"]
    played = {r["bit"] for r in rows if r["event"] == "bit_end"}
    modes = {r["bit"]: r["action"] for r in rows if r["event"] == "bit_decision"}
    labels: dict[int, dict] = {}
    for r in rows:
        if r["event"] == "bit_label":  # the last button row wins, as in director.bit_reward
            old = labels.get(r["bit"])
            if old is None or r["source"] == "button" or old["source"] != "button":
                labels[r["bit"]] = r
    out["bits"] = [{"bit": b, "mode": modes[b], "level": labels[b]["level"] if b in labels else None,
                    "key": labels[b]["key"] if b in labels else None}
                   for b in sorted(played) if b in modes]
    return out
