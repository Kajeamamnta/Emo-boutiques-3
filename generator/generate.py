#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EMO SPORT - générateur de données (100 % gratuit, tourne sur GitHub Actions)

Sources gratuites, sans carte bancaire :
  - Football-Data.org  : matchs, résultats, classements (token gratuit)
  - The Odds API       : cotes de nombreux bookmakers (clé gratuite, facultatif)
  - Gemini / Groq      : avis d'IA gratuits (facultatif) qui se relisent entre eux

Méthode : modèle de Poisson (force d'attaque/défense pondérée par la forme récente,
avantage du terrain) -> probabilités 1X2, scores probables, +2.5 buts, BTTS.
Fusion avec les probabilités du marché, puis avis des IA.

Sortie : docs/data/latest.json (lu par l'application) et docs/data/history.json.

Usage :
    python3 generator/generate.py            # mode réel
    python3 generator/generate.py --demo     # données fictives, sans réseau
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import random
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
LATEST = DATA_DIR / "latest.json"
HISTORY = DATA_DIR / "history.json"
TZ = ZoneInfo("Africa/Kinshasa")
FD_URL = "https://api.football-data.org/v4"
ODDS_URL = "https://api.the-odds-api.com/v4/sports"
OUT = ("home", "draw", "away")

# Codes de compétitions Football-Data.org -> sport The Odds API
ODDS_SPORTS = {
    "PL": "soccer_epl", "PD": "soccer_spain_la_liga", "SA": "soccer_italy_serie_a",
    "BL1": "soccer_germany_bundesliga", "FL1": "soccer_france_ligue_one",
    "CL": "soccer_uefa_champs_league", "ELC": "soccer_efl_champ",
    "DED": "soccer_netherlands_eredivisie", "PPL": "soccer_portugal_primeira_liga",
    "BSA": "soccer_brazil_campeonato", "EC": "soccer_uefa_european_championship",
    "WC": "soccer_fifa_world_cup",
}
PRIORITY = ["CL", "PL", "PD", "SA", "BL1", "FL1", "WC", "EC", "ELC", "DED", "PPL", "BSA"]


# --------------------------------------------------------------------------- #
# Utilitaires
# --------------------------------------------------------------------------- #
def env(k: str, d: str = "") -> str:
    return os.environ.get(k, d)


def num(x, d=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def avg(xs, nd=2):
    return round(sum(xs) / len(xs), nd) if xs else None


def parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    toks = [t for t in re.sub(r"[^a-z0-9 ]", " ", s).split()
            if t not in {"fc", "cf", "afc", "sc", "ac", "as", "club", "the", "fk", "sv", "ssc", "rc", "calcio"}]
    return " ".join(toks)


def same_team(a: str, names: list[str]) -> bool:
    na = norm(a)
    for b in names:
        nb = norm(b)
        if not na or not nb:
            continue
        if na == nb:
            return True
        sa, sb = set(na.split()), set(nb.split())
        if (sa <= sb or sb <= sa) and min(len(sa), len(sb)) >= 1 and difflib.SequenceMatcher(None, na, nb).ratio() >= 0.55:
            return True
        if difflib.SequenceMatcher(None, na, nb).ratio() >= 0.82:
            return True
    return False


# --------------------------------------------------------------------------- #
# Football-Data.org (limite gratuite : 10 requêtes / minute)
# --------------------------------------------------------------------------- #
_last = [0.0]


def fd(path: str, **params):
    token = env("FOOTBALL_DATA_TOKEN")
    for _ in range(3):
        wait = 6.5 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        r = requests.get(FD_URL + path, headers={"X-Auth-Token": token}, params=params, timeout=40)
        _last[0] = time.time()
        if r.status_code == 429:
            print("Limite atteinte, pause de 65 s...")
            time.sleep(65)
            continue
        if not r.ok:
            print(f"Football-Data HTTP {r.status_code} sur {path} {params} : {r.text[:500]}")
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Football-Data : trop de requêtes")


def fetch_today(d):
    ms = fd("/matches", dateFrom=d.isoformat(), dateTo=(d + timedelta(days=1)).isoformat()).get("matches", [])
    out = [m for m in ms
           if parse_dt(m["utcDate"]).astimezone(TZ).date() == d
           and m.get("status") not in ("CANCELLED", "POSTPONED", "SUSPENDED")]
    out.sort(key=lambda m: m["utcDate"])
    return out


def fetch_context(today):
    codes = sorted({m["competition"]["code"] for m in today},
                   key=lambda c: PRIORITY.index(c) if c in PRIORITY else 99)
    codes = codes[: int(env("MAX_COMPETITIONS", "8"))]
    finished, events = {}, {}
    for c in codes:
        try:
            finished[c] = fd(f"/competitions/{c}/matches", status="FINISHED").get("matches", [])
        except Exception as e:  # noqa: BLE001
            print(f"Historique {c} indisponible : {e}")
            finished[c] = []
        events[c] = fetch_odds(c)
    return finished, events


def fetch_odds(code: str):
    key, sport = env("ODDS_API_KEY"), ODDS_SPORTS.get(code)
    if not key or not sport:
        return []
    try:
        r = requests.get(f"{ODDS_URL}/{sport}/odds", timeout=30, params={
            "apiKey": key, "regions": env("ODDS_REGIONS", "eu"), "markets": "h2h", "oddsFormat": "decimal"})
        if r.status_code != 200:
            print(f"Cotes {code}: HTTP {r.status_code}")
            return []
        return r.json()
    except requests.RequestException as e:
        print(f"Cotes {code}: {e}")
        return []


# --------------------------------------------------------------------------- #
# Modèle statistique
# --------------------------------------------------------------------------- #
def league_stats(fin: list[dict], comp_type: str):
    games, teams, ht = {}, {}, {}
    hg = ag = n = o25n = bn = 0
    for m in sorted(fin, key=lambda x: x["utcDate"]):
        ft = m["score"]["fullTime"]
        h, a = ft.get("home"), ft.get("away")
        if h is None or a is None:
            continue
        hid, aid = m["homeTeam"]["id"], m["awayTeam"]["id"]
        teams[hid] = m["homeTeam"]
        teams[aid] = m["awayTeam"]
        games.setdefault(hid, []).append((m["utcDate"], h, a, True, aid))
        games.setdefault(aid, []).append((m["utcDate"], a, h, False, hid))
        half = m["score"].get("halfTime") or {}
        if half.get("home") is not None and half.get("away") is not None:
            row = (half["home"] + half["away"], h + a)  # (buts 1re mi-temps, buts du match)
            ht.setdefault(hid, []).append(row)
            ht.setdefault(aid, []).append(row)
        hg += h
        ag += a
        n += 1
        o25n += h + a >= 3
        bn += h > 0 and a > 0
    k0 = 10.0  # régression vers des moyennes classiques quand peu de matchs
    hh = (hg + 1.5 * k0) / (n + k0)
    ha = (ag + 1.2 * k0) / (n + k0)
    return {"games": games, "teams": teams, "ht": ht, "Hh": hh, "Ha": ha, "mu": (hh + ha) / 2, "n": n, "type": comp_type,
            "b_o25": (o25n + 1) / (n + 2), "b_btts": (bn + 1) / (n + 2), "fin": fin}


def strengths(games, mu, k=4.0, decay=0.93):
    n = len(games)
    if n == 0:
        return 1.0, 1.0, 0
    ws = [decay ** (n - 1 - i) for i in range(n)]
    sw = sum(ws)
    gf = sum(w * g[1] for w, g in zip(ws, games)) / sw
    ga = sum(w * g[2] for w, g in zip(ws, games)) / sw
    s = n / (n + k)
    return (s * gf + (1 - s) * mu) / mu, (s * ga + (1 - s) * mu) / mu, n


def poisson_probs(lh, la, mx=8, rho=0.0):
    """Probabilités 1X2 par Poisson. rho < 0 : correction de Dixon-Coles (plus de 0-0 et de 1-1, donc plus de nuls)."""
    def pmf(lam):
        return [math.exp(-lam) * lam ** k / math.factorial(k) for k in range(mx + 1)]
    ph, pa = pmf(lh), pmf(la)
    cells, tot = [], 0.0
    for i, x in enumerate(ph):
        for j, y in enumerate(pa):
            q = x * y
            if rho and i <= 1 and j <= 1:
                tau = (1 - lh * la * rho if (i, j) == (0, 0) else 1 + lh * rho if (i, j) == (0, 1)
                       else 1 + la * rho if (i, j) == (1, 0) else 1 - rho)
                q *= max(tau, 0.01)
            cells.append((i, j, q))
            tot += q
    p = {"home": 0.0, "draw": 0.0, "away": 0.0}
    o25 = btts = 0.0
    grid = []
    for i, j, q in cells:
        q /= tot
        grid.append((i, j, q))
        p["home" if i > j else "away" if j > i else "draw"] += q
        if i + j >= 3:
            o25 += q
        if i > 0 and j > 0:
            btts += q
    return {"p": p, "o25": o25, "btts": btts, "grid": grid}


def apply_temp(p, temp):
    """Température < 1 : adoucit les probabilités trop tranchées (le test sur le passé dit de combien)."""
    if not temp or abs(temp - 1.0) < 1e-9:
        return dict(p)
    z = {k: max(p[k], 1e-9) ** temp for k in OUT}
    t = sum(z.values())
    return {k: z[k] / t for k in OUT}


# Réglages appris par le test sur le passé (backtest). Valeurs neutres tant qu'il n'a pas tourné.
TUNE_DEFAULT = {"rho": 0.0, "temp": 1.0, "o25_shrink": 1.0, "btts_shrink": 1.0, "by_comp": {}}
TUNE = dict(TUNE_DEFAULT)


def load_tuning():
    bt = load_json(DATA_DIR / "backtest.json", {}) or {}
    t = dict(TUNE_DEFAULT)
    if bt.get("demo"):
        return t
    lim = {"rho": (-0.2, 0.0), "temp": (0.6, 1.1), "o25_shrink": (0.0, 1.0), "btts_shrink": (0.0, 1.0)}
    src = bt.get("tuning") or {}
    for k, (lo, hi) in lim.items():
        v = num(src.get(k))
        if v is not None:
            t[k] = min(max(v, lo), hi)
    t["by_comp"] = {}
    for code, bc in (src.get("by_comp") or {}).items():   # prudence propre à chaque compétition
        lam, base = num((bc or {}).get("lam")), (bc or {}).get("base") or {}
        if lam and all(num(base.get(k)) is not None for k in OUT):
            tot = sum(num(base[k]) for k in OUT) or 1.0
            t["by_comp"][code] = {"lam": min(max(lam, 0.0), 0.7), "base": {k: num(base[k]) / tot for k in OUT}}
    return t


def res(g):
    return "W" if g[1] > g[2] else "L" if g[1] < g[2] else "D"


def team_summary(games, venue: bool):
    last = games[-5:]
    vg = [g for g in games if g[3] == venue][-5:]
    n = len(games)
    return {
        "played": n,
        "form": "".join(res(g) for g in last),
        "venue_form": "".join(res(g) for g in vg),
        "gf5": avg([g[1] for g in last]), "ga5": avg([g[2] for g in last]),
        "pts5": sum(3 if res(g) == "W" else 1 if res(g) == "D" else 0 for g in last),
        "gf": avg([g[1] for g in games]), "ga": avg([g[2] for g in games]),
        "wins": sum(1 for g in games if res(g) == "W"),
        "draws": sum(1 for g in games if res(g) == "D"),
        "losses": sum(1 for g in games if res(g) == "L"),
        "cs_pct": round(100 * sum(1 for g in games if g[2] == 0) / n) if n else None,
        "o25_pct": round(100 * sum(1 for g in games if g[1] + g[2] >= 3) / n) if n else None,
        "btts_pct": round(100 * sum(1 for g in games if g[1] > 0 and g[2] > 0) / n) if n else None,
    }


def parse_event_odds(ev):
    books, allv, best = [], {k: [] for k in OUT}, {}
    for b in ev.get("bookmakers", []):
        mk = next((x for x in b.get("markets", []) if x.get("key") == "h2h"), None)
        if not mk:
            continue
        d = {}
        for o in mk.get("outcomes", []):
            k = ("draw" if o["name"] == "Draw" else "home" if o["name"] == ev["home_team"]
                 else "away" if o["name"] == ev["away_team"] else None)
            if k and num(o.get("price")):
                d[k] = float(o["price"])
        if len(d) < 3:
            continue
        books.append({"name": b.get("title", b.get("key")), **{k: d[k] for k in OUT}})
        for k in OUT:
            allv[k].append(d[k])
            if d[k] > best.get(k, {"odd": 0})["odd"]:
                best[k] = {"odd": d[k], "book": books[-1]["name"]}
    if not books:
        return None
    av = {k: sum(v) / len(v) for k, v in allv.items()}
    inv = {k: 1 / av[k] for k in OUT}
    s = sum(inv.values())
    return {"books": sorted(books, key=lambda x: x["name"])[:10], "best": best,
            "avg": {k: round(av[k], 2) for k in OUT},
            "implied": {k: inv[k] / s for k in OUT}, "margin": round((s - 1) * 100, 1)}


def find_event(events, m):
    t = parse_dt(m["utcDate"])
    hn = [m["homeTeam"].get("name", ""), m["homeTeam"].get("shortName", "")]
    an = [m["awayTeam"].get("name", ""), m["awayTeam"].get("shortName", "")]
    for ev in events:
        try:
            if abs((parse_dt(ev["commence_time"]) - t).total_seconds()) > 6 * 3600:
                continue
        except (KeyError, ValueError):
            continue
        if same_team(ev["home_team"], hn) and same_team(ev["away_team"], an):
            return ev
    return None


def pick_label(c):
    return {"home": f"Victoire {c['home']['name']}", "draw": "Match nul",
            "away": f"Victoire {c['away']['name']}"}[c["pick"]]


def auto_note(c):
    h, a = c["home"], c["away"]
    def seg(t):
        if not t["played"]:
            return f"{t['name']} : peu de données cette saison."
        return (f"{t['name']} : forme {t['form'] or 'n/d'}, {t['gf5']} but(s) marqué(s) et "
                f"{t['ga5']} encaissé(s) par match sur 5 matchs.")
    return (f"{seg(h)} {seg(a)} Buts attendus selon le modèle : {c['xg']['home']:.2f} - {c['xg']['away']:.2f}. "
            f"Issue la plus probable : {pick_label(c)[0].lower() + pick_label(c)[1:]} ({round(c['p'][c['pick']] * 100)}%).")


def predict_match(L, hid, aid, tune=None):
    """Buts attendus et probabilités du modèle de Poisson (utilisé aussi par le backtest)."""
    gh, ga = L["games"].get(hid, []), L["games"].get(aid, [])
    att_h, def_h, nh = strengths(gh, L["mu"])
    att_a, def_a, na = strengths(ga, L["mu"])
    lh = min(max(att_h * def_a * L["Hh"], 0.2), 4.5)
    la = min(max(att_a * def_h * L["Ha"], 0.2), 4.5)
    pm = poisson_probs(lh, la, rho=(tune or {}).get("rho", 0.0))
    if tune:
        pm["p"] = apply_temp(pm["p"], tune.get("temp", 1.0))
        bc = (tune.get("by_comp") or {}).get(L.get("code"))
        if bc:  # compétition où le modèle est peu fiable : on se rapproche de ses fréquences moyennes
            pm["p"] = {k: (1 - bc["lam"]) * pm["p"][k] + bc["lam"] * bc["base"][k] for k in OUT}
        bo, bb = L.get("b_o25", 0.5), L.get("b_btts", 0.5)
        pm["o25"] = bo + tune.get("o25_shrink", 1.0) * (pm["o25"] - bo)
        pm["btts"] = bb + tune.get("btts_shrink", 1.0) * (pm["btts"] - bb)
    return lh, la, pm, nh, na


def half_goals(ht, hid, aid, xg_total):
    """Estime dans quelle mi-temps les buts sont les plus probables (None si trop peu de données)."""
    rows = ht.get(hid, [])[-15:] + ht.get(aid, [])[-15:]
    tot = sum(r[1] for r in rows)
    if len(rows) < 6 or tot < 8:
        return None
    prior = 0.44  # en moyenne ~44 % des buts tombent en 1re mi-temps
    share = (sum(r[0] for r in rows) + prior * 10) / (tot + 10)
    l1, l2 = xg_total * share, xg_total * (1 - share)

    def pmf(lam):
        return [math.exp(-lam) * lam ** k / math.factorial(k) for k in range(9)]
    p1, p2 = pmf(l1), pmf(l2)
    more1 = sum(p1[i] * p2[j] for i in range(9) for j in range(9) if i > j)
    more2 = sum(p1[i] * p2[j] for i in range(9) for j in range(9) if j > i)
    equal = max(0.0, 1 - more1 - more2)
    return {"share_1h": round(share, 3), "xg_1h": round(l1, 2), "xg_2h": round(l2, 2),
            "p_more_1h": round(more1, 3), "p_more_2h": round(more2, 3), "p_equal": round(equal, 3),
            "p_goal_1h": round(1 - math.exp(-l1), 3), "p_goal_2h": round(1 - math.exp(-l2), 3),
            "pick": "equal" if abs(more1 - more2) < 0.03 else "2h" if more2 > more1 else "1h",
            "samples": len(rows)}


def build_card(m, L, ev):
    h, a = m["homeTeam"], m["awayTeam"]
    gh, ga = L["games"].get(h["id"], []), L["games"].get(a["id"], [])
    lh, la, pm, nh, na = predict_match(L, h["id"], a["id"], TUNE)
    odds = parse_event_odds(ev) if ev else None
    w = 0.35 if odds else 0.0
    p = {k: (1 - w) * pm["p"][k] + w * odds["implied"][k] for k in OUT} if odds else dict(pm["p"])
    pick = max(p, key=p.get)

    def outcome(i, j):
        return "home" if i > j else "away" if j > i else "draw"
    grid = sorted(pm["grid"], key=lambda x: -x[2])
    best_s = next((g for g in grid if outcome(g[0], g[1]) == pick), grid[0])
    pick_odd = odds["best"][pick]["odd"] if odds else None
    edge = p[pick] * pick_odd - 1 if pick_odd else None
    mins = min(nh, na)
    h2h = []
    for x in sorted(L["fin"], key=lambda x: x["utcDate"], reverse=True):
        if {x["homeTeam"]["id"], x["awayTeam"]["id"]} == {h["id"], a["id"]} and x["score"]["fullTime"]["home"] is not None:
            h2h.append({"date": x["utcDate"][:10], "home": x["homeTeam"].get("shortName") or x["homeTeam"]["name"],
                        "away": x["awayTeam"].get("shortName") or x["awayTeam"]["name"],
                        "score": f"{x['score']['fullTime']['home']}-{x['score']['fullTime']['away']}"})
        if len(h2h) >= 3:
            break
    ko = parse_dt(m["utcDate"]).astimezone(TZ)
    sc = m["score"]["fullTime"]
    card = {
        "id": m["id"],
        "comp": {"code": m["competition"]["code"], "name": m["competition"]["name"],
                 "emblem": m["competition"].get("emblem")},
        "kickoff": ko.strftime("%H:%M"), "kickoff_iso": ko.isoformat(),
        "status": m.get("status"),
        "score_real": f"{sc['home']}-{sc['away']}" if sc.get("home") is not None else None,
        "home": {"name": h.get("shortName") or h["name"], "crest": h.get("crest"), **team_summary(gh, True)},
        "away": {"name": a.get("shortName") or a["name"], "crest": a.get("crest"), **team_summary(ga, False)},
        "xg": {"home": round(lh, 2), "away": round(la, 2)},
        "p": {k: round(p[k], 4) for k in OUT},
        "p_model": {k: round(pm["p"][k], 4) for k in OUT},
        "p_market": {k: round(odds["implied"][k], 4) for k in OUT} if odds else None,
        "fair_odds": {k: round(1 / max(p[k], 0.01), 2) for k in OUT},
        "odds": ({"books": odds["books"], "best": odds["best"], "avg": odds["avg"], "margin": odds["margin"]}
                 if odds else None),
        "pick": pick, "pick_odd": pick_odd, "edge": round(edge, 4) if edge is not None else None,
        "score_pred": f"{best_s[0]}-{best_s[1]}",
        "top_scores": [{"score": f"{g[0]}-{g[1]}", "p": round(g[2], 4)} for g in grid[:3]],
        "markets": {"over25": round(pm["o25"], 4), "under25": round(1 - pm["o25"], 4),
                    "btts": round(pm["btts"], 4),
                    "dc_1x": round(p["home"] + p["draw"], 4), "dc_x2": round(p["draw"] + p["away"], 4),
                    "dc_12": round(p["home"] + p["away"], 4)},
        "h2h": h2h,
        "half": half_goals(L.get("ht", {}), h["id"], a["id"], lh + la),
        "data_quality": "élevée" if mins >= 10 else "moyenne" if mins >= 5 else "faible",
        "dq": round(min(1.0, mins / 12), 2),
        "ai": {}, "agree": None,
    }
    card["note"] = auto_note(card)
    return card


def build_tables(L, code, name):
    rows = {}
    for tid, gs in L["games"].items():
        t = L["teams"].get(tid, {})
        w = sum(1 for g in gs if res(g) == "W")
        d = sum(1 for g in gs if res(g) == "D")
        gf = sum(g[1] for g in gs)
        ga = sum(g[2] for g in gs)
        rows[tid] = {"team": t.get("shortName") or t.get("name"), "crest": t.get("crest"), "p": len(gs),
                     "w": w, "d": d, "l": len(gs) - w - d, "gf": gf, "ga": ga, "gd": gf - ga,
                     "pts": 3 * w + d, "form": "".join(res(g) for g in gs[-5:])}
    ordered = sorted(rows.values(), key=lambda r: (-r["pts"], -r["gd"], -r["gf"]))
    for i, r in enumerate(ordered, 1):
        r["pos"] = i
    return {"name": name, "rows": ordered}


# --------------------------------------------------------------------------- #
# IA gratuites qui s'entre-vérifient
# --------------------------------------------------------------------------- #
AI_PROMPT = """Tu es un analyste football prudent et rigoureux. Pour chaque match ci-dessous, donne ton pronostic 1X2.

MÉTHODE (à suivre pour chaque match) :
1. Pars des probabilités du modèle ("p_modele") : elles sont calibrées sur plus de 2000 matchs réels. Ne t'en écarte que si tu peux citer une raison concrète tirée des données fournies (forme, buts, confrontations directes, écart avec les cotes).
2. Le match nul arrive environ 1 fois sur 4, davantage entre équipes proches ou peu prolifiques. Évalue-le toujours avant de choisir une victoire, et choisis "X" seulement si c'est vraiment l'issue la plus probable.
3. N'annonce jamais plus de 75 de confiance sur un seul match : le football reste très incertain.
4. Donne tes probabilités ("probs") pour 1, X et 2 : trois nombres entiers dont la somme fait 100.
5. Indique le risque principal ("risk") : nul, retournement, données faibles, équipe en méforme, etc.
6. Si les données sont faibles (peu de matchs joués), baisse la confiance. N'invente ni blessures ni compositions.
%s
Réponds UNIQUEMENT par un JSON : {"matches":[{"id":123,"pick":"1|X|2","probs":[50,27,23],"score":"2-1","confidence":0-100,"risk":"risque principal en quelques mots","note":"1 à 2 phrases en français sur la forme, l'attaque et la défense"}]}
MATCHS :
%s"""


AI_ERRORS: list[str] = []   # raisons des échecs des IA, affichées dans l'application
_MODEL_CACHE: dict[str, str] = {}
_BAD = ("lite", "preview", "exp", "image", "tts", "audio", "live", "thinking", "vision", "embedding", "aqa",
        "learnlm", "gemma", "guard", "whisper", "playai", "robotics", "computer", "veo", "imagen")


def _http(method, url, retries=1, **kw):
    """Appel HTTP avec une nouvelle tentative en cas de limite ou de panne passagère ; message d'erreur lisible."""
    for k in range(retries + 1):
        r = requests.request(method, url, timeout=120, **kw)
        if r.status_code in (429, 500, 502, 503) and k < retries:
            time.sleep(12)
            continue
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status_code} : {r.text[:200].strip()}")
        return r.json()


def _version(name):
    m = re.findall(r"\d+(?:\.\d+)?", name)
    return tuple(float(x) for x in m) if m else (0.0,)


def pick_gemini_model(names):
    ok = [n for n in names if n.startswith("gemini-") and not any(w in n for w in _BAD)]
    for kind in ("flash", "pro"):
        c = sorted((n for n in ok if kind in n), key=_version, reverse=True)
        if c:
            return c[0]
    return None


def pick_groq_model(ids):
    ok = [i for i in ids if not any(w in i for w in _BAD)]
    for pat in (r"llama-3\.3-70b", r"llama.*70b", r"gpt-oss-120b", r"gpt-oss-20b", r"llama"):
        c = sorted((i for i in ok if re.search(pat, i)), reverse=True)
        if c:
            return c[0]
    return None


def gemini_model():
    if env("GEMINI_MODEL"):
        return env("GEMINI_MODEL")
    if "gemini" not in _MODEL_CACHE:
        j = _http("GET", "https://generativelanguage.googleapis.com/v1beta/models",
                  params={"key": env("GEMINI_API_KEY"), "pageSize": 200})
        names = [m["name"].split("/", 1)[-1] for m in j.get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        best = pick_gemini_model(names)
        if not best:
            raise RuntimeError("aucun modèle Gemini disponible pour cette clé")
        _MODEL_CACHE["gemini"] = best
        print(f"Modèle Gemini choisi : {best}")
    return _MODEL_CACHE["gemini"]


def groq_model():
    if env("GROQ_MODEL"):
        return env("GROQ_MODEL")
    if "groq" not in _MODEL_CACHE:
        j = _http("GET", "https://api.groq.com/openai/v1/models",
                  headers={"Authorization": f"Bearer {env('GROQ_API_KEY')}"})
        best = pick_groq_model([m["id"] for m in j.get("data", [])])
        if not best:
            raise RuntimeError("aucun modèle Groq disponible pour cette clé")
        _MODEL_CACHE["groq"] = best
        print(f"Modèle Groq choisi : {best}")
    return _MODEL_CACHE["groq"]


def call_gemini(prompt):
    j = _http("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model()}:generateContent",
              params={"key": env("GEMINI_API_KEY")},
              json={"contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json"}})
    return j["candidates"][0]["content"]["parts"][0]["text"]


def call_groq(prompt):
    j = _http("POST", "https://api.groq.com/openai/v1/chat/completions",
              headers={"Authorization": f"Bearer {env('GROQ_API_KEY')}"},
              json={"model": groq_model(), "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"}})
    return j["choices"][0]["message"]["content"]


