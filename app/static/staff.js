// Utilitaires communs aux pages du personnel : en-tête, connexion par compte, appels API.
// L'adresse du restaurant vient de l'URL (/r/<slug>/...). Sur /admin, pas de restaurant.
const SLUG = (location.pathname.match(/^\/r\/([^/]+)/) || [])[1] || "";
const BASE = SLUG ? `/r/${SLUG}/` : "/";
const PATRON_PAGES = [["patron", "Tableau de bord"], ["historique", "Historique"], ["menu", "Menu"], ["cartes", "Cartes QR"],
  ["comptes", "Comptes"], ["paiement", "Paiement en ligne"], ["restaurant", "Mon restaurant"]];

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const banner = (text, kind) => { const b = el("div", "banner" + (kind ? " " + kind : ""), text); b.setAttribute("role", "status"); return b; };
const pill = (text, kind) => el("span", "pill" + (kind ? " " + kind : ""), text);
const fcfa = (n) => n.toLocaleString("fr-FR") + " F";
function minutesSince(sqlUtc) {  // SQLite stocke en UTC : "AAAA-MM-JJ HH:MM:SS"
  return Math.max(0, Math.round((Date.now() - new Date(sqlUtc.replace(" ", "T") + "Z")) / 60000));
}

// ---------- en-tête commun : marque, navigation, titre de la page ----------
function buildShell() {
  const d = document.body.dataset;
  const bar = el("header", "bar"), row = el("div", "bar-row");
  const brand = el("div", "brand"), logo = el("img"); logo.alt = ""; logo.hidden = true; logo.id = "brand-logo";
  const name = el("span", "", SLUG ? SLUG : "Plateforme"); name.id = "brand-name"; name.translate = false;
  brand.append(logo, name);
  const user = el("details", "user"); user.id = "who"; user.hidden = true;
  row.append(brand, user); bar.append(row);
  if (d.nav === "patron") {
    const tabs = el("nav", "tabs"); tabs.setAttribute("aria-label", "Pages du patron");
    for (const [page, label] of PATRON_PAGES) {
      const a = el("a", "", label); a.href = BASE + page; if (page === d.page) a.setAttribute("aria-current", "page"); tabs.append(a);
    }
    bar.append(tabs);
  }
  const head = el("div", "pagehead"); head.append(el("h1", "", d.title || document.title));
  if (d.live) { const live = el("span", "live"); const dot = el("span", "dot"); dot.id = "dot"; const info = el("span"); info.id = "info"; live.append(dot, info); head.append(live); }
  const skip = el("a", "skip", "Aller au contenu"); skip.href = "#main";
  document.body.prepend(skip, bar, head);
}

// La couleur du restaurant, déjà vérifiée côté serveur pour les contrastes (clair et sombre).
// Ce qui vient du navigateur (localStorage) n'est jamais fiable : chaque couleur doit être « #rrggbb », sinon on ne touche à rien.
const HEX = /^#[0-9a-f]{6}$/i;
const validTheme = (t) => !!t && ["light", "dark"].every((m) => t[m] && ["accent", "accent_fg", "accent_soft"].every((k) => typeof t[m][k] === "string" && HEX.test(t[m][k])));
function setTheme(theme) {
  if (!validTheme(theme)) return;
  const vars = (k) => `--accent:${k.accent};--accent-fg:${k.accent_fg};--accent-soft:${k.accent_soft};`;
  let st = document.getElementById("brand-style");
  if (!st) { st = el("style"); st.id = "brand-style"; document.head.append(st); }
  st.textContent = `:root{${vars(theme.light)}}@media (prefers-color-scheme: dark){:root{${vars(theme.dark)}}}`;
}
function applyBrand(me) {
  const r = me.restaurant;
  if (r && r.theme) {
    setTheme(r.theme);
    try { localStorage.setItem("brand:" + SLUG, JSON.stringify(r.theme)); } catch (e) { /* stockage indisponible : sans importance */ }
  }
  document.getElementById("brand-name").textContent = r ? r.name : "Plateforme";
  if (r && r.logo) { const i = document.getElementById("brand-logo"); i.src = r.logo; i.hidden = false; }
}

