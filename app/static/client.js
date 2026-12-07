"use strict";
// Écran du client : menu → panier (feuille du bas) → suivi. Tout passe par l'API ; aucun compte, la carte scannée suffit.

const $ = (id) => document.getElementById(id);
const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;   // le défilement doux respecte ce réglage
const num = (n) => n.toLocaleString("fr-FR").replace(/\u202f/g, "\u00a0");   // une vraie espace insécable : la police n'a pas l'espace fine
const fcfa = (n) => num(n) + "\u00a0F";
const hour = (utc) => new Date(utc.replace(" ", "T") + "Z").toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

// ---------- icônes : un seul jeu, trait de 2, coins ronds, dessinées pour ce projet (grille de 24) ----------
const SVGNS = "http://www.w3.org/2000/svg";
const ICONS = {
  plus: ["M12 5v14", "M5 12h14"], minus: ["M5 12h14"], x: ["M18 6 6 18", "M6 6l12 12"], check: ["M20 6 9 17l-5-5"],
  utensils: ["M7 3v8", "M4 3v5a3 3 0 0 0 6 0V3", "M7 11v10", "M17 21V3c-2.5 1.5-4 4.5-4 8h4"],
  receipt: ["M6 3h12v18l-3-2-3 2-3-2-3 2z", "M9 8h6", "M9 12h6"],
  bag: ["M5 8h14l-1 12H6z", "M9 8V6a3 3 0 0 1 6 0v2"],
  cash: ["M3 6h18v12H3z", "M9.5 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0", "M6.5 12h.01", "M17.5 12h.01"],
  phone: ["M8 2h8a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1z", "M11 18h2"],
  pot: ["M4 12h16v5a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z", "M2 12h2", "M20 12h2"],
  bell: ["M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z", "M10 21h4"],
  plate: ["M3 18h18", "M5 18a7 7 0 0 1 14 0", "M12 8V6", "M10 6h4"],
  glass: ["M7 3h10l-1.5 17a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1z", "M7.6 9h8.8"],
  cone: ["M7 11a5 5 0 0 1 10 0", "M7 11l5 11 5-11", "M7 11h10"],
  burger: ["M4 11a8 7 0 0 1 16 0z", "M3 15h18", "M4 19a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-1H4z"],
  store: ["M4 9l1-5h14l1 5", "M4 9a2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0", "M5 12v8h14v-8", "M10 20v-5h4v5"],
  ticket: ["M3 8a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4z", "M13 6v12"],
  drumstick: ["M10.5 13.5C7.5 10.5 8 6.5 11.5 4.5S19 3 20.5 7 19 14 15 15.5c-1.7.6-3.2-.4-4.5-2z", "M10.5 13.5 6.5 17.5", "M6.5 17.5a1.6 1.6 0 0 0-2.7-.7 1.6 1.6 0 0 0 .9 2.7 1.6 1.6 0 0 0 2.7.9 1.6 1.6 0 0 0 .7-2.7"],
  fish: ["M2 12c3-4.5 8-6 12-3.5L19 6v12l-5-2.5C10 18 5 16.5 2 12z", "M7.5 11.5h.01"],
  bowl: ["M3 11h18a8 8 0 0 1-8 8h-2a8 8 0 0 1-8-8z", "M9 21h6", "M8 7.5c0-1.5 1.5-1.5 1.5-3", "M13 7.5c0-1.5 1.5-1.5 1.5-3"],
  bottle: ["M10 2h4v4l2 3v11a2 2 0 0 1-2 2h-4a2 2 0 0 1-2-2V9l2-3z", "M8 14h8"],
  cup: ["M4 9h12v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z", "M16 10.5h1.5a2.5 2.5 0 0 1 0 5H16", "M8 3v2", "M12 3v2"],
  donut: ["M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0", "M9.5 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0", "M12 5.5v.01", "M17 8l-.01.01", "M7 8l.01.01"],
  clock: ["M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0", "M12 7v5l3 2"],
};
function svgEl(tag, attrs) { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; }
function icon(name, cls) {   // décorative : cachée aux lecteurs d'écran (le sens est toujours dit par du texte à côté)
  const s = svgEl("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false", class: "ic" + (cls ? " " + cls : "") });
  for (const d of ICONS[name]) s.append(svgEl("path", { d }));
  return s;
}
// L'icône d'un plat sans photo : d'après les mots de son nom (sans accents ni majuscules, au singulier ou au pluriel), puis sa catégorie.
// Les mots sont comparés entiers : « gâteau » ne doit pas passer pour de l'eau.
const FAMILIES = [
  ["burger", "burger sandwich hotdog pizza panini tacos shawarma wrap"],
  ["fish", "poisson capitaine thon sole carpe silure crevette gambas calamar"],
  ["drumstick", "poulet poule pintade cuisse aile brochette viande boeuf porc agouti mouton grillade braise braisee"],
  ["cone", "glace sorbet"],
  ["donut", "beignet gateau crepe donut cake cookie biscuit tarte"],
  ["bottle", "eau biere vin champagne coca fanta sprite bouteille"],
  ["cup", "cafe the chocolat tisane infusion"],
  ["glass", "jus bissap soda cocktail gingembre lait smoothie limonade"],
  ["bowl", "riz pate sauce soupe ragout haricot igname atieke attieke gboma akassa amiwo spaghetti couscous"],
];
const wordsOf = (s) => String(s || "").toLowerCase().replace(/\u0153/g, "oe").normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/[^a-z]+/).filter(Boolean)
  .map((w) => (w.length > 3 && /[sx]$/.test(w) ? w.slice(0, -1) : w));