AI_PROVIDERS = {"Gemini": ("GEMINI_API_KEY", call_gemini), "Groq": ("GROQ_API_KEY", call_groq)}
PICKMAP = {"1": "home", "x": "draw", "2": "away", "home": "home", "draw": "draw", "away": "away"}


def parse_ai(text):
    m = re.search(r"\{.*\}", text, re.S)
    out = {}
    for it in json.loads(m.group(0)).get("matches", []):
        pk = PICKMAP.get(str(it.get("pick", "")).strip().lower())
        if pk and "id" in it:
            out[int(it["id"])] = {"pick": pk, "score": str(it.get("score", ""))[:7],
                                  "confidence": max(0, min(75, int(num(it.get("confidence"), 50)))),
                                  "risk": str(it.get("risk", ""))[:120],
                                  "note": str(it.get("note", ""))[:300]}
    return out


def compact(c):
    return {"id": c["id"], "match": f"{c['home']['name']} vs {c['away']['name']}", "competition": c["comp"]["name"],
            "forme_dom": c["home"]["form"], "forme_ext": c["away"]["form"],
            "buts5_dom": [c["home"]["gf5"], c["home"]["ga5"]], "buts5_ext": [c["away"]["gf5"], c["away"]["ga5"]],
            "xg": [c["xg"]["home"], c["xg"]["away"]], "p_modele": c["p"],
            "cotes_moy": c["odds"]["avg"] if c["odds"] else None,
            "h2h": [f"{x['home']} {x['score']} {x['away']}" for x in c["h2h"]]}


