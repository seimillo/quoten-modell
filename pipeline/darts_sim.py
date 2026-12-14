"""Darts-Simulation (reine Mathematik, ohne Daten): Leg → Satz → Match im WM-Format, dazu 180er.

Leg-Modell (logistisch): Chance, ein Leg mit eigenem Anwurf zu gewinnen = sig(a + K · (Average1 − Average2)),
ohne Anwurf = sig(−a + K · (Average1 − Average2)). a steht für den Anwurf-Vorteil: bei gleich starken Spielern
gewinnt der Anwerfer 58 % (Niveau 90) bis 64 % (Niveau 105) der Legs – so viel wie auf der PDC-Tour üblich.
K = 0,075 je Average-Punkt: an 146 WM-Matches 2026/2027 (Legs gegen Match-Average) ergab sich 0,0975; weil der
Match-Average auch durch gewonnene Legs steigt (umgekehrte Wirkung), wird für Vorhersagen etwa ¾ davon genommen.

WM-Format: Sätze „first to 3 Legs“. Im Entscheidungssatz (z. B. 2:2 bei Best of 5) muss mit zwei Legs Vorsprung
gewonnen werden; bei 5:5 entscheidet ein Sudden-Death-Leg (Anwurf wechselt einfach weiter). Innerhalb eines Satzes
wechselt der Anwurf jedes Leg, jeder neue Satz beginnt mit dem anderen Spieler als der vorige.
Wer im ersten Satz anwirft (Bullwurf), ist unbekannt → Mittel aus beiden Fällen.
"""
import math

K_AVG = 0.075                         # Leg-Logit je Average-Punkt Unterschied
R180_BASE, R180_SLOPE = 0.27, 0.081   # 180er je Leg ≈ 0,27 · e^(0,081 · (Average − 95))


def _sig(x):
    return 1 / (1 + math.exp(-x))


def hold_base(level):
    """Anteil gewonnener Anwurf-Legs bei zwei gleich starken Spielern auf diesem Niveau."""
    return min(max(0.58 + 0.004 * (level - 90), 0.55), 0.68)


def leg_probs(avg1, avg2):
    """(P1 gewinnt Leg mit eigenem Anwurf, P1 gewinnt Leg bei Anwurf von P2)."""
    hb = hold_base((avg1 + avg2) / 2)
    a = math.log(hb / (1 - hb))
    x = K_AVG * (avg1 - avg2)
    return _sig(a + x), _sig(-a + x)


def _set_outcomes(h1, b1, starter, deciding):
    """Verteilung eines Satzes: {(sieger, legs1, legs2): p}. starter = 1 oder 2 (wirft im 1. Leg des Satzes an)."""
    out = {}

    def rec(l1, l2, p):
        if p < 1e-12:
            return
        if deciding:
            if (l1 >= 3 or l2 >= 3) and abs(l1 - l2) >= 2:
                out[(1 if l1 > l2 else 2, l1, l2)] = out.get((1 if l1 > l2 else 2, l1, l2), 0) + p
                return
            if l1 + l2 == 11:                       # 6:5 bzw. 5:6 nach Sudden Death
                out[(1 if l1 > l2 else 2, l1, l2)] = out.get((1 if l1 > l2 else 2, l1, l2), 0) + p
                return
        elif l1 == 3 or l2 == 3:
            out[(1 if l1 == 3 else 2, l1, l2)] = out.get((1 if l1 == 3 else 2, l1, l2), 0) + p
            return
        n = l1 + l2                                  # Leg-Index im Satz (0-basiert); Anwurf wechselt jedes Leg
        thrower = starter if n % 2 == 0 else 3 - starter
        q = h1 if thrower == 1 else b1               # P(P1 gewinnt dieses Leg)
        rec(l1 + 1, l2, p * q)
        rec(l1, l2 + 1, p * (1 - q))

    rec(0, 0, 1.0)
    return out


def match_dist(h1, b1, sets_to_win):
    """Verteilung eines Matches: {(sätze1, sätze2, legs1, legs2): p}, gemittelt über den Bullwurf."""
    total = {}
    for first in (1, 2):
        sets = {True: {}, False: {}}
        for st in (1, 2):
            for dec in (True, False):
                sets[dec][st] = _set_outcomes(h1, b1, st, dec)
        state = {(0, 0, 0, 0): 0.5}
        final = {}
        while state:
            nxt = {}
            for (s1, s2, l1, l2), p in state.items():
                k = s1 + s2                                       # Satz-Index (0-basiert)
                st = first if k % 2 == 0 else 3 - first
                dec = s1 == s2 == sets_to_win - 1
                for (w, a, b), q in sets[dec][st].items():
                    key = (s1 + (w == 1), s2 + (w == 2), l1 + a, l2 + b)
                    pq = p * q
                    if key[0] == sets_to_win or key[1] == sets_to_win:
                        final[key] = final.get(key, 0) + pq
                    else:
                        nxt[key] = nxt.get(key, 0) + pq
            state = nxt
        for k, p in final.items():
            total[k] = total.get(k, 0) + p
    return total