// ---------- connexion ----------
function showLogin(message) {
  if (document.querySelector(".overlay")) return;
  const o = el("div", "overlay"), f = el("form");
  const n = el("input"); n.id = "n"; n.placeholder = "Nom"; n.name = "username"; n.autocomplete = "username"; n.required = true;
  const p = el("input"); p.id = "p"; p.name = "password"; p.type = "password"; p.placeholder = "Mot de passe"; p.autocomplete = "current-password"; p.required = true;
  const err = el("div", "err", message || ""); err.id = "err"; err.setAttribute("role", "alert");
  const rest = el("div", "muted", SLUG ? `Restaurant : ${SLUG}` : "Administration de la plateforme"); rest.id = "rest";
  f.append(el("h1", "", "Connexion"), rest, n, p, err, el("button", "", "Entrer"));
  f.onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ restaurant: SLUG || null, name: n.value.trim(), password: p.value }) });
    if (r.ok) location.reload();
    else err.textContent = (await r.json().catch(() => ({}))).detail || "Connexion impossible. Réessayez.";
  };
  o.append(f); document.body.append(o);
  if (matchMedia("(pointer: fine)").matches) n.focus();   // pas sur téléphone : le clavier s'ouvrirait tout seul
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);  // le cookie de session part tout seul
  if (r.status === 401) { showLogin(); throw new Error("connexion requise"); }
  if (r.status === 403) {
    const d = await r.clone().json().catch(() => ({}));
    if (d.detail === "password_change_required") { showPasswordChange(true); throw new Error("changement de mot de passe requis"); }
    const empty = el("div", "empty"); empty.append(el("b", "", "Accès refusé"), "Votre rôle ne donne pas accès à cette page.");
    document.getElementById("main").replaceChildren(empty); throw new Error("refusé");
  }
  if (!r.ok) {
    const e = new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    e.status = r.status;   // permet à l'écran de distinguer un conflit (409) d'une session expirée ou d'une panne
    throw e;
  }
  return r.json();
}

// Changer SON mot de passe. « forced » : mot de passe provisoire à remplacer, rien d'autre n'est accessible avant.
function showPasswordChange(forced) {
  if (document.querySelector(".overlay.pw")) return;
  const o = el("div", "overlay pw"), f = el("form");
  const intro = el("div", "muted", forced
    ? "Ce mot de passe provisoire a été créé pour vous. Choisissez-en un que vous seul connaîtrez : personne d'autre, pas même la personne qui a créé votre compte, ne pourra le connaître."
    : "Votre mot de passe actuel est demandé pour confirmer que c'est bien vous.");
  const mk = (id, ph, ac) => { const i = el("input"); i.type = "password"; i.id = id; i.placeholder = ph; i.autocomplete = ac; i.required = true; return i; };
  const cur = mk("pw-cur", forced ? "Mot de passe provisoire" : "Mot de passe actuel", "current-password");
  const nw = mk("pw-new", "Nouveau mot de passe (8 caractères minimum)", "new-password"); nw.minLength = 8;
  const again = mk("pw-again", "Répétez le nouveau mot de passe", "new-password");
  const hint = el("div", "muted small", "Évitez les mots de passe courants et ne le réutilisez pas ailleurs.");
  const err = el("div", "err"); err.id = "pw-err"; err.setAttribute("role", "alert");
  const go = el("button", "", "Enregistrer"); go.type = "submit";
  f.append(el("h1", "", forced ? "Choisissez votre mot de passe" : "Changer mon mot de passe"), intro, cur, nw, again, hint, err, go);
  if (!forced) { const cancel = el("button", "small", "Annuler"); cancel.type = "button"; cancel.onclick = () => o.remove(); f.append(cancel); }
  f.onsubmit = async (e) => {
    e.preventDefault(); err.textContent = "";
    if (nw.value !== again.value) { err.textContent = "Les deux nouveaux mots de passe ne sont pas identiques."; return; }
    go.disabled = true;
    const r = await fetch("/api/me/password", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ current_password: cur.value, new_password: nw.value }) });
    if (r.ok) { if (forced) location.reload(); else { o.remove(); alert_note("Mot de passe changé. Vos autres appareils ont été déconnectés."); } return; }
    go.disabled = false; err.textContent = (await r.json().catch(() => ({}))).detail || "Le mot de passe n'a pas pu être changé. Réessayez.";
  };
  o.append(f); document.body.append(o); cur.focus();
}