def track_record(hist):
    """Résumé factuel des résultats réels récents, donné aux IA pour qu'elles corrigent leurs erreurs."""
    st = hist.get("stats") or {}
    al, top = st.get("all") or {}, st.get("top") or {}
    if not al.get("n"):
        return ""
    lines = [f"BILAN RÉEL RÉCENT : {al['ok']}/{al['n']} pronostics 1X2 corrects, dont {top.get('ok', 0)}/{top.get('n', 0)} dans le Top 10."]
    for k, lab in (("70", "70 % et plus"), ("60", "60 à 70 %"), ("50", "50 à 60 %"), ("40", "40 à 50 %")):
        c = (st.get("calib") or {}).get(k)
        if c and c[0] >= 8:
            lines.append(f"- Quand le modèle annonce {lab} (moyenne {round(100 * c[2] / c[0])} %), cela se réalise dans {round(100 * c[1] / c[0])} % des cas ({c[0]} matchs).")
    miss = draws = 0
    for d in (st.get("days") or {}).values():
        for it in d.get("items", []):
            if not it.get("ok"):
                miss += 1
                a, b = str(it.get("score_real", "")).split("-")[:2] if "-" in str(it.get("score_real", "")) else (None, None)
                draws += a is not None and a == b
    if miss:
        lines.append(f"- Sur {miss} pronostics ratés du Top 10, {draws} étaient des matchs nuls : ne sous-estime pas le nul.")
    return "\n".join(lines) + "\n"


