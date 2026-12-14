"""Darts-WM (PDC World Championship 2026/27): Daten holen → simulieren → mit Quoten vergleichen → Tagesschein.

Quellen
- Quoten: OddsPapi (bet365.de = wettbarer deutscher Anbieter, Pinnacle oder Betfair-Börse = fairer Maßstab), 1–3 Abfragen am Tag.
- Spielstärke: Match-Averages aus Wikipedia (WM 2027 laufend, dazu die TV-Turniere 2026). Kostet nichts.
- Ergebnisse zum Auswerten: dieselbe Wikipedia-Seite der WM (Satzstand je Match).

Märkte, die OddsPapi für die WM liefert: Sieger, Meiste 180er (1/X/2), Satz-Handicap (als „Leg Handicap“ geführt),
Gesamt (Sätze/Legs). Über/Unter 180er bietet keine der erreichbaren Schnittstellen an – dafür rechnet das Modell
faire Quoten aus, die man selbst mit dem Angebot vergleichen kann.
"""
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .common import UA, load_json, log, norm, now_utc, parse_time, save_json
from . import darts_sim as D

BERLIN, LONDON = ZoneInfo("Europe/Berlin"), ZoneInfo("Europe/London")
TOURNAMENT, SPORT = 616, 19                    # OddsPapi: PDC World Championship, Darts
BOOK = "bet365.de"
SHARPS = {"pinnacle": "Pinnacle", "betfair-ex": "Betfair-Börse"}   # fairer Maßstab: der erste, der Quoten hat
WIKI_NOW = "2027 PDC World Darts Championship"
# Ältere TV-Turniere (Gewicht nach Aktualität). World Grand Prix fehlt absichtlich: dort gilt „double in“ → niedrigere Averages.
WIKI_HIST = {"2026 Grand Slam of Darts": 1.0, "2026 Players Championship Finals": 1.0,
             "2026 European Darts Championship": 0.9, "2026 World Series of Darts Finals": 0.8,
             "2026 World Matchplay": 0.8, "2026 UK Open": 0.6, "2026 World Masters (PDC)": 0.6,
             "2026 PDC World Darts Championship": 0.6}
W_NOW = 1.2                                    # laufende WM zählt am meisten (gleiche Bühne)
PRIOR_AVG, PRIOR_LEGS = 88.5, 40.0             # Spieler ohne/mit wenig Daten → Richtung 88,5 ziehen
LEGS_BRACKET = 15.0                            # Legs je Match, wenn die Seite keinen Leg-Stand nennt
FLASH_MIN, VALUE_MIN, VALUE_MIN_LINES = 0.02, 0.05, 0.08     # ✓ bei Handicap/Gesamt erst ab 8 %
START, EUR, MAX_BETS, FREEZE = 100.0, 10.0, 5, (12, 30)
BUDGET_ALL, BUDGET_SHARP = 226, 220            # OddsPapi-Monatszähler: NBA hat Vorrang

# OddsPapi-Märkte (Darts): Gesamt 196,198,1910,… = Linie 3,5 · 4,0 · 4,5 …; Handicap 1950,1952,… = −6,0 · −5,5 …
# Die Linie des Handicaps gilt für Teilnehmer 1; zweiter Ausgang = ID + 1.
TOTALS = {int(f"19{6 + 2 * i}"): 3.5 + 0.5 * i for i in range(22)}
SPREADS = {int(f"19{50 + 2 * j}"): -6.0 + 0.5 * j for j in range(25)}


# ---------------------------------------------------------------- Hilfen

def _sets_to_win_by_date(start):
    """Sätze zum Sieg nach Spieltag (britische Zeit): R1/R2 bis 23.12. → 3, R3/R4 ab 27.12. → 4, VF 1.1. → 5, HF 2.1. → 6, Finale → 7."""
    d = start.astimezone(LONDON).date()
    if d.month == 12:
        return 3 if d.day <= 26 else 4
    return {1: 5, 2: 6}.get(d.day, 7)


ROUND_SETS = {"1": 3, "2": 3, "3": 4, "4": 4, "QF": 5, "SF": 6, "F": 7}


def devig(prices):
    """Marge entfernen (Power-Methode, 2 oder 3 Ausgänge) → faire Wahrscheinlichkeiten."""
    inv = [1 / p for p in prices]
    lo, hi = 1.0, 6.0
    for _ in range(60):
        k = (lo + hi) / 2
        if sum(x ** k for x in inv) > 1:
            lo = k
        else:
            hi = k
    k = (lo + hi) / 2
    ps = [x ** k for x in inv]
    s = sum(ps)
    return [p / s for p in ps]


