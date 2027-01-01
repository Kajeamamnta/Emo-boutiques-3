/* EMO Sport - application (aucune dépendance, fonctionne hors ligne avec les dernières données) */
(() => {
  "use strict";
  const CFG = Object.assign({ DATA_URL: "" }, window.EMO_CONFIG || {});
  const PLATFORMS = ["1xBet", "Premier Bet", "Melbet", "Betika RDC", "Mamabet"];
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x) => Math.round(x * 100) + "%";
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* ignoré */ } },
  };

  let settings = Object.assign({ bankroll: 100, currency: "USD", kelly: 0.25, maxPct: 2, dailyPct: 8, minEdge: 3 }, store.get("emo_settings", {}));
  let data = null, backtest = null, tab = "top", tableCode = null, source = "";

  /* ---------- mises (Kelly fractionné, plafonné) ---------- */
  function rawStake(m) {
    const o = m.pick_odd, p = m.p[m.pick];
    if (!o || o <= 1) return 0;
    const edge = p * o - 1;
    if (edge < settings.minEdge / 100) return 0;
    const k = edge / (o - 1);
    return settings.bankroll * Math.min(settings.maxPct / 100, settings.kelly * k);
  }
  function stakeMap() {
    const top = data.matches.filter((m) => m.top);
    const raw = top.map(rawStake);
    const total = raw.reduce((a, b) => a + b, 0);
    const cap = settings.bankroll * settings.dailyPct / 100;
    const scale = total > cap && cap > 0 ? cap / total : 1;
    const step = settings.currency.toUpperCase() === "CDF" ? 100 : 0.1;
    const out = {};
    top.forEach((m, i) => { out[m.id] = Math.round(raw[i] * scale / step) * step; });
    return out;
  }
  const money = (x) => (Math.round(x * 100) / 100).toString() + " " + esc(settings.currency);
  const halfShort = (h) => h.pick === "equal" ? "répartis équitablement" : h.pick === "2h" ? "plutôt en 2e mi-temps" : "plutôt en 1re mi-temps";
  function selectionsText(list) {
    return "EMO Sport - " + (data ? data.date : "") + "\n" + list.map((m, i) =>
      (i + 1) + ". " + m.home.name + " - " + m.away.name + " (" + m.comp.name + ", " + m.kickoff + ") : " + pickLabel(m) + (m.pick_odd ? " @ " + m.pick_odd.toFixed(2) : "")).join("\n");
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise((ok, ko) => {
      const t = document.createElement("textarea");
      t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
      document.body.appendChild(t); t.select();
      try { document.execCommand("copy") ? ok() : ko(); } catch (e) { ko(e); } finally { t.remove(); }
    });
  }
  /* mise totale, gains estimés et combiné du Top 10 */
  function gainSummary(list, st) {
    if (!list.some((m) => m.pick_odd)) return '<div class="stake" style="background:#1a2233;border-color:var(--bd)">💰 Gains estimés indisponibles : aucune cote reçue. Ajoutez la clé <b>ODDS_API_KEY</b> dans les secrets GitHub (voir le README).</div>';
    const bets = list.filter((m) => m.pick_odd && st[m.id] > 0);
    if (!bets.length) return '<div class="stake" style="background:#1a2233;border-color:var(--bd)">💰 Aucune mise conseillée aujourd\'hui : aucun avantage détecté sur les cotes.</div>';
    const stake = bets.reduce((a, m) => a + st[m.id], 0);
    const back = bets.reduce((a, m) => a + st[m.id] * m.pick_odd, 0);
    const ev = bets.reduce((a, m) => a + st[m.id] * (m.p[m.pick] * m.pick_odd - 1), 0);
    const combOdd = bets.reduce((a, m) => a * m.pick_odd, 1);
    const combP = bets.reduce((a, m) => a * m.p[m.pick], 1);
    return `<div class="stake"><b>💰 Bilan estimé (${bets.length} pari${bets.length > 1 ? "s" : ""} conseillé${bets.length > 1 ? "s" : ""})</b><br>
      Mise totale : <b>${money(stake)}</b><br>
      Paris simples, si tous passent : retour <b>${money(back)}</b> · gain <b>${money(back - stake)}</b><br>
      Gain moyen attendu (selon le modèle) : <b>${ev >= 0 ? "+" : ""}${money(ev)}</b><br>
      Si vous les jouez en combiné avec la même mise : cote <b>${combOdd.toFixed(2)}</b> · retour ${money(stake * combOdd)} · chance que tout passe : <b>${(combP * 100).toFixed(1)}%</b>
      <div class="small mut" style="margin-top:6px">Estimations, pas des gains garantis. Les cotes réelles peuvent différer de celles affichées.</div></div>`;
  }

  /* ---------- petits composants ---------- */
  const pickLabel = (m) => m.pick === "home" ? "Victoire " + m.home.name : m.pick === "away" ? "Victoire " + m.away.name : "Match nul";
  const shortPick = (k) => k === "home" ? "1" : k === "draw" ? "X" : "2";
  const FL = { W: "V", D: "N", L: "D" };
  const formChips = (f) => f ? f.split("").map((c) => `<i class="f f${c}">${FL[c]}</i>`).join("") : '<span class="mut">n/d</span>';
  const crest = (u) => u ? `<img class="crest" src="${esc(u)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">` : '<span class="crest"></span>';
  const statusBadge = (m) => {
    if (m.status === "FINISHED" && m.score_real) {
      const real = m.score_real.split("-").map(Number);
      const out = real[0] > real[1] ? "home" : real[1] > real[0] ? "away" : "draw";
      return `<span class="chip ${out === m.pick ? "g" : "r"}">${out === m.pick ? "✅" : "❌"} Final ${esc(m.score_real)}</span>`;
    }
    if (["IN_PLAY", "PAUSED", "LIVE"].includes(m.status)) return `<span class="chip w">● En cours ${esc(m.score_real || "")}</span>`;
    return "";
  };
  const probBar = (p) => `<div class="bar"><span class="b1" style="width:${p.home * 100}%">${pct(p.home)}</span><span class="bx" style="width:${p.draw * 100}%">${pct(p.draw)}</span><span class="b2" style="width:${p.away * 100}%">${pct(p.away)}</span></div>`;

  function statRow(label, a, b) { return `<tr><td>${label}</td><td>${a == null ? "–" : a}</td><td>${b == null ? "–" : b}</td></tr>`; }

  function body(m, stakes) {
    const h = m.home, a = m.away;
    let html = "";
    html += `<h3>Probabilités et cotes</h3>${probBar(m.p)}
      <table><tr><th></th><th>1 ${esc(h.name)}</th><th>X</th><th>2 ${esc(a.name)}</th></tr>
      <tr><td>Probabilité</td><td>${pct(m.p.home)}</td><td>${pct(m.p.draw)}</td><td>${pct(m.p.away)}</td></tr>
      <tr><td>Modèle seul</td><td>${pct(m.p_model.home)}</td><td>${pct(m.p_model.draw)}</td><td>${pct(m.p_model.away)}</td></tr>
      ${m.p_market ? `<tr><td>Marché</td><td>${pct(m.p_market.home)}</td><td>${pct(m.p_market.draw)}</td><td>${pct(m.p_market.away)}</td></tr>` : ""}
      <tr><td>Cote juste</td><td>${m.fair_odds.home}</td><td>${m.fair_odds.draw}</td><td>${m.fair_odds.away}</td></tr>
      ${m.odds ? `<tr><td>Meilleure cote</td><td>${m.odds.best.home.odd}</td><td>${m.odds.best.draw.odd}</td><td>${m.odds.best.away.odd}</td></tr>` : ""}
      </table>`;
    if (m.odds) {
      html += `<h3>Cotes par plateforme <span class="mut small">(marge moy. ${esc(m.odds.margin)}%)</span></h3><table><tr><th>Plateforme</th><th>1</th><th>X</th><th>2</th></tr>` +
        m.odds.books.map((b) => `<tr><td>${esc(b.name)}</td><td>${b.home}</td><td>${b.draw}</td><td>${b.away}</td></tr>`).join("") + "</table>" +
        `<div class="small mut">Cotes indicatives : vérifiez la cote réelle sur votre plateforme.</div>`;
    }
    html += `<h3>Buts attendus et scores probables</h3><div class="kv">
      <div class="mut small">Buts attendus<b>${m.xg.home} - ${m.xg.away}</b></div>
      <div class="mut small">Score le plus probable<b>${esc(m.score_pred)}</b></div></div>
      <div class="small mut" style="margin-top:6px">Scores les plus fréquents : ${m.top_scores.map((s) => `${esc(s.score)} (${pct(s.p)})`).join(" · ")}</div>`;
    html += `<h3>Autres marchés</h3><div class="kv">
      <div class="mut small">+2,5 buts<b>${pct(m.markets.over25)}</b></div>
      <div class="mut small">-2,5 buts<b>${pct(m.markets.under25)}</b></div>
      <div class="mut small">Les 2 équipes marquent<b>${pct(m.markets.btts)}</b></div>
      <div class="mut small">Double chance 1X / X2 / 12<b>${pct(m.markets.dc_1x)} · ${pct(m.markets.dc_x2)} · ${pct(m.markets.dc_12)}</b></div></div>`;
    html += `<h3>Statistiques des équipes</h3><table><tr><th></th><th>${esc(h.name)}</th><th>${esc(a.name)}</th></tr>
      <tr><td>Forme (5 derniers)</td><td>${formChips(h.form)}</td><td>${formChips(a.form)}</td></tr>
      <tr><td>Forme dom. / ext.</td><td>${formChips(h.venue_form)}</td><td>${formChips(a.venue_form)}</td></tr>
      ${statRow("Points sur 5", h.pts5, a.pts5)}${statRow("Buts marqués /m (5)", h.gf5, a.gf5)}${statRow("Buts encaissés /m (5)", h.ga5, a.ga5)}
      ${statRow("Matchs joués", h.played, a.played)}${statRow("V - N - D", `${h.wins}-${h.draws}-${h.losses}`, `${a.wins}-${a.draws}-${a.losses}`)}
      ${statRow("Buts marqués /m", h.gf, a.gf)}${statRow("Buts encaissés /m", h.ga, a.ga)}
      ${statRow("Sans encaisser", h.cs_pct == null ? null : h.cs_pct + "%", a.cs_pct == null ? null : a.cs_pct + "%")}
      ${statRow("+2,5 buts", h.o25_pct == null ? null : h.o25_pct + "%", a.o25_pct == null ? null : a.o25_pct + "%")}
      ${statRow("Les 2 marquent", h.btts_pct == null ? null : h.btts_pct + "%", a.btts_pct == null ? null : a.btts_pct + "%")}</table>`;
    if (m.h2h && m.h2h.length) html += `<h3>Confrontations directes (saison)</h3>` + m.h2h.map((x) => `<div class="small">${esc(x.date)} · ${esc(x.home)} <b>${esc(x.score)}</b> ${esc(x.away)}</div>`).join("");
    const ais = Object.entries(m.ai || {});
    if (ais.length) {
      html += `<h3>Avis des IA ${m.agree != null ? `<span class="mut small">(accord ${Math.round(m.agree * ais.length)}/${ais.length})</span>` : ""}</h3>` +
        ais.map(([n, v]) => `<div class="ai"><b>${esc(n)}</b> : ${shortPick(v.pick)} · score ${esc(v.score)} · confiance ${v.confidence}/100${v.risk ? " · risque : " + esc(v.risk) : ""}<br><span class="mut">${esc(v.note)}</span></div>`).join("");
    }
    if (m.half) {
      const h2 = m.half;
      html += `<h3>Buts par mi-temps <span class="mut small">(estimation)</span></h3>
        <table><tr><th></th><th>Buts attendus</th><th>Au moins 1 but</th></tr>
        <tr><td>1re mi-temps</td><td>${h2.xg_1h}</td><td>${pct(h2.p_goal_1h)}</td></tr>
        <tr><td>2e mi-temps</td><td>${h2.xg_2h}</td><td>${pct(h2.p_goal_2h)}</td></tr></table>
        <div class="small">Plus de buts en 1re mi-temps : ${pct(h2.p_more_1h)} · en 2e : ${pct(h2.p_more_2h)} · autant : ${pct(h2.p_equal)}.<br>Les buts devraient tomber <b>${halfShort(h2)}</b>.</div>
        <div class="small mut">Basé sur les ${h2.samples} derniers matchs des deux équipes. Simple estimation statistique.</div>`;
    }
    html += `<h3>Analyse</h3><div>${esc(m.note)}</div><div class="small mut" style="margin-top:6px">Fiabilité des données : ${esc(m.data_quality)}</div>`;
    const s = stakes[m.id];
    if (m.top) {
      html += s > 0
        ? `<div class="stake">💰 Mise suggérée : <b>${money(s)}</b> <span class="small mut">(${(s / settings.bankroll * 100).toFixed(1)}% du capital · avantage estimé ${m.edge >= 0 ? "+" : ""}${Math.round(m.edge * 100)}%)</span><br>Si le pari passe : retour <b>${money(s * m.pick_odd)}</b> · gain <b>${money(s * (m.pick_odd - 1))}</b></div>`
        : `<div class="stake" style="background:#1a2233;border-color:var(--bd)">💰 Pas de mise conseillée : aucun avantage détecté sur la cote.</div>`;
    }
    return html;
  }

  function card(m, stakes) {
    const s = stakes[m.id];
    return `<details class="card"><summary>
      <div class="row">${m.top ? `<span class="rk">${m.top}</span>` : ""}
        <div class="grow teams"><div>${crest(m.home.crest)}${esc(m.home.name)}</div><div>${crest(m.away.crest)}${esc(m.away.name)}</div></div>
        <div class="meta">${esc(m.comp.name)}<br><b>${esc(m.kickoff)}</b></div></div>
      <div class="pick"><span class="pk">🎯 ${esc(pickLabel(m))}</span>
        ${m.pick_odd ? `<span class="chip">@ ${m.pick_odd.toFixed(2)}</span>` : `<span class="chip">cote juste ${m.fair_odds[m.pick]}</span>`}
        <span class="chip">${pct(m.p[m.pick])}</span><span class="chip">score ${esc(m.score_pred)}</span>
        ${m.half ? `<span class="chip">⏱ buts ${halfShort(m.half)}</span>` : ""}
        <span class="chip">confiance ${m.confidence}/100</span>${statusBadge(m)}
        ${m.top && s > 0 ? `<span class="chip g">💰 ${money(s)}</span>` : ""}</div>
      ${probBar(m.p)}</summary><div class="body">${body(m, stakes)}</div></details>`;
  }

  /* ---------- onglets ---------- */
  function viewTop() {
    const list = data.matches.filter((m) => m.top).sort((a, b) => a.top - b.top);
    if (!list.length) return '<div class="empty">Aucun match analysé aujourd\'hui.<br>Revenez demain ou actualisez.</div>';
    const st = stakeMap();
    const total = Object.values(st).reduce((a, b) => a + b, 0);
    return `<h2>Les ${list.length} meilleurs matchs</h2>` + list.map((m) => card(m, st)).join("") +
      gainSummary(list, st) +
      `<div class="stake">Total des mises suggérées aujourd'hui : <b>${money(total)}</b> sur un capital de ${money(settings.bankroll)}</div>` +
      `<button id="copySel" class="btn">📋 Copier les ${list.length} sélections</button>
       <div class="small mut" style="margin:6px 2px">Collez-les ensuite dans la plateforme de votre choix : chaque plateforme génère elle-même son code de pari.</div>` + footer();
  }
  function viewAll() {
    if (!data.matches.length) return '<div class="empty">Aucun match.</div>';
    const st = stakeMap();
    const by = {};
    data.matches.slice().sort((a, b) => a.kickoff_iso.localeCompare(b.kickoff_iso)).forEach((m) => { (by[m.comp.name] = by[m.comp.name] || []).push(m); });
    return Object.entries(by).map(([n, ms]) => `<h2>${esc(n)}</h2>` + ms.map((m) => card(m, st)).join("")).join("") + footer();
  }
  function viewTables() {
    const codes = Object.keys(data.tables || {});
    if (!codes.length) return '<div class="empty">Pas de classement disponible aujourd\'hui.</div>';
    if (!tableCode || !data.tables[tableCode]) tableCode = codes[0];
    const t = data.tables[tableCode];
    return `<div class="chips">${codes.map((c) => `<button data-code="${esc(c)}" class="${c === tableCode ? "on" : ""}">${esc(data.tables[c].name)}</button>`).join("")}</div>
      <table><tr><th>#</th><th>Équipe</th><th>J</th><th>V</th><th>N</th><th>D</th><th>Diff</th><th>Pts</th></tr>` +
      t.rows.map((r) => `<tr><td>${r.pos}</td><td>${esc(r.team)} <span style="white-space:nowrap">${formChips(r.form)}</span></td><td>${r.p}</td><td>${r.w}</td><td>${r.d}</td><td>${r.l}</td><td>${r.gd > 0 ? "+" : ""}${r.gd}</td><td><b>${r.pts}</b></td></tr>`).join("") +
      `</table><div class="small mut" style="margin-top:8px">Classement calculé sur les matchs joués de la saison.</div>`;
  }
  const signed = (x) => (x >= 0 ? "+" : "") + x;
  const rate = (o) => (o && o.n ? `${o.ok}/${o.n} (${Math.round(100 * o.ok / o.n)}%)` : "–");
  const pc1 = (x) => (x == null ? "–" : (x * 100).toFixed(1) + "%");
  const CAL = { "0": "< 40%", "40": "40-50%", "50": "50-60%", "60": "60-70%", "70": "70% et +" };

  function viewBilan() {
    const s = data.stats || {}, b = data.bilan;
    let html = "";
    if (s.all && s.all.n) {
      html += `<h2>Résultats réels depuis le début (${s.days} jour${s.days > 1 ? "s" : ""})</h2><div class="kv">
        <div class="mut small">Top 10 · issue 1X2<b>${rate(s.top)}</b></div>
        <div class="mut small">Top 10 · gain (mise fixe 1 u)<b>${signed(s.top.units)} u</b></div>
        <div class="mut small">Tous les matchs · 1X2<b>${rate(s.all)}</b></div>
        <div class="mut small">+2,5 / -2,5 buts<b>${rate(s.ou25)}</b></div>
        <div class="mut small">Les 2 équipes marquent<b>${rate(s.btts)}</b></div>
        <div class="mut small">Score de Brier 1X2<b>${s.brier == null ? "–" : s.brier.toFixed(3)}</b></div></div>
        <div class="small mut" style="margin-top:6px">Brier : plus c'est bas, mieux c'est (0,667 = pronostic au hasard).</div>`;
      const ais = Object.keys(s.ai || {}).filter((k) => s.ai[k].n);
      if (ais.length) {
        html += `<h3 style="font-size:12.5px;color:var(--mut);text-transform:uppercase;margin:14px 0 6px">Fiabilité réelle des IA</h3>
          <table><tr><th>Source</th><th>Pronostics corrects</th></tr><tr><td>Modèle statistique seul</td><td><b>${rate(s.all)}</b></td></tr>` +
          ais.map((k) => `<tr><td>${esc(k)}</td><td><b>${rate(s.ai[k])}</b></td></tr>`).join("") + "</table>" +
          `<div class="small mut" style="margin-top:4px">Une IA ne pèse davantage dans le classement que si elle fait mieux que le modèle sur la durée.</div>`;
      }
      const keys = Object.keys(CAL).filter((k) => s.calib && s.calib[k]);
      if (keys.length) {
        html += `<h3 style="font-size:12.5px;color:var(--mut);text-transform:uppercase;margin:14px 0 6px">Fiabilité des probabilités annoncées</h3>
          <table><tr><th>Annoncé</th><th>Matchs</th><th>Moyenne annoncée</th><th>Réalisé</th></tr>` +
          keys.map((k) => { const c = s.calib[k]; return `<tr><td>${CAL[k]}</td><td>${c[0]}</td><td>${Math.round(100 * c[2] / c[0])}%</td><td><b>${Math.round(100 * c[1] / c[0])}%</b></td></tr>`; }).join("") + "</table>";
      }
    }
    if (b) {
      html += `<h2>Dernier bilan : ${esc(b.date)}</h2><div class="kv"><div class="mut small">Top 10 corrects<b>${b.correct}/${b.played}</b></div><div class="mut small">Gain du jour<b>${signed(b.units)} u</b></div></div>` +
        b.items.map((i) => `<div class="card" style="padding:10px 12px">${i.ok ? "✅" : "❌"} ${esc(i.home)} <b>${esc(i.score_real)}</b> ${esc(i.away)} <span class="mut small">· prévu ${esc(i.score_pred)} · +2,5 ${i.ou25_ok ? "✅" : "❌"} · 2 marquent ${i.btts_ok ? "✅" : "❌"}</span></div>`).join("");
    }
    if (!html) html = '<div class="empty">Le bilan réel apparaîtra dès demain, quand les premiers matchs seront terminés.</div>';
    html += viewBacktest();
    return html + `<div class="warn">Les résultats passés ne garantissent pas les résultats futurs. Suivez ce bilan au moins un mois avant de miser de l'argent réel.</div>`;
  }

  function viewBacktest() {
    const t = backtest && backtest.total;
    if (!t) return `<h2>Test sur le passé</h2><div class="card" style="padding:12px"><span class="small mut">Pas encore exécuté. Dans GitHub : Actions > « Backtest EMO Sport » > Run workflow.</span></div>`;
    let h = `<h2>Test sur le passé${backtest.demo ? " (démo)" : ""}</h2><div class="small mut">${t.n} matchs rejoués, le modèle ne voyant que les matchs précédents.</div><div class="kv" style="margin-top:6px">
      <div class="mut small">Issue 1X2<b>${pc1(t.acc_1x2)}</b></div>
      <div class="mut small">Toujours « domicile »<b>${pc1(t.acc_always_home)}</b></div>
      <div class="mut small">Brier 1X2 (modèle / naïf)<b>${t.brier_1x2} / ${t.brier_1x2_naif}</b></div>
      <div class="mut small">+2,5 buts<b>${pc1(t.acc_o25)}</b></div>
      <div class="mut small">Les 2 marquent<b>${pc1(t.acc_btts)}</b></div>
      <div class="mut small">Brier +2,5 (modèle / naïf)<b>${t.brier_o25} / ${t.brier_o25_naif}</b></div></div>`;
    if (t.thresholds && t.thresholds.length) h += `<table style="margin-top:10px"><tr><th>Confiance du modèle</th><th>Matchs</th><th>Réussite</th></tr>` +
      t.thresholds.map((x) => `<tr><td>≥ ${Math.round(x.min_p * 100)}%</td><td>${x.n}</td><td><b>${pc1(x.acc)}</b></td></tr>`).join("") + "</table>";
    if (t.calib && t.calib.length) h += `<table style="margin-top:10px"><tr><th>Annoncé</th><th>Matchs</th><th>Moy. annoncée</th><th>Réalisé</th></tr>` +
      t.calib.map((x) => `<tr><td>${esc(x.bin)}</td><td>${x.n}</td><td>${pc1(x.avg_p)}</td><td><b>${pc1(x.hit)}</b></td></tr>`).join("") + "</table>";
    const tt = backtest.total_tuned, tu = backtest.tuning;
    if (tt && tu) h += `<h3 style="font-size:12.5px;color:var(--mut);text-transform:uppercase;margin:14px 0 6px">Après réglages automatiques</h3><div class="kv">
      <div class="mut small">Brier 1X2 (avant → après)<b>${t.brier_1x2} → ${tt.brier_1x2}</b></div>
      <div class="mut small">Issue 1X2<b>${pc1(t.acc_1x2)} → ${pc1(tt.acc_1x2)}</b></div>
      <div class="mut small">Brier +2,5 (avant → après)<b>${t.brier_o25} → ${tt.brier_o25}</b></div>
      <div class="mut small">Brier 2 marquent (avant → après)<b>${t.brier_btts} → ${tt.brier_btts}</b></div></div>
      <div class="small mut" style="margin-top:4px">Le robot ajuste seul ses probabilités (nuls, excès de confiance) d'après ces ${tu.n} matchs, et ne garde un réglage que s'il améliore aussi la moitié des matchs mise de côté.</div>`;
    const CN = { PL: "Premier League", PD: "La Liga", SA: "Serie A", BL1: "Bundesliga", FL1: "Ligue 1", ELC: "Championship", DED: "Eredivisie", PPL: "Liga Portugal" };
    const sk = (v) => (v.brier_1x2_naif - v.brier_1x2) / v.brier_1x2_naif;
    const comps = Object.entries(backtest.competitions || {}).filter(([, v]) => v.n && v.brier_1x2_naif);
    if (comps.length) {
      const bc = (backtest.tuning && backtest.tuning.by_comp) || {};
      h += `<h3 style="font-size:12.5px;color:var(--mut);text-transform:uppercase;margin:14px 0 6px">Fiabilité par compétition</h3>
        <table><tr><th>Compétition</th><th>Matchs</th><th>Réussite</th><th>Mieux que le hasard</th><th>Prudence</th></tr>` +
        comps.sort((a, b) => sk(b[1]) - sk(a[1])).map(([c, v]) => `<tr><td>${esc(CN[c] || c)}</td><td>${v.n}</td><td>${pc1(v.acc_1x2)}</td><td><b>${(sk(v) * 100).toFixed(1).replace(".", ",")}%</b></td><td>${bc[c] ? Math.round(bc[c].lam * 100) + "%" : "–"}</td></tr>`).join("") + "</table>" +
        `<div class="small mut" style="margin-top:4px">Plus « mieux que le hasard » est élevé, plus le modèle est fiable dans cette compétition. Quand il l'est peu, ses probabilités sont rapprochées de la moyenne de la compétition (colonne Prudence), donc ses matchs montent moins haut dans le Top.</div>`;
    }
    h += `<div class="small mut" style="margin-top:8px">Si le Brier du modèle est inférieur au naïf, il apporte une vraie information. Sans cotes historiques, aucun gain n'est calculé.</div>`;
    return h;
  }
  function viewSettings() {
    const f = (id, label, v, extra) => `<label for="${id}">${label}</label><input id="${id}" value="${esc(v)}" ${extra || ""}>`;
    return `<h2>Capital et mises</h2>
      ${f("s_bank", "Capital de référence", settings.bankroll, 'inputmode="decimal"')}
      <label for="s_cur">Devise</label><select id="s_cur"><option ${settings.currency === "USD" ? "selected" : ""}>USD</option><option ${settings.currency === "CDF" ? "selected" : ""}>CDF</option><option ${settings.currency === "EUR" ? "selected" : ""}>EUR</option></select>
      ${f("s_kelly", "Fraction de Kelly (0,25 = prudent)", settings.kelly, 'inputmode="decimal"')}
      ${f("s_max", "Mise maximale par pari (% du capital)", settings.maxPct, 'inputmode="decimal"')}
      ${f("s_day", "Total maximal par jour (% du capital)", settings.dailyPct, 'inputmode="decimal"')}
      ${f("s_edge", "Avantage minimal pour miser (%)", settings.minEdge, 'inputmode="decimal"')}
      <h2>Plateformes à Kinshasa</h2>
      <div class="card" style="padding:12px">${PLATFORMS.map((p) => `<span class="chip">${esc(p)}</span>`).join(" ")}
      <p class="small mut">Vérifiez la licence (SONAL) et les conditions de retrait avant tout dépôt. Les cotes affichées sont indicatives.</p></div>
      <h2>À propos</h2><div class="small mut">Source des données : ${esc(source || "–")}<br>Mise à jour : ${data ? esc(new Date(data.generated_at).toLocaleString("fr-FR", { timeZone: "Africa/Kinshasa" })) : "–"}<br>IA utilisées : ${data && data.models.length ? esc(data.models.join(", ")) : "aucune (modèle statistique seul)"}</div>` + footer();
  }
  function footer() {
    return `<div class="warn">⚠️ Les paris comportent un risque de perte et aucun gain n'est garanti. Réservé aux 18 ans et plus. Ne misez que ce que vous pouvez vous permettre de perdre. Les blessures et suspensions ne sont pas prises en compte par le modèle.</div>`;
  }

  /* ---------- affichage ---------- */
  function render() {
    const v = $("#view");
    if (!data) { v.innerHTML = '<div class="empty">Aucune donnée. Vérifiez votre connexion puis appuyez sur ⟳.</div>'; return; }
    const views = { top: viewTop, all: viewAll, tables: viewTables, bilan: viewBilan, settings: viewSettings };
    v.innerHTML = views[tab]();
    document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    if (tab === "tables") v.querySelectorAll(".chips button").forEach((b) => b.addEventListener("click", () => { tableCode = b.dataset.code; render(); }));
    if (tab === "settings") bindSettings();
    const cb = $("#copySel");
    if (cb) cb.addEventListener("click", () => {
      const list = data.matches.filter((m) => m.top).sort((a, b) => a.top - b.top);
      copyText(selectionsText(list)).then(() => { cb.textContent = "✅ Copié"; }, () => { cb.textContent = "Copie impossible : sélectionnez le texte à la main"; });
      setTimeout(() => { cb.textContent = "📋 Copier les " + list.length + " sélections"; }, 2500);
    });
  }
  function bindSettings() {
    const num = (id, d) => { const x = parseFloat(String($(id).value).replace(",", ".")); return isFinite(x) && x >= 0 ? x : d; };
    const save = () => {
      settings = { bankroll: Math.max(1, num("#s_bank", 100)), currency: $("#s_cur").value, kelly: Math.min(1, num("#s_kelly", 0.25)),
        maxPct: Math.min(10, num("#s_max", 2)), dailyPct: Math.min(50, num("#s_day", 8)), minEdge: num("#s_edge", 3) };
      store.set("emo_settings", settings);
    };
    ["#s_bank", "#s_cur", "#s_kelly", "#s_max", "#s_day", "#s_edge"].forEach((id) => $(id).addEventListener("change", save));
  }
  function banner(msgs) { $("#banner").innerHTML = msgs.map((m) => `<div class="${m.err ? "err" : ""}">${esc(m.t)}</div>`).join(""); }

  async function loadBacktest() {
    const urls = [];
    if (CFG.DATA_URL) urls.push(CFG.DATA_URL.replace("latest.json", "backtest.json"));
    urls.push("data/backtest.json");
    for (const u of urls) {
      try {
        const r = await fetch(u + "?t=" + Date.now(), { cache: "no-store" });
        if (!r.ok) throw new Error(r.status);
        backtest = await r.json();
        store.set("emo_bt", backtest);
        return;
      } catch (e) { /* suivant */ }
    }
    backtest = store.get("emo_bt", null);
  }

  async function load() {
    $("#subtitle").textContent = "Actualisation…";
    await loadBacktest();
    const urls = [];
    if (CFG.DATA_URL) urls.push(CFG.DATA_URL);
    urls.push("data/latest.json");
    let ok = false;
    for (const u of urls) {
      try {
        const r = await fetch(u + (u.includes("?") ? "&" : "?") + "t=" + Date.now(), { cache: "no-store" });
        if (!r.ok) throw new Error(r.status);
        data = await r.json();
        store.set("emo_cache", data);
        source = u.startsWith("http") ? "en ligne" : "site";
        ok = true;
        break;
      } catch (e) { /* essaie la source suivante */ }
    }
    const msgs = [];
    if (!ok) {
      data = store.get("emo_cache", null);
      source = "mémoire de l'appareil";
      msgs.push(data ? { t: "Hors connexion : affichage des dernières données enregistrées." } : { t: "Impossible de charger les données.", err: true });
    }
    if (data) {
      if (data.demo) msgs.push({ t: "MODE DÉMONSTRATION : données fictives. Les vrais pronostics apparaîtront après la première exécution du robot." });
      (data.notes || []).forEach((n) => msgs.push({ t: n }));
      const d = new Date(data.date + "T12:00:00Z").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
      $("#subtitle").textContent = d.charAt(0).toUpperCase() + d.slice(1);
    } else $("#subtitle").textContent = "Hors connexion";
    banner(msgs);
    render();
  }

  $("#tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { tab = b.dataset.tab; render(); window.scrollTo(0, 0); } });
  $("#refresh").addEventListener("click", load);
  if ("serviceWorker" in navigator && /^https?:$/.test(location.protocol)) navigator.serviceWorker.register("sw.js").catch(() => {});
  load();
})();
