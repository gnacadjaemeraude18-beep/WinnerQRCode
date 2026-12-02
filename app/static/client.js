"use strict";
// Écran du client : menu → paiement → suivi. Tout passe par l'API ; aucun compte, la carte scannée suffit.

const $ = (id) => document.getElementById(id);
const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;   // le défilement doux respecte ce réglage
const fcfa = (n) => n.toLocaleString("fr-FR") + " F";
const hour = (utc) => new Date(utc.replace(" ", "T") + "Z").toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

let session = null, groups = [], menu = [], orders = [];
let view = "menu", cart = {}, payChoice = "cash", note = null;
const codes = {}, errors = {}, armed = {};   // code tapé, erreur et « annuler ? » en cours, par commande
const STEPS = [["payee", "Payée"], ["en_preparation", "En préparation"], ["prete", "Prête"], ["servie", "Servie"]];

async function call(path, body) {
  let r;
  try {
    r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (e) { throw new Error("Pas de connexion. Vérifiez votre réseau et réessayez."); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Une erreur est survenue. Réessayez.");
  return data;
}

const cartLines = () => menu.filter((d) => cart[d.id]).map((d) => ({ item_id: d.id, qty: cart[d.id], name: d.name, price: d.price }));
const cartTotal = () => cartLines().reduce((a, l) => a + l.price * l.qty, 0);
const cartCount = () => cartLines().reduce((a, l) => a + l.qty, 0);
const active = () => orders.filter((o) => o.status !== "servie");

function setCart(id, delta) { cart[id] = Math.max(0, Math.min(20, (cart[id] || 0) + delta)); if (!cart[id]) delete cart[id]; note = null; render(); }

// ---------- écrans ----------
function dishRow(d) {
    const row = el("div", "dish");
    if (d.photo) { const p = el("img", "pic"); p.src = d.photo; p.alt = ""; p.width = 92; p.height = 92; p.loading = "lazy"; row.append(p); }
    else { const ph = el("div", "pic ph", d.name.trim().charAt(0).toUpperCase()); ph.setAttribute("aria-hidden", "true"); row.append(ph); }
    const info = el("div", "info"); info.append(el("div", "name", d.name));
    if (d.description) info.append(el("div", "desc", d.description));
    const foot = el("div", "foot"), st = el("div", "stepper");
    const plus = el("button", "", "+"); plus.type = "button"; plus.setAttribute("aria-label", `Ajouter ${d.name}`); plus.onclick = () => setCart(d.id, 1);
    if (cart[d.id]) {   // tant que le plat n'est pas choisi, un seul bouton : « + »
      const minus = el("button", "ghost", "−"); minus.type = "button"; minus.setAttribute("aria-label", `Retirer ${d.name}`); minus.onclick = () => setCart(d.id, -1);
      st.append(minus, el("span", "qty", String(cart[d.id])));
    }
    st.append(plus);
    foot.append(el("div", "price", fcfa(d.price)), st); info.append(foot); row.append(info);
    return row;
}

function menuView() {
  const box = el("div", "stack loose");
  if (!menu.length) box.append(el("p", "muted", "Le menu n'est pas encore disponible. Demandez de l'aide au personnel."));
  groups.forEach((g, i) => {
    const sec = el("section", "group"); sec.id = `cat-${i}`;
    sec.append(el("h2", "", g.name || "Menu"));
    for (const d of g.items) sec.append(dishRow(d));
    box.append(sec);
  });
  return box;
}

// Barre des catégories (dans l'en-tête) : un appui fait défiler jusqu'à la section.
function renderCats() {
  const bar = $("cats");
  if (view !== "menu" || groups.length < 2) { bar.hidden = true; return; }
  bar.hidden = false; bar.replaceChildren();
  groups.forEach((g, i) => {
    const b = el("button", "", g.name || "Menu"); b.type = "button"; b.dataset.i = i; b.setAttribute("aria-current", i === activeCat ? "true" : "false");
    b.onclick = () => { activeCat = i; document.getElementById(`cat-${i}`).scrollIntoView({ behavior: REDUCED() ? "auto" : "smooth", block: "start" }); renderCats(); };
    bar.append(b);
  });
}
let activeCat = 0;
function trackCats() {   // met en avant la catégorie qu'on est en train de lire
  if (view !== "menu" || groups.length < 2) return;
  let cur = 0;
  groups.forEach((_, i) => { const e = document.getElementById(`cat-${i}`); if (e && e.getBoundingClientRect().top < 110) cur = i; });
  if (cur !== activeCat) { activeCat = cur; renderCats(); const b = $("cats").children[cur]; if (b && b.scrollIntoView) b.scrollIntoView({ inline: "center", block: "nearest", behavior: REDUCED() ? "auto" : "smooth" }); }
}
window.addEventListener("scroll", trackCats, { passive: true });

function payView() {
  const box = el("div", "stack");
  box.append(el("h2", "", "Votre commande"));
  const card = el("div", "card"); const ul = el("ul", "lines");
  for (const l of cartLines()) { const li = el("li"); li.append(el("span", "", `${l.qty}× ${l.name}`), el("span", "", fcfa(l.price * l.qty))); ul.append(li); }
  const total = el("div", "total"); total.append(el("span", "", "Total"), el("span", "", fcfa(cartTotal())));
  card.append(ul, total); box.append(card);

  box.append(el("h2", "", "Comment payez-vous ?"));
  const options = [["cash", "En espèces", "Vous payez à la caisse. Le caissier vous donne un code à taper ici."]];
  if (session.mobile_money) options.push(["mobile_money", "Mobile Money", "Vous payez avec votre téléphone (MTN, Moov, Celtiis)."]);
  if (!options.some((o) => o[0] === payChoice)) payChoice = "cash";
  for (const [value, title, text] of options) {
    const label = el("label", "choice"); const input = el("input"); input.type = "radio"; input.name = "pay"; input.value = value;
    input.checked = payChoice === value; input.onchange = () => { payChoice = value; render(); };
    const t = el("div"); t.append(el("b", "", title), el("span", "", text)); label.append(input, t); box.append(label);
  }
  if (note) box.append(el("div", "note bad", note));
  const go = el("button", "", `Commander pour ${fcfa(cartTotal())}`); go.type = "button";
  go.onclick = async () => {
    go.disabled = true; note = null;
    try {
      await call("/api/orders", { lines: cartLines().map((l) => ({ item_id: l.item_id, qty: l.qty })), payment: payChoice });
      cart = {}; await refreshOrders(true); view = "orders"; note = { text: "Commande envoyée. Suivez-la ici.", ok: true };
      setTimeout(() => { if (note && note.ok) { note = null; softRender(); } }, 5000);   // le message s'efface tout seul
    } catch (e) { note = e.message; }
    render();
  };
  const back = el("button", "ghost", "Modifier ma commande"); back.type = "button"; back.onclick = () => { view = "menu"; note = null; render(); };
  box.append(go, back);
  return box;
}

function statusBlock(o) {
  const s = el("div", "status");
  if (o.status === "en_attente_paiement") {
    if (o.payment === "cash" && !o.cash_received) {
      s.append(el("b", "", "À payer à la caisse"),
        el("span", "", `Allez à la caisse avec votre carte n°${o.card_number} et donnez ${fcfa(o.total)} en espèces. Le caissier vous donnera un code à taper ici.`));
    } else if (o.payment === "cash") {
      s.classList.add("go");
      s.append(el("b", "", "Entrez votre code"), el("span", "", "Le caissier a pris votre paiement. Tapez le code qu'il vient de vous donner."));
      const form = el("form", "codeform"); const input = el("input"); input.value = codes[o.id] || "";
      input.maxLength = 8; input.autocomplete = "off"; input.spellcheck = false; input.setAttribute("autocapitalize", "characters");
      input.setAttribute("aria-label", "Code donné par le caissier"); input.placeholder = "CODE";
      input.oninput = () => { codes[o.id] = input.value; };
      const ok = el("button", "", "Valider"); ok.type = "submit";
      form.append(input, ok);
      form.onsubmit = async (e) => {
        e.preventDefault(); ok.disabled = true; errors[o.id] = null;
        try { await call(`/api/orders/${o.id}/confirm-cash`, { code: input.value }); delete codes[o.id]; await refreshOrders(true); }
        catch (err) { errors[o.id] = err.message; }
        render();
      };
      s.append(form);
      if (errors[o.id]) s.append(el("div", "err", errors[o.id]));
    } else {
      s.append(el("b", "", "Paiement Mobile Money"));
      if (session.simulation) {
        s.append(el("span", "", "Mode test : aucun vrai paiement n'est fait."));
        const sim = el("button", "", "Simuler le paiement"); sim.type = "button";
        sim.onclick = async () => { sim.disabled = true; try { await call(`/api/dev/pay/${o.id}`, {}); await refreshOrders(true); } catch (e) { errors[o.id] = e.message; } render(); };
        s.append(sim);
      } else if (o.payment_started) {
        // Le client a déjà ouvert la page de paiement : on vérifie pour lui, il n'a rien à faire de plus.
        s.append(el("span", "", "Paiement en cours de vérification. Si vous avez payé, patientez quelques secondes : votre commande partira en cuisine toute seule."));
        if (o.pay_url) {
          const again = el("a", "inline-link", "Reprendre le paiement"); again.href = o.pay_url;
          s.append(el("br"), again);
        }
      } else {
        s.append(el("span", "", "Vous allez être envoyé sur la page de paiement sécurisée de votre opérateur. Votre commande partira en cuisine dès que le paiement sera confirmé."));
        const go = el("button", "", `Payer ${fcfa(o.total)} avec Mobile Money`); go.type = "button";
        go.onclick = async () => {
          go.disabled = true; errors[o.id] = null;
          try { const r = await call(`/api/orders/${o.id}/pay-mobile`, {}); if (r.pay_url) { window.location.href = r.pay_url; return; } }
          catch (e) { errors[o.id] = e.message; }
          render();
        };
        s.append(go);
        if (errors[o.id]) s.append(el("div", "err", errors[o.id]));
      }
    }
    return s;
  }
  s.classList.add("go");
  const text = { payee: ["Payée", "Votre commande est envoyée en cuisine."], en_preparation: ["En préparation", "La cuisine prépare votre commande."],
    prete: ["Prête !", session.service_mode === "comptoir"
      ? `Venez la récupérer au comptoir avec votre carte n°${o.card_number}.`
      : `On vous l'apporte à votre table (carte n°${o.card_number}).`], servie: ["Servie", "Bon appétit !"] }[o.status];
  s.append(el("b", "", text[0]), el("span", "", text[1]));
  return s;
}

function orderCard(o) {
  const card = el("div", "card order");
  const head = el("div", "head"); head.append(el("b", "", `Commande n°${o.id}`), el("span", "muted small", hour(o.created_at)));
  const ul = el("ul", "lines");
  for (const l of o.lines) { const li = el("li"); li.append(el("span", "", `${l.qty}× ${l.name}`), el("span", "muted", fcfa(l.price * l.qty))); ul.append(li); }
  const total = el("div", "total"); total.append(el("span", "", "Total"), el("span", "", fcfa(o.total)));
  card.append(head, ul, total, statusBlock(o));

  if (o.status !== "en_attente_paiement") {
    const idx = STEPS.findIndex((x) => x[0] === o.status); const steps = el("ol", "steps");
    STEPS.forEach(([, label], i) => steps.append(el("li", i < idx ? "done" : i === idx ? "done now" : "", label)));
    card.append(steps);
  }
  if (o.can_cancel) {
    const actions = el("div", "actions");
    if (session.mobile_money) {
      const other = o.payment === "cash" ? "mobile_money" : "cash";
      const sw = el("button", "link", other === "cash" ? "Payer en espèces plutôt" : "Payer par Mobile Money plutôt"); sw.type = "button";
      sw.onclick = async () => { try { await call(`/api/orders/${o.id}/payment`, { payment: other }); await refreshOrders(true); } catch (e) { errors[o.id] = e.message; } render(); };
      actions.append(sw);
    }
    const cancel = el("button", "link danger", armed[o.id] ? "Confirmer l'annulation ?" : "Annuler la commande"); cancel.type = "button";
    cancel.onclick = async () => {
      if (!armed[o.id]) { armed[o.id] = true; render(); setTimeout(() => { armed[o.id] = false; render(); }, 4000); return; }
      try { await call(`/api/orders/${o.id}/cancel`, {}); delete armed[o.id]; await refreshOrders(true); } catch (e) { errors[o.id] = e.message; }
      render();
    };
    actions.append(cancel); card.append(actions);
    if (errors[o.id] && o.payment !== "cash") card.append(el("div", "err", errors[o.id]));
  }
  return card;
}

function ordersView() {
  const box = el("div", "stack");
  box.append(el("h2", "", "Mes commandes"));
  if (note && note.ok) box.append(el("div", "note", note.text));
  if (!orders.length) {
    box.append(el("p", "muted", "Vous n'avez pas encore de commande."));
    const b = el("button", "", "Voir le menu"); b.type = "button"; b.onclick = () => { view = "menu"; render(); }; box.append(b);
  }
  for (const o of orders) box.append(orderCard(o));
  if (orders.length) { const more = el("button", "ghost", "Commander autre chose"); more.type = "button"; more.onclick = () => { view = "menu"; note = null; render(); }; box.append(more); }
  return box;
}

// ---------- affichage ----------
function render() {
  const main = $("main");
  main.replaceChildren(view === "menu" ? menuView() : view === "pay" ? payView() : ordersView());
  renderCats();
  $("tab-menu").setAttribute("aria-current", view === "orders" ? "false" : "page");
  $("tab-orders").setAttribute("aria-current", view === "orders" ? "page" : "false");
  const n = active().length; $("badge").hidden = !n; $("badge").textContent = n;
  const bar = $("cartbar");
  if (view === "menu" && cartCount()) {
    bar.hidden = false; bar.replaceChildren();
    const b = el("button"); b.type = "button";
    const cnt = el("span", "cnt", String(cartCount())); cnt.setAttribute("aria-hidden", "true");
    b.append(cnt, el("span", "", "Voir ma commande"), el("span", "tot", fcfa(cartTotal())));
    b.setAttribute("aria-label", `Voir ma commande, ${cartCount()} plat${cartCount() > 1 ? "s" : ""}, ${fcfa(cartTotal())}`);
    b.onclick = () => { view = "pay"; note = null; render(); window.scrollTo(0, 0); }; bar.append(b);
  } else bar.hidden = true;
}

// Redessine sans couper une saisie en cours (le code du caissier, par exemple).
function softRender() { if (!(document.activeElement && document.activeElement.tagName === "INPUT")) render(); }

let lastSeen = "";
async function refreshOrders(force) {
  const next = await call("/api/my-orders");
  const key = JSON.stringify(next);
  if (key === lastSeen && !force) return;
  const justReady = next.some((o) => o.status === "prete" && orders.find((x) => x.id === o.id && x.status !== "prete"));
  lastSeen = key; orders = next;
  if (justReady && navigator.vibrate) navigator.vibrate(200);   // « votre plat est prêt »
  if (!force && document.activeElement && document.activeElement.tagName === "INPUT" && view === "orders") return;  // ne pas couper la saisie du code
  render();
}

// Les couleurs du restaurant : le serveur a déjà vérifié les contrastes, clair et sombre.
function applyTheme(t) {
  const vars = (k) => `--accent:${k.accent};--accent-fg:${k.accent_fg};--accent-soft:${k.accent_soft};`;
  const st = document.createElement("style");
  st.textContent = `:root{${vars(t.light)}}@media (prefers-color-scheme: dark){:root{${vars(t.dark)}}}`;
  document.head.append(st);
  $("themecolor").content = t.light.accent;
}

function fatal(text) { $("main").replaceChildren(el("p", "center", text)); }

(async function start() {
  try { session = await call("/api/client/session"); }
  catch (e) { fatal("Scannez de nouveau le QR code de votre carte pour commander."); return; }
  $("restaurant").textContent = session.restaurant; $("card").textContent = `Carte ${session.card}`; document.title = session.restaurant;
  applyTheme(session.theme);
  $("welcome").textContent = session.service_mode === "comptoir" ? "Commandez ici, puis récupérez votre commande au comptoir." : "Commandez depuis votre table : on vous apporte tout.";
  for (const label of ["Espèces", ...(session.mobile_money ? ["Mobile Money"] : [])]) $("accepts").append(el("li", "", label));
  if (session.logo) { const l = $("logo"); l.src = session.logo; l.hidden = false; }
  try { const [m, o] = await Promise.all([call("/api/client/menu"), call("/api/my-orders")]); groups = m.categories; orders = o; menu = groups.flatMap((g) => g.items); }
  catch (e) { fatal(e.message); return; }
  lastSeen = JSON.stringify(orders); $("nav").hidden = false;
  $("tab-menu").onclick = () => { view = "menu"; note = null; render(); };
  $("tab-orders").onclick = () => { view = "orders"; note = null; render(); };
  if (active().length) view = "orders";   // il revient sur une commande en cours : on la lui montre
  render();
  setInterval(() => { if (!document.hidden) refreshOrders().catch(() => {}); }, 3000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshOrders().catch(() => {}); });
})();