def _logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _clean(cell):
    """Wikitext-Zelle → sichtbarer Text."""
    c = re.sub(r"\{\{(?:flagathlete|flagicon)[^}]*\}\}", "", cell)
    c = re.sub(r"\{\{n/a\}\}|\{\{[^}]*\}\}", "", c)
    c = re.sub(r"\[\[[^|\]]*\|([^\]]*)\]\]", r"\1", c)
    c = c.replace("[[", "").replace("]]", "").replace("'''", "").replace("''", "")
    c = re.sub(r"<[^>]+>", "", c)
    c = re.sub(r"^\s*(?:rowspan|colspan|style)\s*=[^|]*\|", "", c)
    return " ".join(c.split())


def _name_avg(cell):
    t = _clean(cell)
    m = re.match(r"^(.*?)\s*(\d{2,3}\.\d{1,2})?\s*(?:\(\d+\))?$", t)
    name = (m.group(1) if m else t).strip()
    name = re.sub(r"\s*\(\d+\)$", "", name).strip()
    avg = float(m.group(2)) if m and m.group(2) else None
    return name, avg


def wiki(title):
    try:
        r = requests.get("https://en.wikipedia.org/w/index.php", params={"title": title, "action": "raw"},
                         headers=UA, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.text
    except Exception as e:  # noqa: BLE001
        log(f"Wikipedia {title}: {e}")
        return None


def parse_rows(text):
    """Match-Zeilen der WM-Tabellen: Spieler, Averages, Satzstand, Leg-Stände je Satz, Runde (falls genannt)."""
    out = []
    rnd = None
    for line in text.split("\n"):
        if not line.startswith("|") or line.startswith(("|-", "|+", "|}")):
            continue
        cells = [c for c in line[1:].split("||")]
        if len(cells) < 4 or not re.match(r"^\s*'''\d+'''\s*$|^\s*\d+\s*$", cells[0]):
            continue
        # Runde steht (oft mit rowspan) in der zweiten Zelle
        r = _clean(cells[1])
        if r in ROUND_SETS or r in ("Quarter-finals", "Semi-finals", "Final"):
            rnd = {"Quarter-finals": "QF", "Semi-finals": "SF", "Final": "F"}.get(r, r)
            cells = [cells[0]] + cells[2:]
        idx = next((i for i, c in enumerate(cells) if "dart score" in c), None)
        if idx is None:                                     # Spiel noch offen: Spalte „Score“ leer
            names = [c for c in cells[1:] if _clean(c) and not re.match(r"^[\d\s]*$|^colspan", _clean(c))]
            if len(names) >= 2:
                (n1, _), (n2, _) = _name_avg(names[0]), _name_avg(names[1])
                out.append({"no": int(re.sub(r"\D", "", cells[0])), "round": rnd, "p1": n1, "p2": n2, "done": False})
            continue
        if idx < 2 or idx + 1 >= len(cells):
            continue
        n1, a1 = _name_avg(cells[idx - 1])
        n2, a2 = _name_avg(cells[idx + 1])
        sc = re.findall(r"dart score\|(\d+)\|(\d+)", cells[idx])
        if not sc or not n1 or not n2:
            continue
        s1, s2 = int(sc[0][0]), int(sc[0][1])
        sets = [tuple(int(x) for x in re.findall(r"dart score\|(\d+)\|(\d+)", c)[0])
                for c in cells[idx + 2:] if "dart score" in c]
        out.append({"no": int(re.sub(r"\D", "", cells[0])), "round": rnd, "p1": n1, "p2": n2, "a1": a1, "a2": a2,
                    "s1": s1, "s2": s2, "sets": sets, "done": True,
                    "legs1": sum(a for a, _ in sets) or None, "legs2": sum(b for _, b in sets) or None})
    return out


def parse_flags(text):
    """Averages aus Turnierbäumen/Tabellen anderer Turniere: {{PDCFlag|Name|avg=97.12}}."""
    seen, out = set(), []
    for m in re.finditer(r"\{\{PDCFlagR?\|([^|}]+)\|[^}]*?avg=(\d{2,3}(?:\.\d+)?)", text):
        key = (m.group(1).strip(), m.group(2))
        if key in seen:
            continue
        seen.add(key)
        out.append((key[0], float(key[1])))
    return out


# ---------------------------------------------------------------- Spielstärke

def update_stats(now):
    """Averages je Spieler sammeln. Alte Turniere werden einmal pro Woche neu geholt, die laufende WM bei jedem Lauf."""
    C = load_json("darts_stats.json", {"hist": {}, "histFetched": None})
    fetched = C.get("histFetched")
    if not fetched or now - parse_time(fetched) > timedelta(days=7) or not C.get("hist"):
        hist = {}
        for title, w in WIKI_HIST.items():
            t = wiki(title)
            if not t:
                continue
            if "World Darts Championship" in title:
                rows = [(r["p1"], r["a1"], (r["legs1"] or 0) + (r["legs2"] or 0)) for r in parse_rows(t) if r.get("done")] + \
                       [(r["p2"], r["a2"], (r["legs1"] or 0) + (r["legs2"] or 0)) for r in parse_rows(t) if r.get("done")]
                ent = [(n, a, L or LEGS_BRACKET) for n, a, L in rows if a]
            else:
                ent = [(n, a, LEGS_BRACKET) for n, a in parse_flags(t)]
            hist[title] = {"w": w, "rows": ent}
        if hist:
            C["hist"], C["histFetched"] = hist, now.isoformat()
        log(f"Darts-Statistik: {sum(len(v['rows']) for v in C['hist'].values())} Match-Averages aus "
            f"{len(C['hist'])} Turnieren (Wikipedia)")
    text = wiki(WIKI_NOW)
    rows = parse_rows(text) if text else C.get("nowRows", [])
    if text:
        C["nowRows"] = rows
    save_json("darts_stats.json", C)
    P = {}
    entries = [(n, a, L, v["w"]) for v in C["hist"].values() for n, a, L in v["rows"]]
    entries += [(r[k], r[a], (r["legs1"] or 0) + (r["legs2"] or 0) or LEGS_BRACKET, W_NOW)
                for r in rows if r.get("done") for k, a in (("p1", "a1"), ("p2", "a2")) if r.get(a)]
    for n, a, L, w in entries:
        if not (60 <= a <= 125):
            continue
        p = P.setdefault(norm(n), {"name": n, "sw": 0.0, "swa": 0.0, "m": 0})
        p["sw"] += w * L
        p["swa"] += w * L * a
        p["m"] += 1
    for p in P.values():
        p["raw"] = p["swa"] / p["sw"]
        p["avg"] = (p["swa"] + PRIOR_AVG * PRIOR_LEGS) / (p["sw"] + PRIOR_LEGS)
    return P, rows


def find_player(P, name):
    """OddsPapi-Name („Nachname, Vorname“) → Statistik-Eintrag (Name, Akzente, Initiale)."""
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first.strip()} {last.strip()}"
    n = norm(name)
    if n in P:
        return P[n]
    parts = n.split()
    if not parts:
        return None
    last = parts[-1]
    cand = [p for k, p in P.items() if k.split() and k.split()[-1] == last]
    if len(cand) > 1:
        cand = [p for p in cand if norm(p["name"])[0] == n[0]]
    if len(cand) == 1:
        return cand[0]
    cand = [p for k, p in P.items() if set(parts) <= set(k.split()) or set(k.split()) <= set(parts)]
    return cand[0] if len(cand) == 1 else None


