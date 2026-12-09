"""Der tägliche Tagesschein des Modells – von der Pipeline selbst geführt und ausgewertet.

Eigene virtuelle Kasse (Start 100 €), fester Einsatz 10 €, höchstens 10 Einzelwetten, je Spiel möglichst eine;
übrig gebliebenes Geld unter einem Einsatz wird zum Rest-Kombi (Gesamtquote ab 4,0, ein Anbieter, je Spiel ein Bein).
Dieselben Regeln wie der Wettzettel auf der Seite. Der Schein wird mittags gebaut und ist ab 12:30 Uhr fest
(dann wird gesetzt); bis dahin darf ein neuer Lauf ihn mit frischeren Quoten neu bauen.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .common import load_json, log, parse_time, save_json

BERLIN, ET = ZoneInfo("Europe/Berlin"), ZoneInfo("America/New_York")
START, EUR, MAX_BETS = 100.0, 10.0, 5            # höchstens 5 Wetten: nur die stärksten
START_DAY = "2026-12-09"                 # Neustart der virtuellen Kasse (US-Datum)
# Nur ⚡-Wetten: Preis eines deutschen Buchmachers ≥ 2 % über der fairen Pinnacle-Quote. Spielerwetten und reine
# Modell-✓ sind raus – im Rücktest sagte die Buchmacher-Quote den Ausgang besser voraus als Simulation/Modell.
ONLY_FLASH = True
KOMBI_MIN, KOMBI_LEGS = 4.0, 4
FREEZE = (12, 30)                       # ab dieser Uhrzeit (deutsche Zeit) ist der Schein des Tages fest
IDX = {"pts": 2, "reb": 3, "ast": 4, "fg3m": 5}
FILE = "schein.json"


def _app_txt(p):
    from .notify import app_txt
    return app_txt(p)


def candidates(nba, prop_games, now):
    """Alle Tipps des Wettzettels: Spiel-✓ (✓⚡ zusammengefasst), ⚡, Spieler-✓ – nur Spiele, die noch nicht begonnen haben."""
    out = []
    for g in nba:
        if parse_time(g["commence"]) <= now:
            continue
        label = f"{g['abbrA']} @ {g['abbrH']}"
        base = {"type": "game", "gameId": g["id"], "game": label, "commence": g["commence"]}
        b, fl = g.get("best") or {}, g.get("flash")
        both = b.get("value") and fl and fl["pick"] == b["pick"]
        if b.get("value") and (both or not ONLY_FLASH):
            x = {**base, "kind": "✓⚡" if both else "✓", "market": b["market"], "side": b["side"], "line": b.get("line"),
                 "pick": b["pick"], "odds": b["odds"], "book": b["bookName"], "ev": b["ev"], "p": b["p"], "est": False, "safe": None}
            if both:
                x["p"] = max(b["p"], fl["pPin"])
                if fl["odds"] > x["odds"]:
                    x["odds"], x["book"] = fl["odds"], fl["bookName"]
            out.append(x)
        if fl and not both:
            out.append({**base, "kind": "⚡", "market": fl["market"], "side": fl["side"], "line": fl.get("line"),
                        "pick": fl["pick"], "odds": fl["odds"], "book": fl["bookName"], "ev": fl["evPin"], "p": fl["pPin"],
                        "est": False, "safe": None})
    for g in ([] if ONLY_FLASH else prop_games or []):
        if parse_time(g["commence"]) <= now:
            continue
        for p in g["props"]:
            if not p.get("value"):
                continue
            out.append({"type": "prop", "gameId": g["id"], "game": g["label"], "commence": g["commence"], "kind": "🏀",
                        "team": p["team"], "key": p["key"], "player": p["player"], "stat": p["stat"], "statName": p["statName"],
                        "line": p["line"], "side": p["side"], "pick": f"{p['player']} {_app_txt(p)}", "odds": p["odds"],
                        "book": p["bookName"], "ev": p["ev"], "p": p["p"], "safe": p.get("safe"),
                        "est": not (p.get("twoSided") or p.get("anchored")),
                        "pid": f"{g['id']}|{p['key']}|{p['stat']}|{p['line']}|{p['side']}"})
    return out


def _score(x):
    return x["ev"] * (0.6 if x.get("safe") is False else 1) * (0.7 if x.get("est") else 1)


def _gain(e):
    r = e.get("result")
    if r == "win":
        return e["stake"] * (e.get("effOdds") or e["odds"]) - e["stake"]
    return -e["stake"] if r == "loss" else 0.0


def bankroll(S):
    """Kasse = Start + abgerechnete Gewinne; frei = Kasse − offene Einsätze."""
    done = sum(_gain(e) for d in S["days"].values() for e in d["bets"] if e.get("result"))
    open_ = sum(e["stake"] for d in S["days"].values() for e in d["bets"] if not e.get("result"))
    return S["start"] + done, S["start"] + done - open_


def build(nba, prop_games, now):
    S = load_json(FILE, {"start": START, "eur": EUR, "since": None, "days": {}})
    day = now.astimezone(ET).date().isoformat()                 # US-Spieltag = kommende Nacht
    if day < START_DAY:
        log(f"Tagesschein: virtuelle Kasse startet erst am {START_DAY}")
        return None
    local = now.astimezone(BERLIN)
    old = S["days"].get(day)
    if old and (old.get("frozen") or (local.hour, local.minute) >= FREEZE):
        old["frozen"] = True
        save_json(FILE, S)
        log(f"Tagesschein {day}: schon fest ({len(old['bets'])} Wetten)")
        return old
    if old:
        S["days"].pop(day)                                       # vor 12:30 Uhr: mit frischen Quoten neu bauen
    kasse, frei = bankroll(S)
    eur = S["eur"]
    cands = candidates(nba, prop_games, now)
    n = max(0, min(MAX_BETS, int((frei + 1e-9) // eur)))
    order = sorted(range(len(cands)), key=lambda i: -_score(cands[i]))
    pick, per = [], {}
    for cap in (1, 2):
        for i in order:
            if len(pick) >= n or i in pick or per.get(cands[i]["game"], 0) >= cap:
                continue
            pick.append(i)
            per[cands[i]["game"]] = per.get(cands[i]["game"], 0) + 1
    bets = [{**cands[i], "stake": eur, "result": None, "nr": k + 1} for k, i in enumerate(pick)]
    rest = int((frei - len(pick) * eur) * 10) / 10
    if 1 <= rest < eur:
        best = None
        for pool in ([i for i in order if i not in pick], order):
            for book in {c["book"] for c in cands}:
                legs, games = [], set()
                for i in pool:
                    c = cands[i]
                    if c["book"] != book or c["game"] in games or c["ev"] <= 0:
                        continue
                    legs.append(c)
                    games.add(c["game"])
                    q = 1.0
                    for l in legs:
                        q *= l["odds"]
                    if (len(legs) >= 2 and q >= KOMBI_MIN) or len(legs) >= KOMBI_LEGS:
                        break
                q = p = 1.0
                for l in legs:
                    q, p = q * l["odds"], p * l["p"]
                if len(legs) >= 2 and q >= KOMBI_MIN and (best is None or p * q - 1 > best["ev"]):
                    best = {"type": "kombi", "kind": "🧩", "book": book, "odds": round(q, 3), "p": round(p, 4), "ev": round(p * q - 1, 4),
                            "legs": [{**l, "result": None} for l in legs], "stake": rest, "result": None,
                            "game": ", ".join(l["game"] for l in legs), "commence": max(l["commence"] for l in legs),
                            "pick": "Kombi: " + " + ".join(l["pick"] for l in legs)}
            if best:
                break
        if best:
            best["nr"] = len(bets) + 1
            bets.append(best)
    S["since"] = S.get("since") or day
    S["days"][day] = {"built": now.isoformat(timespec="minutes"), "kasse": round(kasse, 2), "frei": round(frei, 2),
                      "candidates": len(cands), "bets": bets, "frozen": False}
    save_json(FILE, S)
    log(f"Tagesschein {day}: {len(bets)} Wetten ({sum(e['stake'] for e in bets):.2f} €) aus {len(cands)} Tipps · Kasse {kasse:.2f} €")
    return S["days"][day]


def _settle_one(e, picks, pstats, now):
    if e.get("result"):
        return e["result"]
    if e["type"] == "kombi":
        rs = [_settle_one(l, picks, pstats, now) for l in e["legs"]]
        for l, r in zip(e["legs"], rs):
            l["result"] = r
        if "loss" in rs:
            return "loss"
        if None in rs:
            return None
        live = [l for l, r in zip(e["legs"], rs) if r == "win"]
        if not live:
            return "push"
        q = 1.0
        for l in live:
            q *= l["odds"]
        e["effOdds"] = round(e["odds"] * q / _prod([l["odds"] for l in e["legs"]]), 3)
        return "win"
    if now < parse_time(e["commence"]) + timedelta(hours=2, minutes=30):
        return None
    if e["type"] == "game":
        r = picks.get(e["gameId"]) or {}
        if not r.get("score"):
            return None
        h, a = (int(x) for x in r["score"].split(":"))
        if e["market"] == "Sieg":
            d = h - a if e["side"] == "home" else a - h
        elif e["market"] == "Handicap":
            d = (h - a if e["side"] == "home" else a - h) + float(e["line"])
        else:
            d = (1 if e["side"] == "over" else -1) * (h + a - float(e["line"]))
        e["value"] = r["score"]
        return "win" if d > 0 else "loss" if d < 0 else "push"
    d = parse_time(e["commence"]).astimezone(ET).date()
    rows = [g for g in pstats["players"].get(f"{e['team']}|{e['key']}", {}).get("games", []) if date.fromisoformat(g[0]) == d]
    if not rows:
        return "push" if now > parse_time(e["commence"]) + timedelta(days=2) else None   # nicht gespielt → Einsatz zurück
    v = rows[-1][IDX[e["stat"]]]
    e["value"] = v
    if v == e["line"]:
        return "push"
    return "win" if (v > e["line"]) == (e["side"] == "over") else "loss"


def _prod(xs):
    q = 1.0
    for x in xs:
        q *= x
    return q


def settle(picks, pstats, now):
    """Offene Wetten aller Scheine abrechnen; liefert die Tage, die dadurch fertig geworden sind."""
    S = load_json(FILE, None)
    if not S:
        return []
    finished = []
    for day, D in sorted(S["days"].items()):
        was_open = any(not e.get("result") for e in D["bets"])
        for e in D["bets"]:
            if not e.get("result"):
                e["result"] = _settle_one(e, picks, pstats, now)
        if was_open and D["bets"] and all(e.get("result") for e in D["bets"]):
            D["gain"] = round(sum(_gain(e) for e in D["bets"]), 2)
            D["done"] = now.isoformat(timespec="minutes")
            finished.append((day, D))
    kasse, frei = bankroll(S)
    S["kasse"], S["frei"] = round(kasse, 2), round(frei, 2)
    save_json(FILE, S)
    for day, D in finished:
        log(f"Tagesschein {day} abgerechnet: {D['gain']:+.2f} € · Kasse jetzt {kasse:.2f} €")
    return [(day, D, kasse) for day, D in finished]


def notify_built(D):
    from .notify import send
    if not D or D.get("frozen") or not D["bets"]:
        return
    lines = [f"{e['nr']}. {e['kind']} {e['pick']} @ {e['odds']:.2f} {e['book']} · {e['stake']:.2f} €" for e in D["bets"]]
    lines.append(f"Kasse {D['kasse']:.2f} € · frei {D['frei']:.2f} € · wird automatisch ausgewertet")
    send("Tagesschein des Modells", lines, tags=("basketball", "receipt"), priority=3)


def notify_settled(finished):
    from .notify import send
    for day, D, kasse in finished:
        w = sum(1 for e in D["bets"] if e["result"] == "win")
        l = sum(1 for e in D["bets"] if e["result"] == "loss")
        d = datetime.fromisoformat(day).strftime("%d.%m.")
        send(f"Tagesschein {d}: {D['gain']:+.2f} €".replace(".", ","),
             [f"{w} gewonnen · {l} verloren · Kasse jetzt {kasse:.2f} €".replace(".", ",")] +
             [f"{'✅' if e['result'] == 'win' else '❌' if e['result'] == 'loss' else '↺'} {e['pick']} @ {e['odds']:.2f}"
              + (f" ({e['value']})" if e.get("value") is not None else "") for e in D["bets"]],
             tags=("basketball", "moneybag"), priority=3)
