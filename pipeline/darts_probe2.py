"""Einmaliger Test: Wikipedia-Quelltext der Darts-Turniere holen (für den Parser). Kostet keine API-Abfragen."""
import os
import requests
from .common import UA, DATA_DIR, log

PAGES = ["2027 PDC World Darts Championship", "2026 PDC World Darts Championship", "2026 Grand Slam of Darts",
         "2026 Players Championship Finals", "2026 World Matchplay", "2026 World Grand Prix (darts)",
         "2026 European Darts Championship", "2026 UK Open", "2026 World Masters (PDC)"]


def main():
    d = os.path.join(DATA_DIR, "wiki_probe")
    os.makedirs(d, exist_ok=True)
    for p in PAGES:
        try:
            r = requests.get("https://en.wikipedia.org/w/index.php", params={"title": p, "action": "raw"},
                             headers=UA, timeout=30)
            log(f"Wiki {p}: {r.status_code} {len(r.text)}")
            if r.ok:
                open(os.path.join(d, p.replace(" ", "_").replace("(", "").replace(")", "") + ".txt"), "w").write(r.text)
        except Exception as e:  # noqa: BLE001
            log(f"Wiki {p}: {e}")