def summarize(dist):
    """Kennzahlen aus der Match-Verteilung."""
    win = sum(p for (s1, s2, _, _), p in dist.items() if s1 > s2)
    score, legs, setdiff, sets = {}, {}, {}, {}
    for (s1, s2, l1, l2), p in dist.items():
        score[f"{s1}:{s2}"] = score.get(f"{s1}:{s2}", 0) + p
        legs[l1 + l2] = legs.get(l1 + l2, 0) + p
        setdiff[s1 - s2] = setdiff.get(s1 - s2, 0) + p
        sets[s1 + s2] = sets.get(s1 + s2, 0) + p
    return {"win": win, "score": score, "legs": legs, "setdiff": setdiff, "sets": sets,
            "legDiff": {d: sum(p for (s1, s2, l1, l2), p in dist.items() if l1 - l2 == d)
                        for d in {l1 - l2 for (_, _, l1, l2) in dist}}}


def win_prob(avg1, avg2, sets_to_win):
    h1, b1 = leg_probs(avg1, avg2)
    return sum(p for (s1, s2, _, _), p in match_dist(h1, b1, sets_to_win).items() if s1 > s2)


def fit_avgs(p_target, level, sets_to_win):
    """Averages (level ± d/2), deren Siegchance für Spieler 1 genau p_target ist."""
    p_target = min(max(p_target, 0.003), 0.997)
    lo, hi = -45.0, 45.0
    for _ in range(40):
        d = (lo + hi) / 2
        if win_prob(level + d / 2, level - d / 2, sets_to_win) < p_target:
            lo = d
        else:
            hi = d
    d = (lo + hi) / 2
    return level + d / 2, level - d / 2


def rate180(avg):
    """Erwartete 180er je Leg eines Spielers mit diesem Average (Faustformel aus PDC-Zahlen, siehe Methode)."""
    return min(max(R180_BASE * math.exp(R180_SLOPE * (avg - 95.0)), 0.03), 0.75)


def sims180(legs_dist, r1, r2, n=40000, shape=8.0, seed=7):
    """180er-Verteilung per Monte Carlo: Legs aus der Match-Verteilung, je Spieler Poisson mit Form-Schwankung (Gamma)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    ks = np.array(sorted(legs_dist))
    ps = np.array([legs_dist[k] for k in ks])
    L = rng.choice(ks, size=n, p=ps / ps.sum())
    g1 = rng.gamma(shape, 1 / shape, n)
    g2 = rng.gamma(shape, 1 / shape, n)
    c1 = rng.poisson(r1 * g1 * L)
    c2 = rng.poisson(r2 * g2 * L)
    tot = c1 + c2
    mean = float(tot.mean())
    lines = {}
    base = math.floor(mean)
    for line in [x + 0.5 for x in range(max(0, base - 4), base + 5)]:
        po = float((tot > line).mean())
        lines[line] = po
    return {"exp1": float(c1.mean()), "exp2": float(c2.mean()), "expTotal": mean,
            "p1": float((c1 > c2).mean()), "tie": float((c1 == c2).mean()), "p2": float((c1 < c2).mean()),
            "over": lines}


# ---------------- Tagesform: Mischung über zufällige Stärke-Verschiebung je Match ----------------
# Ein reines Leg-für-Leg-Modell (jedes Leg unabhängig) unterschätzt klare Ergebnisse wie 3:0: an manchen Tagen ist
# ein Spieler einfach viel besser oder schlechter. Darum wird über eine Verschiebung δ ~ N(0, FORM_SD) des
# Average-Unterschieds gemittelt (Gauß-Hermite, 9 Punkte). FORM_SD = 3 passte am besten zu den Satz-Handicap-Preisen
# von bet365 (21 Linien aus 6 WM-Matches; 0 → Fehler 0,039, 3 → 0,028, 6 → 0,084).
FORM_SD = 3.0
_GH = [(-4.512745863, 2.23458440e-05), (-3.205429002, 2.78914132e-03), (-2.076847979, 4.99164068e-02),
       (-1.023255664, 2.44097503e-01), (0.0, 4.06349206e-01), (1.023255664, 2.44097503e-01),
       (2.076847979, 4.99164068e-02), (3.205429002, 2.78914132e-03), (4.512745863, 2.23458440e-05)]


def match_dist_mix(avg1, avg2, sets_to_win, sd=None):
    sd = FORM_SD if sd is None else sd
    if sd <= 0:
        return match_dist(*leg_probs(avg1, avg2), sets_to_win)
    total = {}
    for x, w in _GH:                                   # Knoten für N(0,1): δ = x · sd
        d = x * sd
        for k, p in match_dist(*leg_probs(avg1 + d / 2, avg2 - d / 2), sets_to_win).items():
            total[k] = total.get(k, 0) + w * p
    s = sum(total.values())
    return {k: v / s for k, v in total.items()}


def win_prob_mix(avg1, avg2, sets_to_win, sd=None):
    return sum(p for (s1, s2, _, _), p in match_dist_mix(avg1, avg2, sets_to_win, sd).items() if s1 > s2)


def fit_avgs_mix(p_target, level, sets_to_win, sd=None):
    p_target = min(max(p_target, 0.003), 0.997)
    lo, hi = -60.0, 60.0
    for _ in range(36):
        d = (lo + hi) / 2
        if win_prob_mix(level + d / 2, level - d / 2, sets_to_win, sd) < p_target:
            lo = d
        else:
            hi = d
    d = (lo + hi) / 2
    return level + d / 2, level - d / 2
