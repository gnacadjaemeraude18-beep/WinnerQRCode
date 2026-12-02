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
  actif: ["Actif", "ok"], jamais_connecte: ["Jamais connecté", "wait"],
  a_changer: ["Doit choisir son mot de passe", "wait"], provisoire_expire: ["Provisoire expiré", "bad"],
};
const when = (utc) => { if (!utc) return ""; const d = Math.floor((Date.now() - new Date(utc.replace(" ", "T") + "Z")) / 864e5); return d <= 0 ? "aujourd'hui" : d === 1 ? "hier" : `il y a ${d} jours`; };

function newAccountForm() {
  const card = el("section", "card"); card.append(el("h2", "", "Nouveau compte"));
  card.append(el("p", "muted", "Le système génère un mot de passe provisoire, affiché une seule fois. Vous le transmettez à la personne, qui le remplace dès sa première connexion : vous ne connaîtrez jamais son vrai mot de passe."));
  const form = el("form", "fields");
  const name = el("input", "field"); name.placeholder = "Nom (ex : awa)"; name.required = true; name.autocomplete = "off"; name.minLength = 2;
  const role = el("select", "field"); role.setAttribute("aria-label", "Rôle"); for (const [v, l] of Object.entries(ROLES)) role.append(new Option(l, v));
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
  const [label, kind] = STATE[u.state] || STATE.actif;
  const st = el("td"); st.append(pill(label, kind));
  if (u.state === "actif" && u.last_login_at) st.append(el("div", "muted small", `connecté ${when(u.last_login_at)}`));
  if (!u.active) st.append(el("div", "muted small", "compte désactivé"));
  const nameCell = el("td"); nameCell.append(el("b", "", u.name));
  tr.append(nameCell, el("td", "", ROLES[u.role]), st);
  const actions = el("td"); const acts = el("div", "chips"); actions.append(acts);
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
    acts.append(reset, toggle, del);
  } else acts.append(el("span", "muted small", "C'est vous : changez votre mot de passe depuis le menu en haut à droite."));
  tr.append(actions); return tr;
}

async function load() {
  users = await api("/api/users");
  const main = document.getElementById("main"); main.replaceChildren(newAccountForm());
  const card = el("section", "card"); card.append(el("h2", "", `Comptes (${users.length})`));
  const wrap = el("div", "scroll"); const t = el("table");
  const head = el("tr"); for (const h of ["Nom", "Rôle", "État", "Actions"]) head.append(el("th", "", h)); t.append(head);
  for (const u of users) t.append(row(u));
  wrap.append(t); card.append(wrap);
  if (msgText) { const msg = banner(msgText, msgText.startsWith("Erreur") ? "bad" : "ok"); msg.id = "msg"; main.prepend(msg); }
  main.append(card);
}
(async () => { me = await init(); if (me) load().catch(() => {}); })();