function dishIcon(d, cat) {
  const w = wordsOf(d.name);
  for (const [ic, list] of FAMILIES) if (wordsOf(list).some((k) => w.includes(k))) return ic;
  const c = wordsOf(cat);
  if (c.includes("boisson")) return "glass";
  if (c.includes("dessert")) return "cone";
  return "plate";
}
// Une vignette : un disque de la couleur du restaurant, l'icône dessus, un sol discret en bas, quelques ronds de décor qui changent d'un plat à l'autre.
function illustration(name, seed) {
  const s = svgEl("svg", { viewBox: "0 0 160 120", class: "art", "aria-hidden": "true", focusable: "false", preserveAspectRatio: "xMidYMid slice" });
  const o = [[18, 28, 10], [142, 92, 12], [136, 30, 7], [26, 90, 8]][seed % 4], flip = seed % 2;
  s.append(svgEl("rect", { class: "floor", x: 0, y: 86, width: 160, height: 34 }),
    svgEl("circle", { class: "ring", cx: 80, cy: 60, r: 52 }), svgEl("circle", { class: "disc", cx: 80, cy: 60, r: 40 }),
    svgEl("circle", { class: "dot", cx: flip ? 160 - o[0] : o[0], cy: o[1], r: o[2] }), svgEl("circle", { class: "dot", cx: flip ? o[0] : 160 - o[0], cy: 120 - o[1], r: o[2] * .6 }));
  const g = svgEl("svg", { x: 54, y: 34, width: 52, height: 52, viewBox: "0 0 24 24" });
  for (const d of ICONS[name]) g.append(svgEl("path", { d, class: "glyph" }));
  s.append(g);
  return s;
}

let session = null, groups = [], menu = [], orders = [];
let view = "menu", cart = {}, payChoice = "cash", note = null, sheetShown = false;
const codes = {}, errors = {}, armed = {}, shown = {};   // code tapé, erreur, « annuler ? » en cours et dernier état montré, par commande
const mediaCache = {};   // la photo (ou l'illustration) de chaque plat se crée une fois : pas de clignotement quand on ajoute au panier
const STEPS = [["payee", "Payée", "check"], ["en_preparation", "En préparation", "pot"], ["prete", "Prête", "bell"], ["servie", "Servie", "plate"]];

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
const live = (text) => { $("live").textContent = text; };