def run_ai(cards, extra=""):
    provs = {n: fn for n, (k, fn) in AI_PROVIDERS.items() if env(k)}
    if not provs or not cards:
        return []
    batch = json.dumps([compact(c) for c in cards], ensure_ascii=False)
    first = {}
    for n, fn in provs.items():
        try:
            first[n] = parse_ai(fn(AI_PROMPT % (extra, batch)))
        except Exception as e:  # noqa: BLE001
            print(f"IA {n} ignorée : {e}")
            AI_ERRORS.append(f"IA {n} indisponible : {str(e)[:140]}")
    if len(first) >= 2:  # 2e tour : chaque IA lit l'avis des autres et révise
        final = {}
        for n in first:
            others = {o: [{"id": i, **v} for i, v in a.items()] for o, a in first.items() if o != n}
            extra2 = extra + "AVIS DES AUTRES IA (compare, corrige tes erreurs, donne ton avis FINAL) : " + json.dumps(
                others, ensure_ascii=False)
            try:
                final[n] = parse_ai(provs[n](AI_PROMPT % (extra2, batch))) or first[n]
            except Exception as e:  # noqa: BLE001
                print(f"IA {n} (2e tour) : {e}")
                final[n] = first[n]
        first = final
    for c in cards:
        for n, a in first.items():
            if c["id"] in a:
                c["ai"][n] = a[c["id"]]
    return list(first)


