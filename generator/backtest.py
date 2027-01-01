#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EMO SPORT - test sur le passé (walk-forward)

Pour chaque match déjà joué, le modèle ne voit QUE les matchs précédents (comme en vrai),
fait son pronostic, puis on compare au résultat réel. Aucune triche possible.

Mesures :
  - taux de réussite 1X2, +2,5 buts, les 2 équipes marquent
  - score de Brier (qualité des probabilités) comparé à un modèle naïf
  - précision selon le niveau de confiance (les pronostics "forts" sont-ils meilleurs ?)
  - calibration (70 % annoncés = 70 % réalisés ?)

Limite : l'historique des cotes n'est pas disponible gratuitement, donc pas de calcul de gain.

Usage :
    python3 generator/backtest.py           # données réelles (token Football-Data requis)
    python3 generator/backtest.py --demo    # essai sans réseau
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as g  # noqa: E402

OUTFILE = g.DATA_DIR / "backtest.json"
BINS = [(0.0, 0.4, "<40%"), (0.4, 0.5, "40-50%"), (0.5, 0.6, "50-60%"), (0.6, 0.7, "60-70%"), (0.7, 1.01, "70%+")]


def run_season(fin: list[dict], warmup: int = 4) -> list[dict]:
    fin = [m for m in sorted(fin, key=lambda x: x["utcDate"])
           if m["score"]["fullTime"].get("home") is not None and m["score"]["fullTime"].get("away") is not None]
    rows = []
    cnt = {"home": 0, "draw": 0, "away": 0}
    n_o25 = n_btts = 0
    for i, m in enumerate(fin):
        ft = m["score"]["fullTime"]
        gh, ga = ft["home"], ft["away"]
        real = "home" if gh > ga else "away" if ga > gh else "draw"
        L = g.league_stats(fin[:i], "LEAGUE")
        lh, la, pm, nh, na = g.predict_match(L, m["homeTeam"]["id"], m["awayTeam"]["id"])
        if min(nh, na) >= warmup and i >= 20:
            p = pm["p"]
            pick = max(p, key=p.get)
            base = {k: (cnt[k] + 1) / (i + 3) for k in g.OUT}            # fréquences passées (naïf)
            b_o25 = (n_o25 + 1) / (i + 2)
            b_btts = (n_btts + 1) / (i + 2)
            o25, btts = gh + ga >= 3, gh > 0 and ga > 0
            rows.append({
                "ptop": p[pick], "ok": pick == real,
                "brier": sum((p[k] - (k == real)) ** 2 for k in g.OUT),
                "brier_base": sum((base[k] - (k == real)) ** 2 for k in g.OUT),
                "home_ok": real == "home",
                "lh": lh, "la": la, "real": real, "y_o25": o25, "y_btts": btts,
                "b_o25": b_o25, "b_btts": b_btts,
                "o25_ok": (pm["o25"] >= 0.5) == o25,
                "o25_brier": (pm["o25"] - o25) ** 2, "o25_base": (b_o25 - o25) ** 2,
                "btts_ok": (pm["btts"] >= 0.5) == btts,
                "btts_brier": (pm["btts"] - btts) ** 2, "btts_base": (b_btts - btts) ** 2,
            })
        cnt[real] += 1
        n_o25 += gh + ga >= 3
        n_btts += gh > 0 and ga > 0
    return rows


def mean(rows, key):
    return sum(r[key] for r in rows) / len(rows) if rows else None


def summarize(rows: list[dict]):
    n = len(rows)
    if not n:
        return None
    r4 = lambda x: round(x, 4)  # noqa: E731
    out = {
        "n": n,
        "acc_1x2": r4(mean(rows, "ok")), "acc_always_home": r4(mean(rows, "home_ok")),
        "brier_1x2": r4(mean(rows, "brier")), "brier_1x2_naif": r4(mean(rows, "brier_base")),
        "acc_o25": r4(mean(rows, "o25_ok")), "brier_o25": r4(mean(rows, "o25_brier")), "brier_o25_naif": r4(mean(rows, "o25_base")),
        "acc_btts": r4(mean(rows, "btts_ok")), "brier_btts": r4(mean(rows, "btts_brier")), "brier_btts_naif": r4(mean(rows, "btts_base")),
        "thresholds": [], "calib": [],
    }
    for t in (0.5, 0.55, 0.6, 0.65, 0.7):
        sub = [r for r in rows if r["ptop"] >= t]
        if sub:
            out["thresholds"].append({"min_p": t, "n": len(sub), "acc": r4(mean(sub, "ok"))})
    for lo, hi, label in BINS:
        sub = [r for r in rows if lo <= r["ptop"] < hi]
        if sub:
            out["calib"].append({"bin": label, "n": len(sub), "avg_p": r4(mean(sub, "ptop")), "hit": r4(mean(sub, "ok"))})
    return out