function setCart(id, delta) {
  cart[id] = Math.max(0, Math.min(20, (cart[id] || 0) + delta)); if (!cart[id]) delete cart[id]; note = null;
  const d = menu.find((m) => m.id === id); if (d) live(cart[id] ? `${d.name} : ${cart[id]} dans la commande.` : `${d.name} retiré de la commande.`);
  if (!cartCount() && view === "pay") view = "menu";
  render();
}
function keyBtn(b, key) { b.dataset.k = key; return b; }
function stepper(d, flat) {
  const st = el("div", "step" + (flat ? " flat" : ""));
  const plus = el("button"); plus.type = "button"; plus.append(icon("plus")); plus.setAttribute("aria-label", `Ajouter ${d.name}`); plus.onclick = () => setCart(d.id, 1);
  keyBtn(plus, `plus-${flat ? "c" : "m"}${d.id}`);
  if (cart[d.id]) {
    const minus = el("button"); minus.type = "button"; minus.append(icon("minus")); minus.setAttribute("aria-label", `Retirer ${d.name}`); minus.onclick = () => setCart(d.id, -1);
    keyBtn(minus, `minus-${flat ? "c" : "m"}${d.id}`);
    const q = el("span", "qty", String(cart[d.id])); q.append(el("span", "sr", " dans la commande"));
    st.append(minus, q, plus);
  } else { st.classList.add("add"); st.append(plus); }
  return st;
}

// ---------- écrans ----------
function mediaFor(d, catName, big, seed) {
  if (mediaCache[d.id]) return mediaCache[d.id];
  const m = el("div", "media");
  const fallback = () => { m.replaceChildren(illustration(dishIcon(d, catName), seed)); };
  if (d.photo) {
    const p = el("img"); p.src = d.photo; p.alt = ""; p.width = big ? 640 : 320; p.height = big ? 360 : 240; p.loading = "lazy"; p.decoding = "async";
    p.onerror = fallback; m.append(p);
  } else fallback();
  return (mediaCache[d.id] = m);
}
function dishCard(d, catName, big, seed) {
  const c = el("article", "dish" + (big ? " big" : "") + (cart[d.id] ? " has" : "")); c.id = `dish-${d.id}`;
  const m = mediaFor(d, catName, big, seed);
  m.querySelectorAll(".qtybox").forEach((n) => n.remove());
  const box = el("div", "qtybox"); const st = stepper(d, false); box.append(st);
  if (big && !cart[d.id]) { st.classList.add("wide"); st.querySelector("button").append(el("span", "", "Ajouter")); }
  m.append(box);
  const body = el("div", "body"); body.append(el("h3", "name", d.name));
  if (d.description) body.append(el("p", "desc", d.description));
  const price = el("div", "price", num(d.price)); price.append(el("small", "", " F")); price.setAttribute("aria-label", fcfa(d.price));
  body.append(price); c.append(m, body);
  return c;
}

function menuView() {
  const box = el("div");
  if (!menu.length) box.append(el("p", "muted", "Le menu n'est pas encore disponible. Demandez de l'aide au personnel."));
  groups.forEach((g, i) => {
    const sec = el("section", "group"); sec.id = `cat-${i}`; sec.setAttribute("aria-labelledby", `cath-${i}`);
    const h = el("h2", "", g.name || "Menu"); h.id = `cath-${i}`; sec.append(h);
    const grid = el("div", "grid");
    g.items.forEach((d, j) => grid.append(dishCard(d, g.name, j === 0, i + j)));
    sec.append(grid); box.append(sec);
  });
  return box;
}

// Barre des catégories : un appui fait défiler jusqu'à la section.
let activeCat = 0;
function catIcon(g) { return g.items.length ? dishIcon({ name: "" }, g.name) : "plate"; }
function renderCats() {
  const bar = $("cats");
  if (view === "orders" || groups.length < 2) { bar.hidden = true; return; }
  bar.hidden = false; bar.replaceChildren();
  groups.forEach((g, i) => {
    const b = el("button"); b.type = "button"; b.append(icon(catIcon(g), "sm"), el("span", "", g.name || "Menu")); b.setAttribute("aria-current", i === activeCat ? "true" : "false");
    b.onclick = () => { activeCat = i; document.getElementById(`cat-${i}`).scrollIntoView({ behavior: REDUCED() ? "auto" : "smooth", block: "start" }); renderCats(); };
    bar.append(b);
  });
}
function trackCats() {   // met en avant la catégorie qu'on est en train de lire
  if (view === "orders" || groups.length < 2) return;
  let cur = 0;
  groups.forEach((_, i) => { const e = document.getElementById(`cat-${i}`); if (e && e.getBoundingClientRect().top < 130) cur = i; });
  if (cur !== activeCat) { activeCat = cur; renderCats(); const b = $("cats").children[cur]; if (b && b.scrollIntoView) b.scrollIntoView({ inline: "center", block: "nearest", behavior: REDUCED() ? "auto" : "smooth" }); }
}
window.addEventListener("scroll", trackCats, { passive: true });