def same_player(a, b):
    """Gleicher Spieler? Name ohne Akzente gleich, sonst gleicher Nachname und gleiche Initiale."""
    x, y = norm(display(a)).split(), norm(display(b)).split()
    if not x or not y:
        return False
    return x == y or (x[-1] == y[-1] and x[0][0] == y[0][0])


def display(name):
    if "," in name:
        last, first = name.split(",", 1)
        return f"{first.strip()} {last.strip()}"
    return name


# ---------------------------------------------------------------- Quoten (OddsPapi)

def _usage():
    from .oddspapi import _usage as u
    return u()["requests"]


def fetch_odds(now):
    """Heutige WM-Matches mit bet365.de-Preisen und fairem Maßstab (Pinnacle/Betfair). Kostet 1–3 OddsPapi-Abfragen."""
    from . import oddspapi as OP
    if not OP._key():
        log("Darts: kein ODDSPAPI_KEY – keine Quoten")
        return []
    if _usage() >= BUDGET_ALL:
        log(f"Darts: OddsPapi-Kontingent für NBA reserviert ({_usage()} Abfragen) – Darts ohne Quoten")
        return []
    books = {}
    try:
        data = OP._get("odds-by-tournaments", tournamentIds=TOURNAMENT, bookmaker=BOOK, oddsFormat="decimal")
        books[BOOK] = data if isinstance(data, list) else data.get("data", [])
    except Exception as e:  # noqa: BLE001
        log(f"Darts: OddsPapi {BOOK} fehlgeschlagen: {e}")
        return []
    # Fairer Maßstab: zuerst der Anbieter, der zuletzt geklappt hat; höchstens zwei Versuche (404 = keine Quoten)
    state = load_json("darts_state.json", {})
    order = sorted(SHARPS, key=lambda k: k != state.get("sharp"))
    sharp = None
    today_s = now.astimezone(BERLIN).date().isoformat()
    fail = state.get("failDay")
    if fail and (now.astimezone(BERLIN).date() - datetime.fromisoformat(fail).date()).days < 2:
        order = []                                         # vorgestern/gestern gab es keinen Maßstab → Abfragen sparen
        log("Darts: kein fairer Maßstab (zuletzt ohne WM-Quoten) – nächster Versuch übermorgen")
    for slug in order[:2]:
        if _usage() >= BUDGET_SHARP:
            log("Darts: fairer Maßstab übersprungen (Kontingent)")
            break
        try:
            data = OP._get("odds-by-tournaments", tournamentIds=TOURNAMENT, bookmaker=slug, oddsFormat="decimal")
            items = data if isinstance(data, list) else data.get("data", [])
            if items:
                books[slug], sharp = items, slug
                break
        except Exception as e:  # noqa: BLE001
            log(f"Darts: {SHARPS[slug]} ohne WM-Quoten ({str(e)[:40]})")
    if sharp:
        state["sharp"], state["failDay"] = sharp, None
    elif order:
        state["failDay"] = today_s
    save_json("darts_state.json", state)
    today = now.astimezone(BERLIN).date()
    fx = {}
    for slug, items in books.items():
        for f in items:
            try:
                st = parse_time(f["startTime"])
            except Exception:  # noqa: BLE001
                continue
            if st <= now or st.astimezone(BERLIN).date() != today:
                continue
            e = fx.setdefault(f["fixtureId"], {"id": f["fixtureId"], "start": f["startTime"], "pid1": str(f["participant1Id"]),
                                               "pid2": str(f["participant2Id"]), "books": {}})
            bo = (f.get("bookmakerOdds") or {}).get(slug)
            if bo and not bo.get("suspended") and bo.get("bookmakerIsActive", True) is not False:
                e["books"][slug] = bo.get("markets") or {}
                if slug == BOOK:
                    e["link"] = bo.get("fixturePath")
    names = load_json("darts_names.json", {})
    missing = {x for e in fx.values() for x in (e["pid1"], e["pid2"])} - set(names)
    if missing:
        try:
            frm, to = now - timedelta(hours=12), now + timedelta(days=9)
            data = OP._get("fixtures", sportId=SPORT, tournamentId=TOURNAMENT,
                           **{"from": frm.strftime("%Y-%m-%dT%H:%M:%SZ"), "to": to.strftime("%Y-%m-%dT%H:%M:%SZ")})
            for f in (data if isinstance(data, list) else data.get("data", [])):
                for k in ("1", "2"):
                    if f.get(f"participant{k}Id") and f.get(f"participant{k}Name"):
                        names[str(f[f"participant{k}Id"])] = f[f"participant{k}Name"]
            save_json("darts_names.json", names)
        except Exception as e:  # noqa: BLE001
            log(f"Darts: Teilnehmernamen fehlgeschlagen: {e}")
    out = []
    for e in fx.values():
        e["n1"], e["n2"] = names.get(e["pid1"]), names.get(e["pid2"])
        e["sharp"] = sharp
        if e["n1"] and e["n2"] and e["books"].get(BOOK):
            out.append(e)
    log(f"Darts: {len(out)} WM-Matches heute mit bet365-Quoten · Maßstab {SHARPS.get(sharp, 'keiner')} · "
        f"OddsPapi {_usage()} Abfragen diesen Monat")
    return out


