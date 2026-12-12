"""Einmaliger Test: Welche Darts-Daten sind von GitHub aus erreichbar? Schreibt docs/data/darts_probe.json.
Kostet 4 OddsPapi-Abfragen, keine The-Odds-API-Credits."""
import json
from datetime import timedelta

import requests

from .common import UA, log, now_utc, save_json
from . import oddspapi as OP

BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36", "Accept": "application/json, text/plain, */*"}


def _try(url, params=None, headers=None, keep=1500):
    try:
        r = requests.get(url, params=params, headers=headers or UA, timeout=30)
        body = r.text
        try:
            js = r.json()
        except Exception:  # noqa: BLE001
            js = None
        return {"status": r.status_code, "len": len(body), "head": body[:keep], "json": js}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:300]}


def _short(res):
    return {k: v for k, v in res.items() if k != "json"}


def main():
    now = now_utc()
    out = {"time": now.isoformat()}
    # 1) The Odds API: gibt es Darts? (/sports kostet nichts)
    from . import sources as S
    sp = S.odds_sports()
    out["oddsapi_darts"] = [s for s in sp if "dart" in (s.get("key", "") + s.get("group", "")).lower()]

    # 2) OddsPapi
    op = {}
    try:
        t = OP._get("tournaments", sportId=19)
        items = t if isinstance(t, list) else t.get("data", t)
        op["tournaments"] = [x for x in items if isinstance(x, dict)][:80]
    except Exception as e:  # noqa: BLE001
        op["tournaments_error"] = str(e)[:300]
    try:
        m = OP._get("markets", sportId=19)
        items = m if isinstance(m, list) else m.get("markets", m.get("data", []))
        op["markets_n"] = len(items)
        op["markets"] = [{k: x.get(k) for k in ("marketId", "marketName", "marketType", "handicap", "period", "playerProp")}
                         | {"outcomes": [[o.get("outcomeId"), o.get("outcomeName")] for o in x.get("outcomes", [])]}
                         for x in items if isinstance(x, dict)][:600]
    except Exception as e:  # noqa: BLE001
        op["markets_error"] = str(e)[:300]
    wc = None
    try:
        f = OP._get("fixtures", sportId=19, **{"from": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                               "to": (now + timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")})
        items = f if isinstance(f, list) else f.get("data", [])
        op["fixtures_n"] = len(items)
        op["fixtures"] = items[:40]
        for x in items:
            if "world championship" in str(x.get("tournamentName", "")).lower() and "women" not in str(x.get("tournamentName", "")).lower():
                wc = x.get("tournamentId")
                break
    except Exception as e:  # noqa: BLE001
        op["fixtures_error"] = str(e)[:300]
    op["wc_tournament"] = wc
    if wc:
        try:
            d = OP._get("odds-by-tournaments", tournamentIds=wc, bookmaker="bet365.de", oddsFormat="decimal")
            items = d if isinstance(d, list) else d.get("data", [])
            op["bet365_n"] = len(items)
            op["bet365_first"] = items[:2]
            mk = {}
            for fx in items:
                for mid in ((fx.get("bookmakerOdds") or {}).get("bet365.de", {}).get("markets") or {}):
                    mk[mid] = mk.get(mid, 0) + 1
            op["bet365_market_counts"] = mk
        except Exception as e:  # noqa: BLE001
            op["bet365_error"] = str(e)[:300]
    out["oddspapi"] = op

    # 3) Sofascore (Statistik je Spiel: Average, 180er)
    sf = {}
    day = now.strftime("%Y-%m-%d")
    for host in ("https://api.sofascore.com", "https://www.sofascore.com"):
        r = _try(f"{host}/api/v1/sport/darts/scheduled-events/{day}", headers=BROWSER, keep=600)
        sf[host] = _short(r)
        js = r.get("json")
        if js and js.get("events"):
            evs = js["events"]
            sf["events_n"] = len(evs)
            sf["tournaments"] = sorted({(e.get("tournament", {}).get("uniqueTournament") or {}).get("name", "") + " #" +
                                        str((e.get("tournament", {}).get("uniqueTournament") or {}).get("id")) for e in evs})
            done = [e for e in evs if (e.get("status") or {}).get("type") == "finished"]
            sf["sample_event"] = (done or evs)[0]
            if done:
                eid = done[0]["id"]
                st = _try(f"{host}/api/v1/event/{eid}/statistics", headers=BROWSER, keep=4000)
                sf["sample_stats"] = st.get("json") or _short(st)
            break
    out["sofascore"] = sf

    # 4) Darts Orakel (Statistik-Schnittstelle der Website)
    do = {}
    for rank in (25, 33, 2):
        r = _try("https://app.dartsorakel.com/api/stats/player",
                 params={"dateFrom": f"{now.year}-01-01", "dateTo": day, "rankKey": rank, "organStat": "All",
                         "tourns": "All", "minMatches": 50, "tourCardYear": "", "showStatsBreakdown": 0},
                 headers=BROWSER, keep=800)
        do[str(rank)] = _short(r)
    r = _try("https://dartsorakel.com/stats/player", headers=BROWSER, keep=300)
    do["page"] = _short(r)
    out["dartsorakel"] = do
    save_json("darts_probe.json", json.loads(json.dumps(out, default=str)))
    log(f"Darts-Probe: OddsAPI {len(out['oddsapi_darts'])} Darts-Sportarten · OddsPapi WM-ID {wc} · "
        f"Sofascore {sf.get('events_n')} Spiele · Orakel {[v.get('status') for v in do.values()]}")


if __name__ == "__main__":
    main()