def finalize(cards):
    for c in cards:
        if c["ai"]:
            c["agree"] = sum(1 for a in c["ai"].values() if a["pick"] == c["pick"]) / len(c["ai"])
            best = max(c["ai"].values(), key=lambda a: a["confidence"])
            if best["note"]:
                c["note"] = best["note"]
        ag = c["agree"] if c["agree"] is not None else 0.5
        pt = c["p"][c["pick"]]
        c["confidence"] = round(100 * (0.45 * pt + 0.25 * c["dq"] + 0.30 * ag))
        c["rank"] = round((pt * 0.55 + min(max(c["edge"] or 0, 0), 0.15) * 0.25 + c["dq"] * 0.10 + ag * 0.10), 4)
        if (c["edge"] or 0) > 0.25:
            c["note"] += " Attention : avantage très élevé sur la cote, à vérifier (données ou cotes possiblement erronées)."

    # Top : seulement les pronostics assez solides (probabilité calibrée >= MIN_TOP_P), pas plus de
    # MAX_PER_COMP par compétition (évite 10 matchs du même championnat le même soir).
    min_p = num(env("MIN_TOP_P"), 0.50)
    max_comp = int(num(env("MAX_PER_COMP"), 4))
    cards.sort(key=lambda c: -c["rank"])
    n_top, per = 0, {}
    for c in cards:
        code = c["comp"]["code"]
        c["top"] = None
        if n_top < 10 and c["p"][c["pick"]] >= min_p and per.get(code, 0) < max_comp:
            n_top += 1
            per[code] = per.get(code, 0) + 1
            c["top"] = n_top