def _price(markets, mid, oid):
    m = markets.get(str(mid))
    if not m or m.get("marketActive") is False:
        return None
    pl = (((m.get("outcomes") or {}).get(str(oid)) or {}).get("players") or {}).get("0") or {}
    if pl.get("active") is False or not pl.get("price") or float(pl["price"]) <= 1.0:
        return None
    return float(pl["price"])


def market_rows(markets, N):
    """Alle Märkte eines Buchmachers → [{key, market, line, unit, outcomes: [(seite, preis)]}] (nur vollständige)."""
    rows = []
    a, b = _price(markets, 191, 191), _price(markets, 191, 192)
    if a and b:
        rows.append({"key": "win", "market": "Sieg", "line": None, "unit": None, "out": [("1", a), ("2", b)]})
    a, x, b = _price(markets, 193, 193), _price(markets, 193, 194), _price(markets, 193, 195)
    if a and x and b:
        rows.append({"key": "m180", "market": "Meiste 180er", "line": None, "unit": None, "out": [("1", a), ("X", x), ("2", b)]})
    for mid, line in SPREADS.items():
        a, b = _price(markets, mid, mid), _price(markets, mid, mid + 1)
        if a and b:
            unit = "Sätze" if abs(line) < N else "Legs"
            rows.append({"key": f"hc{line}", "market": f"Handicap ({unit})", "line": line, "unit": unit,
                         "out": [("1", a), ("2", b)]})
    for mid, line in TOTALS.items():
        a, b = _price(markets, mid, mid), _price(markets, mid, mid + 1)
        if a and b:
            if line < 2 * N - 1:                              # Sätze: höchstens 2N−1 möglich
                unit = "Sätze"
            elif line > 3 * N:                                # Legs: mindestens 3N
                unit = "Legs"
            else:
                continue                                      # Linie passt zu keinem der beiden – weglassen
            rows.append({"key": f"tot{line}", "market": f"Gesamt ({unit})", "line": line, "unit": unit,
                         "out": [("over", a), ("under", b)]})
    return rows


