// Cuisine : un ticket par commande payée, rangé par étape. Seules les commandes PAYÉES arrivent ici.
// Le temps d'attente passe à l'ambre après 10 minutes et au rouge après 20, pour qu'on voie de loin ce qui presse.
const COLUMNS = [
  ["payee", "Nouvelles", "Commencer la préparation"],
  ["en_preparation", "En préparation", "Marquer comme prête"],
  ["prete", "Prêtes", "Marquer comme servie"],
];
const LATE_AFTER = [10, 20];

async function advance(id, btn, seen) {
  btn.disabled = true;
  try { await api(`/api/kitchen/${id}/next?seen=${encodeURIComponent(seen)}`, { method: "POST" }); await load(); }
  catch (e) {
    btn.disabled = false;
    if (e.status !== 409) { alert_note(e.message || "L'action a échoué. Réessayez."); return; }   // session expirée, réseau : on le dit
    alert_note(e.message);   // 409 : la commande a déjà avancé, on réaffiche l'état réel
    await load();
  }
}

function ticket(o, action) {
  const min = minutesSince(o.paid_at);
  const t = el("article", "ticket");
  t.dataset.late = min >= LATE_AFTER[1] ? "2" : min >= LATE_AFTER[0] ? "1" : "0";
  const top = el("div", "top"); top.append(el("span", "no", `Carte ${o.card_number}`), el("span", "wait", min < 1 ? "À l'instant" : `${min} min`));
  const ul = el("ul");
  for (const l of o.lines) { const li = el("li"); li.append(el("b", "", `${l.qty}×`), l.name); ul.append(li); }
  const b = el("button", "", action); b.onclick = () => advance(o.id, b, o.status);
  t.append(top, ul, b);
  return t;
}

async function load() {
  const orders = await api("/api/kitchen");
  const main = document.getElementById("main");
  document.getElementById("info").textContent = orders.length ? `${orders.length} en cours` : "Aucune en cours";
  main.replaceChildren();
  if (!orders.length) {
    const e = el("div", "empty"); e.append(el("b", "", "Aucune commande en attente"), "Les commandes payées apparaissent ici toutes seules.");
    main.append(e); return;
  }
  const board = el("div", "board");
  for (const [status, label, action] of COLUMNS) {
    const list = orders.filter((o) => o.status === status);
    const col = el("section", "col"); col.dataset.s = status;
    const h = el("h2", "", label); h.append(el("span", "", String(list.length))); col.append(h);
    if (!list.length) col.append(el("p", "muted small", "Rien ici pour l'instant."));
    for (const o of list) col.append(ticket(o, action));
    board.append(col);
  }
  main.append(board);
}
poll(load);
