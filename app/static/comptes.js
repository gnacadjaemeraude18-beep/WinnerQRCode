// Comptes de l'équipe. Le patron ne choisit AUCUN mot de passe : le système en génère un provisoire (affiché une seule
// fois), que la personne remplace à sa première connexion. Ainsi personne ne connaît le mot de passe d'un autre.
const ROLES = { caissier: "Caissier", cuisine: "Cuisine", patron: "Patron" };
let me = null, users = [], msgText = "";

const send = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}
const STATE = {
  actif: ["Actif", "var(--ok)"], jamais_connecte: ["Jamais connecté", "var(--wait)"],
  a_changer: ["Doit choisir son mot de passe", "var(--wait)"], provisoire_expire: ["Provisoire expiré", "var(--danger)"],
};
const when = (utc) => { if (!utc) return ""; const d = Math.floor((Date.now() - new Date(utc.replace(" ", "T") + "Z")) / 864e5); return d <= 0 ? "aujourd'hui" : d === 1 ? "hier" : `il y a ${d} jours`; };

function newAccountForm() {
  const card = el("div", "card"); card.append(el("h2", "", "Nouveau compte"));
  card.append(el("p", "muted small", "Le système génère un mot de passe provisoire, affiché une seule fois. Vous le transmettez à la personne, qui le remplace dès sa première connexion : vous ne connaîtrez jamais son vrai mot de passe."));
  const form = el("form"); form.style.cssText = "display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));align-items:end";
  const name = el("input", "field"); name.placeholder = "Nom (ex : awa)"; name.required = true; name.autocomplete = "off"; name.minLength = 2;
  const role = el("select", "field"); for (const [v, l] of Object.entries(ROLES)) role.append(new Option(l, v));
  form.append(name, role, el("button", "", "Créer le compte"));
  form.onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await send("/api/users", { name: name.value.trim(), role: role.value });
      const o = revealPassword({ name: r.name, role: ROLES[r.role], password: r.temporary_password, days: r.expires_in_days, title: "Compte créé" });
      o.onclose = () => { msgText = `Compte « ${r.name} » créé.`; load(); };
    } catch (err) { msgText = "Erreur : " + err.message; load(); }
  };
  card.append(form); return card;
}

function row(u) {
  const tr = el("tr");
  const [label, color] = STATE[u.state] || STATE.actif;
  const st = el("td"); const b = el("span", "", label); b.style.cssText = `color:${color};border:1px solid ${color};border-radius:99px;padding:2px 10px;font-size:.8rem;white-space:nowrap`;
  st.append(b); if (u.state === "actif" && u.last_login_at) st.append(el("br"), el("span", "muted small", `connecté ${when(u.last_login_at)}`));
  if (!u.active) st.append(el("br"), el("span", "muted small", "compte désactivé"));
  tr.append(el("td", "", u.name), el("td", "", ROLES[u.role]), st);
  const actions = el("td", "num");
  if (me && u.name !== me.name) {
    const reset = el("button", "small", "Nouveau provisoire"); reset.type = "button"; reset.title = "Mot de passe oublié : en générer un nouveau";
    reset.onclick = () => {
      if (!reset.dataset.armed) { reset.dataset.armed = "1"; reset.textContent = "Confirmer ?"; setTimeout(() => { delete reset.dataset.armed; if (reset.isConnected) reset.textContent = "Nouveau provisoire"; }, 4000); return; }
      delete reset.dataset.armed;
      send(`/api/users/${u.id}/reset-password`).then((r) => { const o = revealPassword({ name: u.name, role: ROLES[u.role], password: r.temporary_password, days: r.expires_in_days, title: "Nouveau mot de passe provisoire" }); o.onclose = () => { msgText = `Nouveau provisoire créé pour « ${u.name} » (ses connexions en cours sont coupées).`; load(); }; })
        .catch((e) => act(async () => { throw e; }, ""));
    };
    const toggle = el("button", "small " + (u.active ? "danger" : ""), u.active ? "Désactiver" : "Réactiver"); toggle.type = "button";
    toggle.onclick = () => act(() => send(`/api/users/${u.id}/${u.active ? "deactivate" : "reactivate"}`), u.active ? `« ${u.name} » désactivé` : `« ${u.name} » réactivé`);
    const del = el("button", "small danger", "Supprimer"); del.type = "button";
    del.title = "Définitif. Pour une absence, utilisez « Désactiver ».";
    del.onclick = () => {
      if (!del.dataset.armed) { del.dataset.armed = "1"; del.textContent = "Supprimer pour toujours ?"; setTimeout(() => { delete del.dataset.armed; if (del.isConnected) del.textContent = "Supprimer"; }, 5000); return; }
      delete del.dataset.armed;
      api(`/api/users/${u.id}`, { method: "DELETE" })
        .then((r) => { msgText = r.history_kept ? `Compte « ${u.name} » supprimé. Son nom reste dans l'historique de ses encaissements.` : `Compte « ${u.name} » supprimé.`; load(); })
        .catch((e) => { msgText = "Erreur : " + e.message; load(); });
    };
    actions.append(reset, toggle, del);
  } else actions.append(el("span", "muted small", "c'est vous : « Changer mon mot de passe » en haut"));
  tr.append(actions); return tr;
}

async function load() {
  users = await api("/api/users");
  const main = document.getElementById("main"); main.replaceChildren(newAccountForm());
  const msg = el("div", "muted", msgText); msg.style.cssText = "margin:4px 0 12px;min-height:1.4em"; msg.id = "msg";
  const card = el("div", "card"); card.append(el("h2", "", "Comptes"));
  const wrap = el("div"); wrap.style.overflowX = "auto"; const t = el("table");
  const head = el("tr"); for (const h of ["Nom", "Rôle", "État", ""]) head.append(el("th", "", h)); t.append(head);
  for (const u of users) t.append(row(u));
  wrap.append(t); card.append(wrap); main.append(msg, card);
}
(async () => { me = await init(); if (me) load().catch(() => {}); })();