RHOS = [0.0, -0.03, -0.06, -0.09, -0.12, -0.15]
TEMPS = [0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00, 1.05]


def _brier(p, real):
    return sum((p[k] - (k == real)) ** 2 for k in g.OUT)


def fit_tuning(rows: list[dict]):
    """Cherche les réglages (correction des nuls, adoucissement des probabilités, réduction du +2,5 / BTTS)
    qui améliorent le score de Brier sur les matchs rejoués. Un réglage n'est retenu que s'il améliore
    AUSSI les deux moitiés des données (une moitié sert à choisir, l'autre à vérifier)."""
    n = len(rows)
    if n < 400:
        return {"rho": 0.0, "temp": 1.0, "o25_shrink": 1.0, "btts_shrink": 1.0, "n": n, "adopted": False,
                "why": "pas assez de matchs pour régler le modèle"}
    idx_a, idx_b = list(range(0, n, 2)), list(range(1, n, 2))
    base = {rho: [g.poisson_probs(r["lh"], r["la"], rho=rho) for r in rows] for rho in RHOS}

    def score(idx, rho, temp):
        return sum(_brier(g.apply_temp(base[rho][i]["p"], temp), rows[i]["real"]) for i in idx) / len(idx)

    ref = (score(idx_a, 0.0, 1.0), score(idx_b, 0.0, 1.0))
    best, best_all = (0.0, 1.0), None
    for rho in RHOS:
        for temp in TEMPS:
            sa, sb = score(idx_a, rho, temp), score(idx_b, rho, temp)
            if sa < ref[0] - 1e-4 and sb < ref[1] - 1e-4:
                tot = (sa + sb) / 2
                if best_all is None or tot < best_all:
                    best, best_all = (rho, temp), tot
    rho, temp = best
    out = {"rho": rho, "temp": temp, "n": n, "adopted": best_all is not None}

    # +2,5 buts et 2 équipes marquent : on rapproche la probabilité du taux moyen tant qu'elle n'apporte rien
    for key, prob, ykey, bkey in (("o25_shrink", "o25", "y_o25", "b_o25"), ("btts_shrink", "btts", "y_btts", "b_btts")):
        pv = [base[rho][i][prob] for i in range(n)]
        num_ = sum((pv[i] - rows[i][bkey]) * (rows[i][ykey] - rows[i][bkey]) for i in range(n))
        den_ = sum((pv[i] - rows[i][bkey]) ** 2 for i in range(n)) or 1.0
        lam = min(1.0, max(0.0, num_ / den_))

        def err(idx, l):
            return sum((rows[i][bkey] + l * (pv[i] - rows[i][bkey]) - rows[i][ykey]) ** 2 for i in idx) / len(idx)
        better = err(idx_a, lam) < err(idx_a, 1.0) - 1e-5 and err(idx_b, lam) < err(idx_b, 1.0) - 1e-5
        out[key] = round(lam, 2) if better else 1.0
    return out


LAMS = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6]


def fit_by_comp(rows: list[dict], t: dict) -> dict:
    """Par compétition : de combien rapprocher les probabilités de ses fréquences moyennes (domicile / nul / extérieur)
    quand le modèle y apporte peu. Gardé seulement si cela améliore les deux moitiés des matchs de la compétition."""
    out = {}
    for code in sorted({r.get("comp") for r in rows if r.get("comp")}):
        sub = [r for r in rows if r.get("comp") == code]
        if len(sub) < 250:
            continue
        base = {k: sum(r["real"] == k for r in sub) / len(sub) for k in g.OUT}
        pv = [g.apply_temp(g.poisson_probs(r["lh"], r["la"], rho=t["rho"])["p"], t["temp"]) for r in sub]

        def err(idx, lam):
            return sum(_brier({k: (1 - lam) * pv[i][k] + lam * base[k] for k in g.OUT}, sub[i]["real"]) for i in idx) / len(idx)
        ia, ib = list(range(0, len(sub), 2)), list(range(1, len(sub), 2))
        ra, rb = err(ia, 0.0), err(ib, 0.0)
        best, best_tot = 0.0, None
        for lam in LAMS[1:]:
            ea, eb = err(ia, lam), err(ib, lam)
            if ea < ra - 1e-4 and eb < rb - 1e-4 and (best_tot is None or ea + eb < best_tot):
                best, best_tot = lam, ea + eb
        if best:
            out[code] = {"lam": best, "base": {k: round(v, 4) for k, v in base.items()}}
    return out