# ---------------------------------------------------------------- Modell je Match

def model_probs(row, S, s180):
    """Modell-Wahrscheinlichkeiten je Ausgang: {seite: (p_gewinn, p_push)}."""
    k = row["key"]
    if k == "win":
        return {"1": (S["win"], 0), "2": (1 - S["win"], 0)}
    if k == "m180":
        return {"1": (s180["p1"], 0), "X": (s180["tie"], 0), "2": (s180["p2"], 0)}
    L = row["line"]
    if k.startswith("hc"):
        diff = S["setdiff"] if row["unit"] == "Sätze" else S["legDiff"]
        p1 = sum(p for d, p in diff.items() if d + L > 0)
        push = sum(p for d, p in diff.items() if d + L == 0)
        return {"1": (p1, push), "2": (1 - p1 - push, push)}
    dist = S["sets"] if row["unit"] == "Sätze" else S["legs"]
    po = sum(p for t, p in dist.items() if t > L)
    push = sum(p for t, p in dist.items() if t == L)
    return {"over": (po, push), "under": (1 - po - push, push)}


def side_label(row, side, n1, n2):
    if row["key"] in ("win", "m180"):
        return {"1": n1, "2": n2, "X": "Gleich viele"}[side]
    if row["key"].startswith("hc"):
        L = row["line"] if side == "1" else -row["line"]
        return f"{n1 if side == '1' else n2} {L:+g} {row['unit']}".replace(".", ",")
    return f"{'Über' if side == 'over' else 'Unter'} {row['line']:g} {row['unit']}".replace(".", ",")