// La feuille du panier : on relit sa commande, on change les quantités, on choisit comment payer.
function sheetView() {
  const wrap = el("div", "sheet-wrap" + (sheetShown ? "" : " fresh"));
  const scrim = el("div", "scrim"); scrim.onclick = closeSheet;
  const sh = el("section", "sheet" + (sheetShown ? "" : " fresh")); sh.setAttribute("role", "dialog"); sh.setAttribute("aria-modal", "true"); sh.setAttribute("aria-labelledby", "sheet-title"); sh.tabIndex = -1; sh.id = "sheet-box";
  sh.append(el("div", "grab"));
  const head = el("header"); const t = el("h2", "", "Ma commande"); t.id = "sheet-title";
  const x = el("button", "close"); x.type = "button"; x.append(icon("x")); x.setAttribute("aria-label", "Fermer et revenir au menu"); x.onclick = closeSheet; keyBtn(x, "close");
  head.append(t, x);
  const scroll = el("div", "scroll");
  const ul = el("ul", "cartlines");
  for (const l of cartLines()) {
    const d = menu.find((m) => m.id === l.item_id); const li = el("li"); const what = el("div", "what");
    what.append(el("b", "", l.name), el("span", "sub", fcfa(l.price * l.qty)), el("span", "unit", `${fcfa(l.price)} l'unité`));
    li.append(what, stepper(d, true)); ul.append(li);
  }
  scroll.append(ul);
  const pay = el("div"); pay.append(el("h3", "", "Comment payez-vous ?"));
  const tiles = el("div", "tiles"); tiles.setAttribute("role", "radiogroup"); tiles.setAttribute("aria-label", "Moyen de paiement");
  const options = [["cash", "En espèces", "Vous payez à la caisse, puis vous tapez le code du caissier.", "cash"]];
  if (session.mobile_money) options.push(["mobile_money", "Mobile Money", "Vous payez avec votre téléphone.", "phone"]);
  if (!options.some((o) => o[0] === payChoice)) payChoice = "cash";
  for (const [value, title, text, ic] of options) {
    const label = el("label", "tile"); const input = el("input"); input.type = "radio"; input.name = "pay"; input.value = value; keyBtn(input, `pay-${value}`);
    input.checked = payChoice === value; input.onchange = () => { payChoice = value; render(); };
    const tb = el("div", "tb"); const pic = el("span", "pic"); pic.append(icon(ic));
    const tx = el("div"); tx.append(el("b", "", title), el("span", "", text));
    const tick = el("span", "tick"); tick.append(icon("check"));
    tb.append(pic, tx, tick); label.append(input, tb); tiles.append(label);
  }
  pay.append(tiles); scroll.append(pay);
  if (note && !note.ok) { const n = el("div", "note bad"); n.setAttribute("role", "alert"); n.append(el("span", "", note)); scroll.append(n); }
  const foot = el("div", "foot"); const sum = el("div", "sum"); sum.append(el("span", "", "Total"), el("b", "", fcfa(cartTotal())));
  const go = el("button", "block", `Commander pour ${fcfa(cartTotal())}`); go.type = "button";
  go.onclick = async () => {
    go.disabled = true; note = null;
    try {
      await call("/api/orders", { lines: cartLines().map((l) => ({ item_id: l.item_id, qty: l.qty })), payment: payChoice });
      cart = {}; await refreshOrders(true); view = "orders"; note = { text: "Commande envoyée. Suivez-la ici.", ok: true }; window.scrollTo(0, 0);
      setTimeout(() => { if (note && note.ok) { note = null; softRender(); } }, 5000);   // le message s'efface tout seul
    } catch (e) { note = e.message; }
    render();
  };
  foot.append(sum, go);
  sh.append(head, scroll, foot); wrap.append(scrim, sh);
  return wrap;
}
let returnFocus = null;
function openSheet() { returnFocus = "cartbar"; view = "pay"; note = null; render(); const b = $("sheet-box"); if (b) b.focus({ preventScroll: true }); }
function closeSheet() { view = "menu"; note = null; wantFocus = returnFocus; render(); }
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && view === "pay") closeSheet(); });