# --------------------------------------------------------------------------- #
# Historique et bilan
# --------------------------------------------------------------------------- #
def new_stats():
    return {"days": {}, "top": {"n": 0, "ok": 0, "units": 0.0}, "all": {"n": 0, "ok": 0},
            "ou25": {"n": 0, "ok": 0}, "btts": {"n": 0, "ok": 0}, "calib": {},
            "brier_sum": 0.0, "brier_n": 0, "ai": {}}


def light(c):
    return {"id": c["id"], "home": c["home"]["name"], "away": c["away"]["name"], "pick": c["pick"],
            "pick_odd": c["pick_odd"], "score_pred": c["score_pred"], "p": c["p"],
            "o25": c["markets"]["over25"], "btts": c["markets"]["btts"], "top": bool(c["top"]),
            "ai": {n: a["pick"] for n, a in (c.get("ai") or {}).items()}}


def calib_bin(p):
    return "70" if p >= 0.7 else "60" if p >= 0.6 else "50" if p >= 0.5 else "40" if p >= 0.4 else "0"


def public_stats(st):
    n = st["brier_n"]
    return {"top": st["top"], "all": st["all"], "ou25": st["ou25"], "btts": st["btts"], "calib": st["calib"], "ai": st.get("ai", {}),
            "brier": round(st["brier_sum"] / n, 4) if n else None, "brier_n": n, "days": len(st["days"])}


