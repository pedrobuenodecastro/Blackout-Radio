"""Stands in for the Apple helper in tests. Guesses the text from loudness, answers like the model would."""
import json, sys, wave
import numpy as np
MODE = sys.argv[1] if len(sys.argv) > 1 else "normal"
for line in sys.stdin:
    r = json.loads(line); o = {"id": r["id"]}
    if r["op"] == "status":
        o.update(model="available", fr=True, en=True)
    elif r["op"] == "transcribe":
        w = wave.open(r["path"]); x = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        assert w.getframerate() == 16000
        talk = {"chat": "bonjour il fait beau on va jouer au hockey demain", "normal": "la panne du réseau se poursuit dans la région les paiements ne marchent pas",
                "plain": "the council spoke about the new library and its opening hours today", "refuse": "the council spoke about the library today"}[MODE]
        o["lines"] = [{"t": 0.0, "text": talk}] if np.abs(x).max() > 1500 else []
    elif r["op"] == "ask":
        if MODE == "refuse": o["answer"] = "I'm sorry, I can't help with that."
        elif "WHAT" in r["prompt"]: o["answer"] = "WHAT: boil water\nWHERE: the example district\nACTION: boil water for one minute"
        elif "IMPORTANT" in r["prompt"]: o["answer"] = "IMPORTANT: " + ("no" if MODE in ("chat", "plain") else "yes") + "\nSUMMARY: Network outage continues."
        else: o["answer"] = "Network outage continues in the region."
    print(json.dumps(o), flush=True)
