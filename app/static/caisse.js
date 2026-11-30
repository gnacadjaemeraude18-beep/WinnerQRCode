let note = "";
async function cash(id, btn) {
  if (!btn.dataset.armed) {  // deux clics pour éviter une validation par erreur
    btn.dataset.armed = "1"; btn.textContent = "Confirmer l'encaissement ?"; btn.className = "confirm";
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = "Payé en espèces"; btn.className = ""; } }, 4000);
    return;
  }
  btn.disabled = true;
  try { await api(`/api/cashier/${id}/cash`, { method: "POST" }); note = ""; await load(); }
  catch (e) { note = e.message; await load().catch(() => {}); }  // ex. « Déjà encaissée par Koffi » : la liste se met à jour
}

async function load() {
  const orders = await api("/api/cashier/pending");
  const main = document.getElementById("main");
  if (document.querySelector("[data-armed]")) return;  // ne pas écraser une confirmation en cours
  document.getElementById("info").textContent = `${orders.length} en attente`;
  main.replaceChildren();
  if (note) { const n = el("div", "card", note); n.style.cssText = "border-color:var(--wait);margin-bottom:16px"; main.append(n); }
  if (!orders.length) { main.append(el("div", "empty", "Aucune commande en attente de paiement")); return; }
  const grid = el("div", "grid");
  for (const o of orders) {
    const card = el("div", "card");
    card.append(el("h2", "", `Carte ${o.card_number}`), el("div", "", fcfa(o.total)));
    card.append(el("div", "muted", `Commandée il y a ${minutesSince(o.created_at)} min`));
    const b = el("button", "", "Payé en espèces");
    b.onclick = () => cash(o.id, b);
    card.append(b);
    grid.append(card);
  }
  main.append(grid);
}
poll(load);