def analyse(e, P, rounds):
    n1, n2 = display(e["n1"]), display(e["n2"])
    st1, st2 = find_player(P, e["n1"]), find_player(P, e["n2"])
    start = parse_time(e["start"])
    N = _sets_to_win_by_date(start)
    rnd = None
    for r in rounds:                                       # Runde aus Wikipedia, falls die Paarung dort steht
        pair = (same_player(r["p1"], n1) and same_player(r["p2"], n2)) or (same_player(r["p1"], n2) and same_player(r["p2"], n1))
        if pair and r.get("round") in ROUND_SETS:
            rnd = r["round"]
            N = ROUND_SETS[rnd]
            break
    b365 = market_rows(e["books"][BOOK], N)
    sharp = e.get("sharp")
    pin = {r["key"]: r for r in market_rows(e["books"].get(sharp, {}) if sharp else {}, N)}
    win_b = next((r for r in b365 if r["key"] == "win"), None)
    win_p = pin.get("win")
    p_mkt = devig([o[1] for o in (win_p or win_b)["out"]])[0] if (win_p or win_b) else None
    m1, m2 = (st1 or {}).get("m", 0), (st2 or {}).get("m", 0)
    a1 = st1["avg"] if st1 else PRIOR_AVG
    a2 = st2["avg"] if st2 else PRIOR_AVG
    p_stats = D.win_prob_mix(a1, a2, N)
    if p_mkt is None:
        w = 0.0
    elif min(m1, m2) >= 3:
        w = 0.7
    elif min(m1, m2) >= 1:
        w = 0.85
    else:
        w = 1.0
    p = p_stats if p_mkt is None else 1 / (1 + math.exp(-(w * _logit(p_mkt) + (1 - w) * _logit(p_stats))))
    level = (a1 + a2) / 2
    f1, f2 = D.fit_avgs_mix(p, level, N)                    # Averages, die (mit Tagesform) genau zur Siegchance p passen
    h1, b1 = D.leg_probs(f1, f2)
    S = D.summarize(D.match_dist_mix(f1, f2, N))
    # 180er: Gesamtmenge aus den Averages (eigener Average, wenn genug Daten – sonst der zur Siegchance passende).
    # Die Aufteilung auf die beiden Spieler kommt aus dem Markt „Meiste 180er“ (Maßstab, sonst bet365), weil der
    # Average allein den Wurfstil nicht kennt (manche werfen viel mehr 180er als andere mit gleichem Average).
    r1 = D.rate180(a1 if m1 >= 2 else f1)
    r2 = D.rate180(a2 if m2 >= 2 else f2)
    m180 = pin.get("m180") or next((r for r in b365 if r["key"] == "m180"), None)
    split_src = "Average"
    if m180:
        fp = devig([o[1] for o in m180["out"]])
        target = fp[0] / (fp[0] + fp[2])
        tot, lo, hi = r1 + r2, 0.03, 0.97
        for _ in range(18):
            mid = (lo + hi) / 2
            t = D.sims180(S["legs"], tot * mid, tot * (1 - mid), n=12000)
            if t["p1"] / max(t["p1"] + t["p2"], 1e-9) < target:
                lo = mid
            else:
                hi = mid
        rho = (lo + hi) / 2
        r1, r2 = tot * rho, tot * (1 - rho)
        split_src = SHARPS[sharp] if pin.get("m180") else "bet365"
    s180 = D.sims180(S["legs"], r1, r2)
    rows = []
    for r in b365:
        mp = model_probs(r, S, s180)
        pr = pin.get(r["key"])
        fair_b = devig([o[1] for o in r["out"]])
        fair_p = devig([o[1] for o in pr["out"]]) if pr and [o[0] for o in pr["out"]] == [o[0] for o in r["out"]] else None
        for i, (side, price) in enumerate(r["out"]):
            pw, pp = mp[side]
            ev = pw * price + pp - 1
            q = pw / (1 - pp) if pp < 1 else 0.0              # Chance ohne Push – vergleichbar mit der Marge-freien Quote
            plaus = abs(q - fair_b[i]) <= 0.25                # Modell und Markt meinen offenbar denselben Markt
            ev_pin = fair_p[i] * (1 - pp) * price + pp - 1 if fair_p else None
            # ⚡ nur, wenn Maßstab und bet365 offensichtlich denselben Markt meinen (faire Chancen nah beieinander)
            same = fair_p is not None and abs(fair_p[i] - fair_b[i]) <= 0.12
            flash = ev_pin is not None and ev_pin >= FLASH_MIN and plaus and same
            # „Meiste 180er“: die Aufteilung stammt selbst aus diesem Markt → kein eigenes Modell-✓, nur ⚡ möglich
            value = ev >= (VALUE_MIN if r["key"] == "win" else VALUE_MIN_LINES) and plaus and r["key"] != "m180"
            rows.append({"key": r["key"], "market": r["market"], "line": r["line"], "unit": r["unit"], "side": side,
                         "pick": side_label(r, side, n1, n2), "odds": price, "pModel": round(pw, 4), "pPush": round(pp, 4),
                         "pBook": round(fair_b[i], 4), "pPin": round(fair_p[i], 4) if fair_p else None,
                         "pinOdds": round(1 / fair_p[i], 3) if fair_p else None,
                         "ev": round(ev, 4), "evPin": round(ev_pin, 4) if ev_pin is not None else None,
                         "flash": flash, "value": bool(value), "plausible": plaus,
                         "minOdds": round((1 - pp) / pw, 3) if pw > 0 else None})
    over = {f"{k:g}": {"pOver": round(v, 4), "fairOver": round(1 / v, 2) if v > 0.01 else None,
                       "fairUnder": round(1 / (1 - v), 2) if v < 0.99 else None} for k, v in s180["over"].items()}
    return {"id": e["id"], "start": e["start"], "p1": n1, "p2": n2, "link": e.get("link"), "setsToWin": N, "round": rnd,
            "stats": {"avg1": round(a1, 2), "avg2": round(a2, 2), "raw1": round(st1["raw"], 2) if st1 else None,
                      "raw2": round(st2["raw"], 2) if st2 else None, "m1": m1, "m2": m2},
            "pMarket": round(p_mkt, 4) if p_mkt is not None else None, "marketSrc": SHARPS[sharp] if win_p else "bet365", "sharp": SHARPS.get(sharp),
            "pStats": round(p_stats, 4), "wMarket": w, "pModel": round(p, 4), "fit": [round(f1, 2), round(f2, 2)],
            "holds": [round(h1, 3), round(b1, 3)],
            "score": {k: round(v, 4) for k, v in sorted(S["score"].items(), key=lambda kv: -kv[1])},
            "expLegs": round(sum(k * v for k, v in S["legs"].items()), 1),
            "s180": {"rate1": round(r1, 3), "rate2": round(r2, 3), "exp1": round(s180["exp1"], 2),
                     "exp2": round(s180["exp2"], 2), "split": split_src, "expTotal": round(s180["expTotal"], 2),
                     "p1": round(s180["p1"], 4), "tie": round(s180["tie"], 4), "p2": round(s180["p2"], 4), "lines": over},
            "bets": rows,
            "hasFlash": any(r["flash"] for r in rows), "hasValue": any(r["value"] for r in rows)}


# ---------------------------------------------------------------- Ergebnisse, Trefferliste, Tagesschein

