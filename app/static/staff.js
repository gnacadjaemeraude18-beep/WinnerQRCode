// Utilitaires communs aux pages du personnel : connexion par compte, appels API.
// L'adresse du restaurant vient de l'URL (/r/<slug>/...). Sur /admin, pas de restaurant.
const SLUG = (location.pathname.match(/^\/r\/([^/]+)/) || [])[1] || "";
const BASE = SLUG ? `/r/${SLUG}/` : "/";
function showLogin(message) {
  if (document.querySelector(".overlay")) return;
  const o = document.createElement("div");
  o.className = "overlay";
  o.innerHTML = '<form><h1>Connexion</h1><div class="muted" id="rest"></div><input id="n" placeholder="Nom" autocomplete="username" autofocus>' +
    '<input id="p" type="password" placeholder="Mot de passe" autocomplete="current-password">' +
    '<div class="muted" id="err"></div><button>Entrer</button></form>';
  o.querySelector("#err").textContent = message || "";
  o.querySelector("#rest").textContent = SLUG ? `Restaurant : ${SLUG}` : "Administration de la plateforme";
  o.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ restaurant: SLUG || null, name: o.querySelector("#n").value.trim(), password: o.querySelector("#p").value }) });
    if (r.ok) location.reload();
    else o.querySelector("#err").textContent = (await r.json().catch(() => ({}))).detail || "Erreur";
  };
  document.body.append(o);
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);  // le cookie de session part tout seul
  if (r.status === 401) { showLogin(); throw new Error("connexion requise"); }
  if (r.status === 403) { document.getElementById("main").replaceChildren(el("div", "empty", "Accès refusé pour votre rôle")); throw new Error("refusé"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function minutesSince(sqlUtc) {  // SQLite stocke en UTC : "AAAA-MM-JJ HH:MM:SS"
  return Math.max(0, Math.round((Date.now() - new Date(sqlUtc.replace(" ", "T") + "Z")) / 60000));
}

async function init() {  // vérifie la connexion, affiche le nom et le bouton de déconnexion
  let me;
  try { me = await api("/api/me"); } catch (e) { return null; }
  document.querySelectorAll("a[data-page]").forEach((a) => { a.href = BASE + a.dataset.page; });
  if (me.restaurant && me.restaurant.logo) {   // le logo du restaurant à côté du titre
    const h = document.querySelector("header h1"), img = el("img");
    img.src = me.restaurant.logo; img.alt = ""; img.style.cssText = "height:28px;width:28px;object-fit:contain;border-radius:6px;vertical-align:middle;margin-right:10px;background:#fff";
    if (h) h.prepend(img);
  }
  const who = document.getElementById("who");
  who.textContent = `${me.name} (${me.role}${me.restaurant ? ", " + me.restaurant.name : ""}) `;
  const out = el("button", "link", "Déconnexion");
  out.onclick = async () => { await fetch("/api/logout", { method: "POST" }); location.reload(); };
  who.append(out);
  return me;
}

async function poll(fn, ms = 3000) {
  const dot = document.getElementById("dot");
  if (!(await init())) return;
  const tick = async () => {
    try { await fn(); dot.className = "dot"; } catch (e) { dot.className = "dot off"; }
  };
  tick(); setInterval(tick, ms);
}
const fcfa = (n) => n.toLocaleString("fr-FR") + " F";