// ---------- le suivi : un grand bloc par commande ----------
// Chaque état dit ce qui se passe, ce qu'il faut faire, et montre une grande icône.
function heroFor(o) {
  if (o.status === "en_attente_paiement") {
    if (o.payment === "cash" && !o.cash_received) return { icon: "store", title: "À payer à la caisse", amount: o.total,
      text: `Allez à la caisse avec la carte n°${o.card_number} et donnez ${fcfa(o.total)} en espèces.`, how: "Le caissier vous donnera un code à taper ici." };
    if (o.payment === "cash") return { icon: "ticket", title: "Entrez votre code", text: "Le caissier a pris votre paiement. Tapez le code qu'il vient de vous donner." };
    return { icon: "phone", title: "Payez en ligne", amount: o.total, text: session.simulation ? "Mode test : aucun vrai paiement n'est fait."
      : o.payment_started ? "Paiement en cours de vérification. Votre commande partira en cuisine toute seule." : "Votre commande partira en cuisine dès que le paiement sera confirmé." };
  }
  const comptoir = session.service_mode === "comptoir";
  return { payee: { icon: "check", title: "Payée", text: "Votre commande est envoyée en cuisine." },
    en_preparation: { icon: "pot", title: "En préparation", text: "La cuisine prépare votre commande.", cls: "cooking" },
    prete: { icon: "bell", title: "Prête !", cls: "ready", cardno: o.card_number,
      text: comptoir ? "Venez la récupérer au comptoir avec votre carte." : "On vous l'apporte à votre table." },
    servie: { icon: "plate", title: "Servie", text: "Bon appétit !" } }[o.status] || { icon: "clock", title: "En cours", text: "Votre commande est suivie." };
}

function heroBlock(o, h) {
  const fresh = shown[o.id] !== o.status;
  const hero = el("div", "hero" + (h.cls ? " " + h.cls : "") + (fresh ? " fresh" : ""));
  hero.append(el("div", "meta", `Commande n°${o.id}, passée à ${hour(o.created_at)}`), el("h3", "", h.title));
  const art = el("div", "art-wrap"); const ic = icon(h.icon);
  if (h.icon === "pot") for (let i = 1; i <= 3; i++) ic.append(svgEl("path", { class: `steam s${i}`, d: `M${6 + i * 3.4} 9c0-1.6 1.4-1.6 1.4-3.4` }));
  art.append(ic); hero.append(art);
  hero.append(el("p", "", h.text));
  if (h.amount) hero.append(el("div", "amount", fcfa(h.amount)));
  if (h.cardno) { const c = el("div", "cardno"); c.append(el("span", "", "Carte n°"), el("b", "", String(h.cardno))); hero.append(c); }
  return hero;
}