def _result(e, rounds):
    """Ergebnis eines Tipps aus der Wikipedia-Tabelle: win/loss/push oder None (noch offen)."""
    for r in rounds:
        if not r.get("done"):
            continue
        if same_player(r["p1"], e["p1"]) and same_player(r["p2"], e["p2"]):
            flip = False
        elif same_player(r["p1"], e["p2"]) and same_player(r["p2"], e["p1"]):
            flip = True
        else:
            continue
        s1, s2 = (r["s2"], r["s1"]) if flip else (r["s1"], r["s2"])
        l1, l2 = (r["legs2"], r["legs1"]) if flip else (r["legs1"], r["legs2"])
        e["value"] = f"{s1}:{s2}"
        k = e["key"]
        if k == "m180":
            return None                                    # keine 180er-Zahlen in der Quelle
        if k == "win":
            d = (s1 - s2) * (1 if e["side"] == "1" else -1)
        elif k.startswith("hc"):
            if e["unit"] == "Legs" and (l1 is None or l2 is None):
                return None
            diff = (s1 - s2) if e["unit"] == "Sätze" else (l1 - l2)
            d = diff + e["line"] if e["side"] == "1" else -(diff + e["line"])
        else:
            if e["unit"] == "Legs" and (l1 is None or l2 is None):
                return None
            tot = (s1 + s2) if e["unit"] == "Sätze" else (l1 + l2)
            d = (tot - e["line"]) * (1 if e["side"] == "over" else -1)
        return "win" if d > 0 else "loss" if d < 0 else "push"
    return None


def track(matches, now):
    """Alle ⚡- und ✓-Tipps (ohne Meiste 180er) in die Trefferliste; vor 12:30 Uhr mit neueren Quoten überschreiben."""
    T = load_json("darts_picks.json", {})
    local = now.astimezone(BERLIN)
    for m in matches:
        for b in m["bets"]:
            if not (b["flash"] or b["value"]) or b["key"] == "m180":
                continue
            pid = f"{m['id']}|{b['key']}|{b['side']}"
            if pid in T and (T[pid].get("result") or (local.hour, local.minute) >= FREEZE):
                continue
            T[pid] = {"start": m["start"], "p1": m["p1"], "p2": m["p2"], "key": b["key"], "unit": b["unit"],
                      "line": b["line"], "side": b["side"], "pick": b["pick"], "market": b["market"], "odds": b["odds"],
                      "kind": "✓⚡" if b["flash"] and b["value"] else "⚡" if b["flash"] else "✓",
                      "ev": b["ev"], "evPin": b["evPin"], "pModel": b["pModel"], "pPin": b["pPin"], "result": None}
    save_json("darts_picks.json", T)
    return T


def settle(rounds, now):
    T = load_json("darts_picks.json", {})
    n = 0
    for e in T.values():
        if e.get("result"):
            continue
        r = _result(e, rounds)
        if r is None and now > parse_time(e["start"]) + timedelta(days=3):
            r = "push"                                     # nicht gespielt/keine Daten → zählt nicht
        if r:
            e["result"] = r
            n += 1
    save_json("darts_picks.json", T)
    S = load_json("darts_schein.json", None)
    finished = []
    if S:
        for day, Dd in sorted(S["days"].items()):
            was_open = any(not b.get("result") for b in Dd["bets"])
            for b in Dd["bets"]:
                if not b.get("result"):
                    b["result"] = _result(b, rounds)
                    if b["result"] is None and now > parse_time(b["start"]) + timedelta(days=3):
                        b["result"] = "push"
            if was_open and Dd["bets"] and all(b.get("result") for b in Dd["bets"]):
                Dd["gain"] = round(sum(_gain(b) for b in Dd["bets"]), 2)
                finished.append((day, Dd))
        S["kasse"], S["frei"] = (round(x, 2) for x in bankroll(S))
        save_json("darts_schein.json", S)
        _notify_settled(finished, S["kasse"])
    if n:
        log(f"Darts: {n} Tipps ausgewertet")
    return T


def _gain(b):
    r = b.get("result")
    return b["stake"] * b["odds"] - b["stake"] if r == "win" else -b["stake"] if r == "loss" else 0.0


def bankroll(S):
    done = sum(_gain(b) for d in S["days"].values() for b in d["bets"] if b.get("result"))
    open_ = sum(b["stake"] for d in S["days"].values() for b in d["bets"] if not b.get("result"))
    return S["start"] + done, S["start"] + done - open_


