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
  if (r.status === 403) {
    const d = await r.clone().json().catch(() => ({}));
    if (d.detail === "password_change_required") { showPasswordChange(true); throw new Error("changement de mot de passe requis"); }
    document.getElementById("main").replaceChildren(el("div", "empty", "Accès refusé pour votre rôle")); throw new Error("refusé");
  }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

// Changer SON mot de passe. « forced » : mot de passe provisoire à remplacer, rien d'autre n'est accessible avant.
function showPasswordChange(forced) {
  if (document.querySelector(".overlay.pw")) return;
  const o = document.createElement("div"); o.className = "overlay pw";
  const f = document.createElement("form");
  const h = el("h1", "", forced ? "Choisissez votre mot de passe" : "Changer mon mot de passe");
  const intro = el("div", "muted", forced
    ? "Ce mot de passe provisoire a été créé pour vous. Choisissez-en un que vous seul connaîtrez : personne d'autre, pas même la personne qui a créé votre compte, ne pourra le connaître."
    : "Votre mot de passe actuel est demandé pour confirmer que c'est bien vous.");
  const mk = (id, ph, ac) => { const i = document.createElement("input"); i.type = "password"; i.id = id; i.placeholder = ph; i.autocomplete = ac; i.required = true; return i; };
  const cur = mk("pw-cur", forced ? "Mot de passe provisoire" : "Mot de passe actuel", "current-password");
  const nw = mk("pw-new", "Nouveau mot de passe (8 caractères minimum)", "new-password"); nw.minLength = 8;
  const again = mk("pw-again", "Répétez le nouveau mot de passe", "new-password");
  const hint = el("div", "muted small", "Évitez les mots de passe courants et ne le réutilisez pas ailleurs.");
  const err = el("div", "muted"); err.id = "pw-err";
  const go = el("button", "", "Enregistrer"); go.type = "submit";
  f.append(h, intro, cur, nw, again, hint, err, go);
  if (!forced) { const cancel = el("button", "small", "Annuler"); cancel.type = "button"; cancel.style.cssText = "background:none;color:var(--muted)"; cancel.onclick = () => o.remove(); f.append(cancel); }
  f.onsubmit = async (e) => {
    e.preventDefault(); err.textContent = "";
    if (nw.value !== again.value) { err.textContent = "Les deux nouveaux mots de passe ne sont pas identiques."; return; }
    go.disabled = true;
    const r = await fetch("/api/me/password", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ current_password: cur.value, new_password: nw.value }) });
    if (r.ok) { if (forced) location.reload(); else { o.remove(); alert_note("Mot de passe changé. Vos autres appareils ont été déconnectés."); } return; }
    go.disabled = false; err.style.color = "var(--danger)"; err.textContent = (await r.json().catch(() => ({}))).detail || "Erreur";
  };
  o.append(f); document.body.append(o); cur.focus();
}

function alert_note(text) {
  const n = el("div", "card", text); n.style.cssText = "position:fixed;left:16px;right:16px;bottom:16px;max-width:30rem;margin:0 auto;border-color:var(--ok);z-index:60";
  document.body.append(n); setTimeout(() => n.remove(), 5000);
}

// Affiche UNE SEULE FOIS un mot de passe provisoire généré par le système, à transmettre à la personne concernée.
function revealPassword({ name, role, password, days, title }) {
  const o = document.createElement("div"); o.className = "overlay pw";
  const f = document.createElement("div"); f.style.cssText = "display:flex;flex-direction:column;gap:12px;width:min(460px,100%)";
  f.append(el("h1", "", title || "Mot de passe provisoire"));
  f.append(el("div", "", `À donner à ${name}${role ? ` (${role})` : ""}.`));
  const code = el("div", "", password); code.style.cssText = "font:700 1.25rem/1.4 ui-monospace,Menlo,Consolas,monospace;padding:14px;background:var(--card);border:1px solid var(--ok);border-radius:10px;text-align:center;overflow-wrap:anywhere;user-select:all";
  f.append(code);
  const copy = el("button", "small", "Copier"); copy.type = "button";
  copy.onclick = async () => { try { await navigator.clipboard.writeText(password); copy.textContent = "Copié"; } catch (e) { const r = document.createRange(); r.selectNodeContents(code); getSelection().removeAllRanges(); getSelection().addRange(r); copy.textContent = "Sélectionné : copiez-le"; } };
  f.append(copy);
  const warn = el("div", "muted small", `Ce mot de passe ne s'affichera plus, et personne ne pourra le relire : notez-le ou transmettez-le maintenant. ${name} devra le remplacer par son propre mot de passe dès sa première connexion, dans les ${days} jours. Passé ce délai, il faudra en générer un nouveau.`);
  const done = el("button", "", "J'ai transmis le mot de passe"); done.type = "button"; done.onclick = () => { o.remove(); if (o.onclose) o.onclose(); };
  f.append(warn, done); o.append(f); document.body.append(o);
  return o;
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
  if (me.must_change_password) { showPasswordChange(true); return null; }   // rien d'autre n'est accessible avant
  const who = document.getElementById("who");
  who.textContent = `${me.name} (${me.role}${me.restaurant ? ", " + me.restaurant.name : ""}) `;
  const pw = el("button", "link", "Changer mon mot de passe"); pw.onclick = () => showPasswordChange(false); who.append(pw);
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