// Ce que le client doit faire maintenant (taper le code, payer en ligne), sous le grand bloc.
function actionBlock(o, h) {
  if (o.status !== "en_attente_paiement") return null;
  const a = el("div", "action");
  if (o.payment === "cash" && !o.cash_received) { if (h.how) a.append(el("p", "how", h.how)); return a; }
  if (o.payment === "cash") {
    const form = el("form", "codeform"); const input = el("input"); input.value = codes[o.id] || "";
    input.maxLength = 8; input.autocomplete = "off"; input.spellcheck = false; input.setAttribute("autocapitalize", "characters");
    input.setAttribute("aria-label", "Code donné par le caissier"); input.placeholder = "CODE"; input.dataset.k = `code-${o.id}`;
    input.oninput = () => { codes[o.id] = input.value; };
    const ok = el("button", "block", "Valider mon code"); ok.type = "submit";
    form.append(input, ok);
    form.onsubmit = async (e) => {
      e.preventDefault(); ok.disabled = true; errors[o.id] = null;
      try { await call(`/api/orders/${o.id}/confirm-cash`, { code: input.value }); delete codes[o.id]; await refreshOrders(true); }
      catch (err) { errors[o.id] = err.message; }
      render();
    };
    a.append(form);
    if (errors[o.id]) { const er = el("div", "err", errors[o.id]); er.setAttribute("role", "alert"); a.append(er); }
    return a;
  }
  if (session.simulation) {
    const sim = el("button", "block", "Simuler le paiement"); sim.type = "button";
    sim.onclick = async () => { sim.disabled = true; try { await call(`/api/dev/pay/${o.id}`, {}); await refreshOrders(true); } catch (e) { errors[o.id] = e.message; } render(); };
    a.append(sim);
  } else if (o.payment_started) {
    // Le client a déjà ouvert la page de paiement : on vérifie pour lui, il n'a rien à faire de plus.
    a.append(el("p", "how", "Si vous avez payé, patientez quelques secondes."));
    if (o.pay_url) { const again = el("a", "inline-link", "Reprendre le paiement"); again.href = o.pay_url; a.append(again); }
  } else {
    a.append(el("p", "how", "Vous allez être envoyé sur la page de paiement sécurisée de votre opérateur."));
    const go = el("button", "block", `Payer ${fcfa(o.total)} avec Mobile Money`); go.type = "button";
    go.onclick = async () => {
      go.disabled = true; errors[o.id] = null;
      try { const r = await call(`/api/orders/${o.id}/pay-mobile`, {}); if (r.pay_url) { window.location.href = r.pay_url; return; } }
      catch (e) { errors[o.id] = e.message; }
      render();
    };
    a.append(go);
  }
  if (errors[o.id]) { const er = el("div", "err", errors[o.id]); er.setAttribute("role", "alert"); a.append(er); }
  return a;
}

function trackBlock(o) {
  const idx = STEPS.findIndex((x) => x[0] === o.status); const t = el("ol", "track"); t.setAttribute("aria-label", "Avancement de la commande");
  STEPS.forEach(([, label, ic], i) => {
    const li = el("li", idx < 0 ? (i === 0 ? "pend" : "") : i < idx ? "done" : i === idx ? "done now" : "");
    if (i === idx) li.setAttribute("aria-current", "step");
    const dot = el("span", "dot"); dot.append(icon(ic, "sm")); li.append(dot, el("span", "", label)); t.append(li);
  });
  return t;
}

