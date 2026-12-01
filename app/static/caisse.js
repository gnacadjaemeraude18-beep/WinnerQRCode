// Caisse : on encaisse les espèces, le code s'affiche, on le donne au client, qui le tape sur son téléphone.
let note = "";

async function post(path) { return api(path, { method: "POST" }); }
const ARM_MS = 4000;   // deux clics (armer, puis confirmer) pour ne pas se tromper de carte

async function receive(o, btn) {
  const label = `Encaisser ${fcfa(o.total)}`;
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1"; btn.textContent = `Confirmer : ${fcfa(o.total)} reçus ?`; btn.className = "confirm";
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = label; btn.className = ""; } }, ARM_MS);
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
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = "Annuler l'encaissement"; } }, ARM_MS);
    return;
  }
  delete btn.dataset.armed; btn.disabled = true;
  try { await post(`/api/cashier/${o.id}/undo-receive`); note = ""; } catch (e) { note = e.message; }
  await load().catch(() => {});
}

function ticket(o) {
  const t = el("article", "ticket" + (o.mine ? " mine" : ""));
  const top = el("div", "top"); top.append(el("span", "no", `Carte ${o.card_number}`),
    el("span", "wait", minutesSince(o.created_at) < 1 ? "À l'instant" : `Depuis ${minutesSince(o.created_at)} min`));
  t.append(top, el("div", "amount", fcfa(o.total)));
  if (!o.code) {
    const b = el("button", "", `Encaisser ${fcfa(o.total)}`); b.onclick = () => receive(o, b); t.append(b);
    return t;
  }
  t.append(el("div", "muted", `Encaissé par ${o.received_by}`));
  const stamp = el("div", "stamp"); stamp.append(el("div", "code", o.code.split("").join(" ")),
    el("div", "cap", "Donnez ce code au client : il le tape sur son téléphone."));
  t.append(stamp, el("div", "muted small", "En attente de sa saisie…"));
  const row = el("div", "chips");
  const again = el("button", "small", "Nouveau code"); again.onclick = () => newCode(o, again); row.append(again);
  if (o.can_undo) {  // erreur de clic : deux clics aussi, pour ne pas annuler par erreur
    const u = el("button", "small danger", "Annuler l'encaissement"); u.onclick = () => undo(o, u); row.append(u);
  }
  t.append(row);
  return t;
}

async function load() {
  const orders = await api("/api/cashier/pending");
  const main = document.getElementById("main");
  if (document.querySelector("[data-armed]")) return;  // ne pas écraser une confirmation en cours
  document.getElementById("info").textContent = orders.length ? `${orders.length} en attente` : "Personne en attente";
  main.replaceChildren();
  if (note) main.append(banner(note, "warn"));
  if (!orders.length) {
    const e = el("div", "empty"); e.append(el("b", "", "Aucun client n'attend à la caisse"), "Les clients qui choisissent de payer en espèces apparaissent ici.");
    main.append(e); return;
  }
  const grid = el("div", "tickets");
  for (const o of orders) grid.append(ticket(o));
  main.append(grid);
}
poll(load);
