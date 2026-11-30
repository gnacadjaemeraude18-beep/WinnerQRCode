// Caisse : on encaisse les espèces, le code s'affiche, on le donne au client, qui le tape sur son téléphone.
let note = "";

async function post(path) { return api(path, { method: "POST" }); }

async function receive(o, btn) {
  if (!btn.dataset.armed) {  // deux clics : « Encaisser » puis « Confirmer », pour ne pas se tromper de carte
    btn.dataset.armed = "1"; btn.textContent = `Confirmer : ${fcfa(o.total)} reçus ?`; btn.className = "confirm";
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = "Encaisser"; btn.className = ""; } }, 4000);
    return;
  }
  delete btn.dataset.armed;  // la confirmation est faite : l'écran peut se rafraîchir
  btn.disabled = true;
  try { await post(`/api/cashier/${o.id}/receive`); note = ""; } catch (e) { note = e.message; }  // ex. « Déjà encaissée par Koffi »
  await load().catch(() => {});
}

async function newCode(o, btn) {
  btn.disabled = true;
  try { await post(`/api/cashier/${o.id}/new-code`); note = ""; } catch (e) { note = e.message; }
  await load().catch(() => {});
}

async function undo(o, btn) {
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1"; btn.textContent = "Confirmer l'annulation ?";
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = "Annuler l'encaissement"; } }, 4000);
    return;
  }
  delete btn.dataset.armed; btn.disabled = true;
  try { await post(`/api/cashier/${o.id}/undo-receive`); note = ""; } catch (e) { note = e.message; }
  await load().catch(() => {});
}

function card(o) {
  const c = el("div", "card");
  c.append(el("h2", "", `Carte ${o.card_number}`), el("div", "", fcfa(o.total)));
  if (!o.code) {
    c.append(el("div", "muted", `Commandée il y a ${minutesSince(o.created_at)} min`));
    const b = el("button", "", "Encaisser"); b.onclick = () => receive(o, b); c.append(b);
  } else {
    c.append(el("div", "muted", `Encaissé par ${o.received_by}`));
    c.append(el("div", "muted", "Donnez ce code au client, il le tape sur son téléphone :"));
    c.append(el("div", "bigcode", o.code.split("").join(" ")));
    c.append(el("div", "muted", "En attente de sa saisie…"));
    const row = el("div"); row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap";
    const b = el("button", "small", "Nouveau code"); b.onclick = () => newCode(o, b); row.append(b);
    if (o.can_undo) {  // erreur de clic : deux clics aussi, pour ne pas annuler par erreur
      const u = el("button", "small danger", "Annuler l'encaissement"); u.onclick = () => undo(o, u); row.append(u);
    }
    c.append(row);
  }
  return c;
}

async function load() {
  const orders = await api("/api/cashier/pending");
  const main = document.getElementById("main");
  if (document.querySelector("[data-armed]")) return;  // ne pas écraser une confirmation en cours
  document.getElementById("info").textContent = `${orders.length} en attente`;
  main.replaceChildren();
  if (note) { const n = el("div", "card", note); n.style.cssText = "border-color:var(--wait);margin-bottom:16px"; main.append(n); }
  if (!orders.length) { main.append(el("div", "empty", "Aucun client n'attend à la caisse")); return; }
  const grid = el("div", "grid");
  for (const o of orders) grid.append(card(o));
  main.append(grid);
}
poll(load);