function orderCard(o) {
  const h = heroFor(o), done = o.status === "servie";
  const card = el("article", "order" + (done ? " done" : "")); card.setAttribute("aria-label", `Commande n°${o.id}`);
  if (done) {
    const dh = el("div", "donehead"); const tick = el("span", "tick"); tick.append(icon("check"));
    const tx = el("div"); tx.append(el("b", "", "Servie. Bon appétit !"), el("span", "muted small", `Commande n°${o.id}, passée à ${hour(o.created_at)}`));
    dh.append(tick, tx); card.append(dh);
  } else card.append(heroBlock(o, h));
  shown[o.id] = o.status;
  const body = el("div", "obody");
  const act = actionBlock(o, h); if (act) body.append(act);
  if (!done) body.append(trackBlock(o));
  const ul = el("ul", "lines");
  for (const l of o.lines) { const li = el("li"); li.append(el("span", "", `${l.qty}× ${l.name}`), el("span", "", fcfa(l.price * l.qty))); ul.append(li); }
  const total = el("div", "total"); total.append(el("span", "", "Total"), el("span", "", fcfa(o.total)));
  body.append(ul, total);

  if (o.can_cancel) {
    const actions = el("div", "actions");
    if (session.mobile_money) {
      const other = o.payment === "cash" ? "mobile_money" : "cash";
      const sw = el("button", "quiet", other === "cash" ? "Payer en espèces plutôt" : "Payer par Mobile Money plutôt"); sw.type = "button";
      sw.onclick = async () => { try { await call(`/api/orders/${o.id}/payment`, { payment: other }); await refreshOrders(true); } catch (e) { errors[o.id] = e.message; } render(); };
      actions.append(sw);
    }
    const cancel = el("button", "quiet danger", armed[o.id] ? "Confirmer l'annulation ?" : "Annuler la commande"); cancel.type = "button"; cancel.dataset.k = `cancel-${o.id}`;
    cancel.onclick = () => {
      if (!armed[o.id]) { armed[o.id] = true; wantFocus = `cancel-${o.id}`; render(); setTimeout(() => { armed[o.id] = false; softRender(); }, 4000); return; }
      call(`/api/orders/${o.id}/cancel`, {}).then(() => { delete armed[o.id]; return refreshOrders(true); }).catch((e) => { errors[o.id] = e.message; }).then(render);
    };
    actions.append(cancel); body.append(actions);
    if (errors[o.id] && o.payment !== "cash") { const er = el("div", "err", errors[o.id]); er.setAttribute("role", "alert"); body.append(er); }
  }
  card.append(body);
  return card;
}

function ordersView() {
  const box = el("div", "orders");
  box.append(el("h2", "", "Mes commandes"));
  if (note && note.ok) { const n = el("div", "note"); n.setAttribute("role", "status"); n.append(icon("check"), el("span", "", note.text)); box.append(n); }
  if (!orders.length) {
    const e = el("div", "empty"); const w = el("div", "art-wrap"); w.append(icon("plate"));
    const b = el("button", "block", "Voir le menu"); b.type = "button"; b.onclick = () => { view = "menu"; render(); };
    e.append(w, el("p", "", "Vous n'avez pas encore commandé. Choisissez un plat, on s'occupe du reste."), b); box.append(e);
  }
  for (const o of orders) box.append(orderCard(o));
  if (orders.length) { const more = el("button", "ghost block", "Commander autre chose"); more.type = "button"; more.onclick = () => { view = "menu"; note = null; render(); }; box.append(more); }
  return box;
}

// ---------- affichage ----------
let wantFocus = null;
function render() {
  const keep = wantFocus || (document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.k : null); wantFocus = null;
  const main = $("main"), sheet = $("sheet");
  main.replaceChildren(view === "orders" ? ordersView() : menuView());
  renderCats(); document.body.classList.toggle("on-orders", view === "orders");
  $("tab-menu").setAttribute("aria-current", view === "orders" ? "false" : "page");
  $("tab-orders").setAttribute("aria-current", view === "orders" ? "page" : "false");
  const n = active().length; $("badge").hidden = !n; $("badge").textContent = n;
  $("tab-orders").setAttribute("aria-label", n ? `Mes commandes, ${n} en cours` : "Mes commandes");
  const bar = $("cartbar");
  if (view !== "orders" && cartCount()) {
    bar.hidden = false; bar.replaceChildren();
    const b = el("button"); b.type = "button"; b.dataset.k = "cartbar";
    const bag = el("span", "bag"); bag.append(icon("bag"), el("span", "cnt", String(cartCount()))); bag.lastChild.setAttribute("aria-hidden", "true");
    b.append(bag, el("span", "lbl", "Voir ma commande"), el("span", "tot", fcfa(cartTotal())));
    b.setAttribute("aria-label", `Voir ma commande, ${cartCount()} plat${cartCount() > 1 ? "s" : ""}, ${fcfa(cartTotal())}`);
    b.onclick = openSheet; bar.append(b);
  } else bar.hidden = true;
  // la feuille du panier ferme le reste de la page aux lecteurs d'écran et au clavier
  const open = view === "pay" && cartCount() > 0;
  for (const id of ["main", "cartbar", "nav", "cats"]) { const e = $(id); if (e) { if (open) e.setAttribute("inert", ""); else e.removeAttribute("inert"); } }
  document.querySelector(".top").toggleAttribute("inert", open);
  document.documentElement.classList.toggle("locked", open);
  if (open) { sheet.replaceChildren(sheetView()); sheet.hidden = false; } else { sheet.replaceChildren(); sheet.hidden = true; }
  sheetShown = open;
  if (keep) {
    let t = document.querySelector(`[data-k="${keep}"]`);
    if (!t && keep.startsWith("minus-")) t = document.querySelector(`[data-k="plus-${keep.slice(6)}"]`);
    if (t) t.focus({ preventScroll: true });
    else if (open) { const b = $("sheet-box"); if (b) b.focus({ preventScroll: true }); }
  }
}