def compute_bilan(hist, d):
    y = (d - timedelta(days=1)).isoformat()
    day, stats = hist["days"].get(y), hist["stats"]
    for k, v in new_stats().items():
        stats.setdefault(k, v)
    if day and y not in stats["days"]:
        try:
            ms = fd("/matches", dateFrom=y, dateTo=d.isoformat()).get("matches", [])
            byid = {m["id"]: m for m in ms}
            rec = {"played": 0, "correct": 0, "units": 0.0, "all": [0, 0], "ou25": [0, 0], "btts": [0, 0], "items": []}
            for e in day.get("all", []):
                m = byid.get(e["id"])
                if not m or m.get("status") != "FINISHED":
                    continue
                sc = m["score"].get("regularTime") or m["score"]["fullTime"]
                gh, ga = sc.get("home"), sc.get("away")
                if gh is None or ga is None:
                    continue
                real = "home" if gh > ga else "away" if ga > gh else "draw"
                win = real == e["pick"]
                rec["all"][0] += 1
                rec["all"][1] += win
                over_ok = (gh + ga >= 3) == (e["o25"] >= 0.5)
                btts_ok = (gh > 0 and ga > 0) == (e["btts"] >= 0.5)
                rec["ou25"][0] += 1
                rec["ou25"][1] += over_ok
                rec["btts"][0] += 1
                rec["btts"][1] += btts_ok
                ptop = e["p"][e["pick"]]
                cb = stats["calib"].setdefault(calib_bin(ptop), [0, 0, 0.0])
                cb[0] += 1
                cb[1] += win
                cb[2] = round(cb[2] + ptop, 4)
                stats["brier_sum"] += sum((e["p"][k] - (1 if k == real else 0)) ** 2 for k in OUT)
                stats["brier_n"] += 1
                for an, apk in (e.get("ai") or {}).items():
                    sa = stats["ai"].setdefault(an, {"n": 0, "ok": 0})
                    sa["n"] += 1
                    sa["ok"] += apk == real
                if e.get("top"):
                    rec["played"] += 1
                    rec["correct"] += win
                    if e["pick_odd"]:
                        rec["units"] += (e["pick_odd"] - 1) if win else -1
                    rec["items"].append({"home": e["home"], "away": e["away"], "score_real": f"{gh}-{ga}",
                                         "score_pred": e["score_pred"], "pick": e["pick"], "ok": bool(win),
                                         "ou25_ok": bool(over_ok), "btts_ok": bool(btts_ok)})
            if rec["all"][0]:
                rec["units"] = round(rec["units"], 2)
                stats["days"][y] = rec
                stats["all"]["n"] += rec["all"][0]
                stats["all"]["ok"] += rec["all"][1]
                stats["ou25"]["n"] += rec["ou25"][0]
                stats["ou25"]["ok"] += rec["ou25"][1]
                stats["btts"]["n"] += rec["btts"][0]
                stats["btts"]["ok"] += rec["btts"][1]
                stats["top"]["n"] += rec["played"]
                stats["top"]["ok"] += rec["correct"]
                stats["top"]["units"] = round(stats["top"]["units"] + rec["units"], 2)
        except Exception as e:  # noqa: BLE001
            print(f"Bilan indisponible : {e}")
    if not stats["days"]:
        return None
    last = max(stats["days"])
    return {"date": last, **stats["days"][last]}