function alert_note(text) {
  const n = banner(text, "ok toast"); document.body.append(n); setTimeout(() => n.remove(), 5000);
}

// Affiche UNE SEULE FOIS un mot de passe provisoire généré par le système, à transmettre à la personne concernée.
function revealPassword({ name, role, password, days, title }) {
  const o = el("div", "overlay pw"), f = el("div", "sheet");
  f.append(el("h1", "", title || "Mot de passe provisoire"));
  f.append(el("div", "", `À donner à ${name}${role ? ` (${role})` : ""}.`));
  const code = el("div", "secret", password); f.append(code);
  const copy = el("button", "small", "Copier"); copy.type = "button";
  copy.onclick = async () => { try { await navigator.clipboard.writeText(password); copy.textContent = "Copié"; } catch (e) { const r = document.createRange(); r.selectNodeContents(code); getSelection().removeAllRanges(); getSelection().addRange(r); copy.textContent = "Sélectionné : copiez-le"; } };
  f.append(copy);
  const warn = banner(`Ce mot de passe ne s'affichera plus, et personne ne pourra le relire : notez-le ou transmettez-le maintenant. ${name} devra le remplacer par son propre mot de passe dès sa première connexion, dans les ${days} jours. Passé ce délai, il faudra en générer un nouveau.`, "warn");
  const done = el("button", "", "J'ai transmis le mot de passe"); done.type = "button"; done.onclick = () => { o.remove(); if (o.onclose) o.onclose(); };
  f.append(warn, done); o.append(f); document.body.append(o);
  return o;
}

async function init() {  // vérifie la connexion, affiche le nom et le menu de la personne connectée
  let me;
  try { me = await api("/api/me"); } catch (e) { return null; }
  applyBrand(me);
  if (me.must_change_password) { showPasswordChange(true); return null; }   // rien d'autre n'est accessible avant
  const who = document.getElementById("who"); who.hidden = false; who.replaceChildren();
  const label = el("summary"); label.append(el("span", "who-name", me.name)); who.append(label);
  const menu = el("div", "menu");
  menu.append(el("div", "", me.name), el("div", "muted small", `${me.role}${me.restaurant ? ", " + me.restaurant.name : ""}`));
  const pw = el("button", "small", "Changer mon mot de passe"); pw.type = "button"; pw.onclick = () => { who.open = false; showPasswordChange(false); };
  const out = el("button", "small", "Déconnexion"); out.type = "button";
  out.onclick = async () => { await fetch("/api/logout", { method: "POST" }); location.reload(); };
  menu.append(pw, out); who.append(menu);
  document.addEventListener("click", (e) => { if (!who.contains(e.target)) who.open = false; });   // se referme en cliquant ailleurs
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") who.open = false; });
  return me;
}

async function poll(fn, ms = 3000) {
  const dot = document.getElementById("dot");
  if (!(await init())) return;
  const tick = async () => {
    try { await fn(); if (dot) dot.className = "dot"; } catch (e) { if (dot) dot.className = "dot off"; }
  };
  tick(); setInterval(tick, ms);
}

// Tout champ sans étiquette visible prend son texte d'aide comme nom accessible (lecteurs d'écran).
function labelFields(root) {
  if (!root.querySelectorAll) return;
  const fields = root.matches && root.matches("input,textarea,select") ? [root] : [...root.querySelectorAll("input,textarea,select")];
  for (const f of fields) {
    if (["hidden", "checkbox", "radio", "file", "submit"].includes(f.type) || f.getAttribute("aria-label") || f.closest("label")) continue;
    const text = f.placeholder || f.title; if (text) f.setAttribute("aria-label", text);
  }
}
new MutationObserver((muts) => { for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1) labelFields(n); }).observe(document.body, { childList: true, subtree: true });

// Les couleurs du restaurant, mémorisées après la première connexion : l'écran de connexion est déjà à ses couleurs.
try { const saved = JSON.parse(localStorage.getItem("brand:" + SLUG) || "null"); setTheme(saved); } catch (e) { /* rien de mémorisé */ }
buildShell();