// Redessine sans couper une saisie en cours (le code du caissier, par exemple).
function softRender() { if (!(document.activeElement && document.activeElement.tagName === "INPUT")) render(); }

let lastSeen = "";
const STATUS_WORDS = { payee: "payée, envoyée en cuisine", en_preparation: "en préparation", prete: "prête", servie: "servie" };
async function refreshOrders(force) {
  const next = await call("/api/my-orders");
  const key = JSON.stringify(next);
  if (key === lastSeen && !force) return;
  const justReady = next.some((o) => o.status === "prete" && orders.find((x) => x.id === o.id && x.status !== "prete"));
  for (const o of next) { const was = orders.find((x) => x.id === o.id); if (was && was.status !== o.status && STATUS_WORDS[o.status]) live(`Commande n°${o.id} : ${STATUS_WORDS[o.status]}.`); }
  lastSeen = key; orders = next;
  if (justReady && navigator.vibrate) navigator.vibrate(200);   // « votre plat est prêt »
  if (!force && document.activeElement && document.activeElement.tagName === "INPUT" && view !== "menu") return;  // ne pas couper la saisie du code ni le choix du paiement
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

function fatal(text) { $("main").replaceChildren(el("p", "fatal", text)); }

(async function start() {
  try { session = await call("/api/client/session"); }
  catch (e) { fatal("Scannez de nouveau le QR code de votre carte pour commander."); return; }
  $("restaurant").textContent = session.restaurant; $("card").textContent = `Carte ${session.card}`; document.title = session.restaurant;
  applyTheme(session.theme);
  $("welcome").textContent = session.service_mode === "comptoir" ? "Au comptoir" : "À table";
  for (const [label, ic] of [["Espèces", "cash"], ...(session.mobile_money ? [["Mobile Money", "phone"]] : [])]) { const li = el("li"); li.append(icon(ic, "sm"), el("span", "", label)); $("accepts").append(li); }
  if (session.logo) { const l = $("logo"); l.src = session.logo; l.hidden = false; }
  // la navigation : une icône et un mot
  $("tab-menu").append(icon("utensils"), el("span", "", "Menu"));
  const b = el("span", "badge"); b.id = "badge"; b.hidden = true; b.setAttribute("aria-hidden", "true");
  $("tab-orders").append(icon("receipt"), el("span", "", "Mes commandes"), b);
  try { const [m, o] = await Promise.all([call("/api/client/menu"), call("/api/my-orders")]); groups = m.categories; orders = o; menu = groups.flatMap((g) => g.items); }
  catch (e) { fatal(e.message); return; }
  lastSeen = JSON.stringify(orders); $("nav").hidden = false;
  // le panier flottant se pose juste au-dessus de la navigation, quelle que soit la taille du texte
  const sizeNav = () => document.documentElement.style.setProperty("--navh", $("nav").offsetHeight + "px");
  sizeNav(); if (window.ResizeObserver) new ResizeObserver(sizeNav).observe($("nav")); else addEventListener("resize", sizeNav);
  $("tab-menu").onclick = () => { view = "menu"; note = null; render(); window.scrollTo(0, 0); };
  $("tab-orders").onclick = () => { view = "orders"; note = null; render(); window.scrollTo(0, 0); };
  if (active().length) view = "orders";   // il revient sur une commande en cours : on la lui montre
  render();
  setInterval(() => { if (!document.hidden) refreshOrders().catch(() => {}); }, 3000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshOrders().catch(() => {}); });
})();