# --------------------------------------------------------------------------- #
# Mode démo (aucun réseau)
# --------------------------------------------------------------------------- #
def demo_data(d):
    rnd = random.Random(7)

    def pois(lam):
        L, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= rnd.random()
            if p <= L:
                return k
            k += 1

    comps = {
        "PL": ("Premier League", ["Arsenal", "Chelsea", "Liverpool", "Man City", "Tottenham", "Newcastle"]),
        "PD": ("La Liga", ["Real Madrid", "Barcelona", "Atlético", "Sevilla", "Valencia", "Villarreal"]),
    }
    finished, events, today, tid = {}, {}, [], 100
    for code, (cname, names) in comps.items():
        teams = []
        for n in names:
            tid += 1
            teams.append({"id": tid, "name": n, "shortName": n, "crest": None,
                          "att": rnd.uniform(0.8, 1.5), "dfn": rnd.uniform(0.7, 1.4)})
        comp = {"code": code, "name": cname, "type": "LEAGUE", "emblem": None}
        fin, mid = [], tid * 100
        base = datetime(2026, 9, 1, 15, tzinfo=timezone.utc)
        for r in range(40):
            h, a = rnd.sample(teams, 2)
            gh, ga = pois(h["att"] * a["dfn"] * 1.5), pois(a["att"] * h["dfn"] * 1.2)
            mid += 1
            fin.append({"id": mid, "utcDate": (base + timedelta(days=2 * r)).isoformat().replace("+00:00", "Z"),
                        "status": "FINISHED", "competition": comp,
                        "homeTeam": {k: h[k] for k in ("id", "name", "shortName", "crest")},
                        "awayTeam": {k: a[k] for k in ("id", "name", "shortName", "crest")},
                        "score": {"fullTime": {"home": gh, "away": ga},
                                  "halfTime": {"home": sum(rnd.random() < 0.44 for _ in range(gh)),
                                               "away": sum(rnd.random() < 0.44 for _ in range(ga))}}})
        finished[code] = fin
        evs = []
        for k in range(3):
            h, a = teams[2 * k], teams[2 * k + 1]
            mid += 1
            ko = datetime(d.year, d.month, d.day, 14 + 2 * k, tzinfo=timezone.utc)
            today.append({"id": mid, "utcDate": ko.isoformat().replace("+00:00", "Z"), "status": "TIMED",
                          "competition": comp,
                          "homeTeam": {x: h[x] for x in ("id", "name", "shortName", "crest")},
                          "awayTeam": {x: a[x] for x in ("id", "name", "shortName", "crest")},
                          "score": {"fullTime": {"home": None, "away": None}}})
            true = poisson_probs(h["att"] * a["dfn"] * 1.5, a["att"] * h["dfn"] * 1.2)["p"]
            bks = []
            for bn, mg in (("1xBet", 0.94), ("Betway", 0.92), ("Unibet", 0.91)):
                o = {x: round(mg / max(true[x] * rnd.uniform(0.93, 1.07), 0.02), 2) for x in OUT}
                bks.append({"key": bn.lower(), "title": bn, "markets": [{"key": "h2h", "outcomes": [
                    {"name": h["name"], "price": o["home"]}, {"name": "Draw", "price": o["draw"]},
                    {"name": a["name"], "price": o["away"]}]}]})
            evs.append({"home_team": h["name"], "away_team": a["name"],
                        "commence_time": ko.isoformat().replace("+00:00", "Z"), "bookmakers": bks})
        events[code] = evs
    return today, finished, events


# --------------------------------------------------------------------------- #
# Programme principal
# --------------------------------------------------------------------------- #
def refresh(cards, today):
    byid = {m["id"]: m for m in today}
    for c in cards:
        m = byid.get(c["id"])
        if m:
            sc = m["score"]["fullTime"]
            c["status"] = m.get("status")
            c["score_real"] = f"{sc['home']}-{sc['away']}" if sc.get("home") is not None else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--date")
    ap.add_argument("--force", action="store_true", help="recalcule même si les pronostics du jour existent")
    args = ap.parse_args()

    d = datetime.fromisoformat(args.date).date() if args.date else datetime.now(TZ).date()
    date = d.isoformat()
    if not args.demo and not env("FOOTBALL_DATA_TOKEN"):
        print("FOOTBALL_DATA_TOKEN manquant (voir README).")
        return 2

    if not args.demo:
        TUNE.update(load_tuning())
        print("Réglages du modèle :", TUNE)
    hist = ({"days": {}, "stats": new_stats()} if args.demo
            else load_json(HISTORY, {"days": {}, "stats": new_stats()}))
    notes, models = [], []

    if args.demo:
        today, finished, events = demo_data(d)
    else:
        today = fetch_today(d)
        frozen_possible = date in hist["days"] and not args.force
        finished, events = ({}, {}) if frozen_possible else fetch_context(today)

    frozen = (not args.demo) and date in hist["days"] and not args.force
    if frozen:
        day = hist["days"][date]
        cards, tables, models = day["matches"], day["tables"], day.get("models", [])
        refresh(cards, today)
        print("Pronostics du jour déjà figés : mise à jour des scores uniquement.")
    else:
        ctx = {}
        for code, fin in finished.items():
            ctype = next((m["competition"].get("type", "LEAGUE") for m in today if m["competition"]["code"] == code),
                         "LEAGUE")
            ctx[code] = league_stats(fin, ctype)
            ctx[code]["code"] = code
        cards, tables = [], {}
        for m in today:
            code = m["competition"]["code"]
            if code not in ctx:
                continue
            cards.append(build_card(m, ctx[code], find_event(events.get(code, []), m)))
        for code, L in ctx.items():
            if L["type"] == "LEAGUE" and L["games"]:
                tables[code] = build_tables(L, code, next(m["competition"]["name"] for m in today
                                                          if m["competition"]["code"] == code))
        cards.sort(key=lambda c: -c["p"][c["pick"]])
        models = run_ai(cards[:15], track_record(hist))
        notes.extend(AI_ERRORS)
        finalize(cards)
        if not cards:
            notes.append("Aucun match des compétitions couvertes aujourd'hui.")
        hist["days"][date] = {"matches": cards, "tables": tables, "models": models,
                              "all": [light(c) for c in cards]}

    bilan = None if args.demo else compute_bilan(hist, d)
    if not any(c["odds"] for c in cards):
        notes.append("Cotes non disponibles : les cotes affichées sont des cotes justes calculées par le modèle.")

    out = {"version": 1, "demo": args.demo, "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
           "date": date, "models": models, "has_odds": any(c["odds"] for c in cards),
           "top10": [c["id"] for c in cards if c["top"]], "matches": cards, "tables": tables,
           "bilan": bilan, "notes": notes,
           "stats": public_stats({**new_stats(), **hist["stats"]})}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LATEST.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    if not args.demo:
        for k in sorted(hist["days"])[:-14]:
            hist["days"].pop(k)
        for k, v in hist["days"].items():
            if k != date:
                v.pop("matches", None)
                v.pop("tables", None)
        for k in sorted(hist["stats"]["days"])[:-14]:
            hist["stats"]["days"].pop(k)
        HISTORY.write_text(json.dumps(hist, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"OK : {len(cards)} match(s), top {len(out['top10'])}, IA : {', '.join(models) or 'aucune'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
