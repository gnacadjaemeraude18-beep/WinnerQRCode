async function load() {
  const d = await api("/api/dashboard");
  const main = document.getElementById("main");
  document.getElementById("info").textContent = "aujourd'hui";
  main.replaceChildren();
  if (d.awaiting_code && d.awaiting_code.length) {   // espèces prises, code pas encore tapé : à surveiller
    const w = el("div", "card"); w.style.cssText = "border-color:var(--wait);margin-bottom:16px";
    w.append(el("h2", "", "Espèces prises, code pas encore tapé"));
    w.append(el("div", "muted small", "Le caissier a encaissé, mais le client n'a pas encore validé son code : la commande n'est pas en cuisine et n'est pas comptée."));
    const t = el("table");
    for (const x of d.awaiting_code) { const r = el("tr"); r.append(el("td", "", `Carte ${x.card_number}`), el("td", "", x.cashier), el("td", "num", fcfa(x.total)), el("td", "muted", x.cash_received_at ? `depuis ${minutesSince(x.cash_received_at)} min` : "")); t.append(r); }
    w.append(t); main.append(w);
  }
  const kpis = el("div", "kpis");
  const k = (label, value) => { const c = el("div", "card kpi"); c.append(el("span", "muted", label), el("b", "", value)); kpis.append(c); };
  k("Chiffre du jour", fcfa(d.revenue)); k("Commandes payées", String(d.orders));
  k("Espèces", fcfa(d.by_method.cash || 0)); k("Mobile Money", fcfa(d.by_method.mobile_money || 0));
  k("En attente de paiement", String(d.pending));
  main.append(kpis);
  const card = el("div", "card"); card.append(el("h2", "", "Plats les plus vendus"));
  if (!d.top_items.length) card.append(el("div", "muted", "Pas encore de vente aujourd'hui"));
  else {
    const t = el("table"); 
    for (const i of d.top_items) { const r = el("tr"); r.append(el("td", "", i.name), el("td", "num", `${i.qty}×`), el("td", "num", fcfa(i.amount))); t.append(r); }
    card.append(t);
  }
  main.append(card);
  const cc = el("div", "card"); cc.append(el("h2", "", "Espèces par caissier"));
  if (!d.cash_by_cashier.length) cc.append(el("div", "muted", "Aucun encaissement en espèces aujourd'hui"));
  else {
    const t = el("table");
    for (const c of d.cash_by_cashier) { const r = el("tr"); r.append(el("td", "", c.name), el("td", "num", `${c.orders} cmd`), el("td", "num", fcfa(c.total))); t.append(r); }
    cc.append(t);
  }
  main.append(el("div", "", ""), cc);
}
poll(load, 10000);