def retune_rows(rows: list[dict], t: dict) -> list[dict]:
    res = []
    for r in rows:
        pm = g.poisson_probs(r["lh"], r["la"], rho=t["rho"])
        p = g.apply_temp(pm["p"], t["temp"])
        bc = (t.get("by_comp") or {}).get(r.get("comp"))
        if bc:
            p = {k: (1 - bc["lam"]) * p[k] + bc["lam"] * bc["base"][k] for k in g.OUT}
        pick = max(p, key=p.get)
        po = r["b_o25"] + t["o25_shrink"] * (pm["o25"] - r["b_o25"])
        pb = r["b_btts"] + t["btts_shrink"] * (pm["btts"] - r["b_btts"])
        res.append({**r, "ptop": p[pick], "ok": pick == r["real"], "brier": _brier(p, r["real"]),
                    "o25_ok": (po >= 0.5) == r["y_o25"], "o25_brier": (po - r["y_o25"]) ** 2,
                    "btts_ok": (pb >= 0.5) == r["y_btts"], "btts_brier": (pb - r["y_btts"]) ** 2})
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()
    now = datetime.now(g.TZ)
    start_year = now.year if now.month >= 7 else now.year - 1
    seasons = [start_year, start_year - 1]
    codes = [c.strip() for c in os.environ.get("BACKTEST_CODES", "PL,PD,SA,BL1,FL1,ELC,DED,PPL").split(",") if c.strip()]
    per_comp, all_rows, notes = {}, [], []

    if args.demo:
        _, finished, _ = g.demo_data(now.date())
        for code, fin in finished.items():
            rows = run_season(fin, warmup=2)
            for r in rows:
                r["comp"] = code
            per_comp[code] = {"seasons": ["démo"], **(summarize(rows) or {"n": 0})}
            all_rows += rows
    else:
        if not os.environ.get("FOOTBALL_DATA_TOKEN"):
            print("FOOTBALL_DATA_TOKEN manquant.")
            return 2
        for code in codes:
            rows_c, used = [], []
            for yr in seasons:
                try:
                    fin = g.fd(f"/competitions/{code}/matches", status="FINISHED", season=yr).get("matches", [])
                except Exception as e:  # noqa: BLE001
                    notes.append(f"{code} saison {yr} indisponible ({str(e)[:60]})")
                    continue
                rows = run_season(fin)
                for r in rows:
                    r["comp"] = code
                if rows:
                    rows_c += rows
                    used.append(yr)
                print(f"{code} {yr}: {len(rows)} pronostics testés")
            per_comp[code] = {"seasons": used, **(summarize(rows_c) or {"n": 0})}
            all_rows += rows_c

    total = summarize(all_rows)
    tuning = fit_tuning(all_rows) if all_rows else None
    if tuning and tuning.get("n", 0) >= 400:
        tuning["by_comp"] = fit_by_comp(all_rows, tuning)
    total_tuned = None
    if tuning and (tuning.get("adopted") or tuning.get("by_comp") or tuning["o25_shrink"] < 1 or tuning["btts_shrink"] < 1):
        total_tuned = summarize(retune_rows(all_rows, tuning))
    if tuning:
        print("Réglages trouvés :", {k: v for k, v in tuning.items() if k not in ("why", "by_comp")})
        for code, v in (tuning.get("by_comp") or {}).items():
            print(f"  prudence {code} : {v['lam']}")
    out = {"version": 1, "demo": args.demo, "generated_at": now.isoformat(timespec="seconds"),
           "total": total, "tuning": tuning, "total_tuned": total_tuned, "competitions": per_comp,
           "notes": notes + ["Test sans les cotes réelles : aucun calcul de gain possible.",
                             "Chaque match est prédit uniquement avec les matchs précédents (walk-forward)."]}
    g.DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTFILE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if total_tuned:
        print(f"Après réglage : 1X2 {total_tuned['acc_1x2']:.1%} | Brier {total_tuned['brier_1x2']} (avant {total['brier_1x2']}) "
              f"| +2,5 {total_tuned['brier_o25']} (avant {total['brier_o25']}) | BTTS {total_tuned['brier_btts']} (avant {total['brier_btts']})")
    if total:
        print(f"Total : {total['n']} matchs | 1X2 {total['acc_1x2']:.1%} (toujours domicile {total['acc_always_home']:.1%}) "
              f"| Brier {total['brier_1x2']} (naïf {total['brier_1x2_naif']}) | +2,5 buts {total['acc_o25']:.1%} "
              f"| BTTS {total['acc_btts']:.1%}")
    else:
        print("Pas assez de données pour un test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