def build_schein(matches, now):
    """Darts-Tagesschein: nur ⚡-Wetten (bet365 ≥ 2 % über fairer Quote des Maßstabs), ohne Meiste 180er
    (nicht auswertbar), 10 € je Wette, höchstens 5, je Match eine. Ab 12:30 Uhr fest."""
    S = load_json("darts_schein.json", {"start": START, "eur": EUR, "days": {}})
    local = now.astimezone(BERLIN)
    day = local.date().isoformat()
    old = S["days"].get(day)
    if old and (old.get("frozen") or (local.hour, local.minute) >= FREEZE):
        old["frozen"] = True
        save_json("darts_schein.json", S)
        return None
    S["days"].pop(day, None)
    kasse, frei = bankroll(S)
    cands = []
    for m in matches:
        for b in m["bets"]:
            if b["flash"] and b["key"] != "m180":
                cands.append({"matchId": m["id"], "start": m["start"], "p1": m["p1"], "p2": m["p2"],
                              "game": f"{m['p1']} – {m['p2']}", "key": b["key"], "unit": b["unit"], "line": b["line"],
                              "side": b["side"], "pick": b["pick"], "odds": b["odds"], "book": "bet365",
                              "kind": "✓⚡" if b["value"] else "⚡", "ev": b["evPin"], "p": b["pPin"]})
    cands.sort(key=lambda c: -(c["ev"] + (0.02 if c["kind"] == "✓⚡" else 0)))
    n = max(0, min(MAX_BETS, int((frei + 1e-9) // S["eur"])))
    bets, used = [], set()
    for c in cands:
        if len(bets) >= n or c["matchId"] in used:
            continue
        used.add(c["matchId"])
        bets.append({**c, "stake": S["eur"], "result": None, "nr": len(bets) + 1})
    S["days"][day] = {"built": now.isoformat(timespec="minutes"), "kasse": round(kasse, 2), "frei": round(frei, 2),
                      "candidates": len(cands), "bets": bets, "frozen": False}
    save_json("darts_schein.json", S)
    log(f"Darts-Tagesschein {day}: {len(bets)} Wetten aus {len(cands)} ⚡-Tipps · Kasse {kasse:.2f} €")
    return S["days"][day]


def _notify_built(Dd):
    if not Dd or not Dd["bets"]:
        return
    from .notify import send
    lines = [f"{b['nr']}. {b['kind']} {b['pick']} ({b['game']}) @ {b['odds']:.2f} bet365 · {b['stake']:.2f} €"
             for b in Dd["bets"]]
    lines.append(f"Kasse {Dd['kasse']:.2f} € · wird automatisch ausgewertet")
    send("🎯 Darts-WM Tagesschein", lines, tags=("dart", "receipt"), priority=3)


def _notify_settled(finished, kasse):
    if not finished:
        return
    from .notify import send
    for day, Dd in finished:
        send(f"🎯 Darts {datetime.fromisoformat(day).strftime('%d.%m.')}: {Dd['gain']:+.2f} €".replace(".", ","),
             [f"{'✅' if b['result'] == 'win' else '❌' if b['result'] == 'loss' else '↺'} {b['pick']} @ {b['odds']:.2f}"
              + (f" ({b['value']})" if b.get("value") else "") for b in Dd["bets"]] +
             [f"Kasse jetzt {kasse:.2f} €".replace(".", ",")], tags=("dart", "moneybag"), priority=3)


def stats(T):
    out = {}
    for kind in ("⚡", "✓⚡", "✓", "alle"):
        xs = [e for e in T.values() if e.get("result") in ("win", "loss") and (kind == "alle" or e["kind"] == kind)]
        stake = len(xs)
        gain = sum(e["odds"] - 1 if e["result"] == "win" else -1 for e in xs)
        out[kind] = {"n": stake, "won": sum(1 for e in xs if e["result"] == "win"),
                     "roi": round(gain / stake, 4) if stake else None}
    out["open"] = sum(1 for e in T.values() if not e.get("result"))
    return out


# ---------------------------------------------------------------- Abläufe

def run(now=None):
    """Mittagslauf: Statistik + Quoten holen, Matches des Tages rechnen, Tipps merken, Tagesschein bauen."""
    now = now or now_utc()
    P, rounds = update_stats(now)
    settle(rounds, now)
    events = fetch_odds(now)
    matches = []
    for e in events:
        try:
            matches.append(analyse(e, P, rounds))
        except Exception as ex:  # noqa: BLE001
            log(f"Darts: {e.get('n1')} – {e.get('n2')} nicht gerechnet: {ex}")
    matches.sort(key=lambda m: m["start"])
    unmatched = [n for m in matches for n, k in ((m["p1"], "m1"), (m["p2"], "m2")) if not m["stats"][k]]
    if unmatched:
        log(f"Darts: ohne Wikipedia-Average (nur Markt): {', '.join(unmatched)}")
    T = track(matches, now)
    Dd = build_schein(matches, now)
    _notify_built(Dd)
    old = load_json("darts.json", {})
    keep = [m for m in old.get("matches", []) if parse_time(m["start"]) <= now and
            parse_time(m["start"]) > now - timedelta(hours=14) and m["id"] not in {x["id"] for x in matches}]
    from .common import LOG
    save_json("darts.json", {"updated": now.isoformat(), "matches": matches + keep, "stats": stats(T),
                             "players": len(P), "log": [x for x in LOG if x.startswith(("Darts", "Wikipedia"))][-20:]})
    return matches


def run_results(now=None):
    """Morgens: nur Ergebnisse (Wikipedia), keine Quoten-Abfragen."""
    now = now or now_utc()
    text = wiki(WIKI_NOW)
    if not text:
        return
    rounds = parse_rows(text)
    C = load_json("darts_stats.json", {"hist": {}})
    C["nowRows"] = rounds
    save_json("darts_stats.json", C)
    T = settle(rounds, now)
    d = load_json("darts.json", {})
    if d:
        d["stats"] = stats(T)
        save_json("darts.json", d)
