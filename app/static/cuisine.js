const LABEL = { payee: "Commencer", en_preparation: "Prête", prete: "Servie" };
const NAME = { payee: "Nouvelle", en_preparation: "En préparation", prete: "Prête" };

async function advance(id, btn, seen) {
  btn.disabled = true;
  try { await api(`/api/kitchen/${id}/next?seen=${encodeURIComponent(seen)}`, { method: "POST" }); await load(); }
  catch (e) { btn.disabled = false; await load(); }
}

async function load() {
  const orders = await api("/api/kitchen");
  const main = document.getElementById("main");
  document.getElementById("info").textContent = `${orders.length} en cours`;
  main.replaceChildren();
  if (!orders.length) { main.append(el("div", "empty", "Aucune commande payée en attente")); return; }
  const grid = el("div", "grid");
  for (const o of orders) {
    const card = el("div", "card");
    card.append(el("span", `badge s-${o.status}`, NAME[o.status]));
    card.append(el("h2", "", `Carte ${o.card_number}`));
    const ul = el("ul");
    for (const l of o.lines) ul.append(el("li", "", `${l.qty}× ${l.name}`));
    card.append(ul, el("div", "muted", `Payée il y a ${minutesSince(o.paid_at)} min`));
    const b = el("button", "", LABEL[o.status]);
    b.onclick = () => advance(o.id, b, o.status);
    card.append(b);
    grid.append(card);
  }
  main.append(grid);
}
poll(load);
