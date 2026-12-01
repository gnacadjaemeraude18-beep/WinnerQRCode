// Tableau de bord du jour : uniquement les commandes payées. Le chiffre d'abord, le détail ensuite.
function table(rows) {   // rows : [[texte, "num"?, ...], ...] ; une ligne = un tableau de cellules {text, num, bar}
  const t = el("table");
  for (const cells of rows) {
    const tr = el("tr");
    for (const c of cells) {
      const td = el("td", c.num ? "num" : c.muted ? "muted" : "", c.text);
      if (c.bar !== undefined) { const b = el("span", "bar-fill"); b.style.width = `${Math.max(3, Math.round(c.bar * 100))}%`; td.append(b); }
      tr.append(td);
    }
    t.append(tr);
  }
  const wrap = el("div", "scroll"); wrap.append(t); return wrap;
}

function stat(label, value) { const s = el("div"); s.append(el("span", "muted small", label), el("b", "", value)); return s; }

async function load() {
  const d = await api("/api/dashboard");
  const main = document.getElementById("main");
  document.getElementById("info").textContent = "aujourd'hui";
  main.replaceChildren();

  if (d.awaiting_code && d.awaiting_code.length) {   // espèces prises, code pas encore tapé : à surveiller
    const w = banner("", "warn"); w.replaceChildren(el("b", "", "Espèces prises, code pas encore tapé"),
      "Le caissier a encaissé, mais le client n'a pas encore validé son code : la commande n'est pas en cuisine et n'est pas comptée.");
    w.append(table(d.awaiting_code.map((x) => [{ text: `Carte ${x.card_number}` }, { text: x.cashier }, { text: fcfa(x.total), num: true },
      { text: x.cash_received_at && minutesSince(x.cash_received_at) >= 1 ? `depuis ${minutesSince(x.cash_received_at)} min` : "à l'instant", muted: true }])));
    main.append(w);
  }

  const hero = el("section", "hero");
  hero.append(el("span", "muted", "Chiffre du jour"), el("div", "value", fcfa(d.revenue)),
    el("p", "", d.orders === 0 ? "Aucune commande payée pour l'instant." : `${d.orders} commande${d.orders > 1 ? "s" : ""} payée${d.orders > 1 ? "s" : ""} aujourd'hui.`));
  main.append(hero);

  const stats = el("div", "stats");
  stats.append(stat("Espèces", fcfa(d.by_method.cash || 0)), stat("Mobile Money", fcfa(d.by_method.mobile_money || 0)),
    stat("En attente de paiement", String(d.pending)));
  main.append(stats);

  const two = el("div", "two");
  const best = el("section", "card"); best.append(el("h2", "", "Plats les plus vendus"));
  if (!d.top_items.length) best.append(el("p", "muted", "Pas encore de vente aujourd'hui."));
  else { const max = Math.max(...d.top_items.map((i) => i.qty)); best.append(table(d.top_items.map((i) => [{ text: i.name, bar: i.qty / max }, { text: `${i.qty}×`, num: true }, { text: fcfa(i.amount), num: true }]))); }
  const cash = el("section", "card"); cash.append(el("h2", "", "Espèces par caissier"));
  if (!d.cash_by_cashier.length) cash.append(el("p", "muted", "Aucun encaissement en espèces aujourd'hui."));
  else cash.append(table(d.cash_by_cashier.map((c) => [{ text: c.name }, { text: `${c.orders} commande${c.orders > 1 ? "s" : ""}`, num: true }, { text: fcfa(c.total), num: true }])));
  two.append(best, cash); main.append(two);
}
poll(load, 10000);
