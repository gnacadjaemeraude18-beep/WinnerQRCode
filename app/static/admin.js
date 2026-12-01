// Page du propriétaire : vue d'ensemble, détail d'un restaurant, abonnement, administrateurs, mon compte.
// L'administrateur voit l'ACTIVITÉ des restaurants (nombres, dates), jamais leurs commandes ni leur argent.
let overview = null, admins = [], selected = null, detail = null, msgText = "", showNew = false;
const ACCT = { actif: ["Actif", "ok"], jamais_connecte: ["Jamais connecté", "wait"], a_changer: ["Doit choisir son mot de passe", "wait"], provisoire_expire: ["Provisoire expiré", "bad"] };
function acctBadge(u) { const [t, k] = ACCT[u.state] || ACCT.actif; return pill(t, k); }
function reveal(r, name, role, title) {
  const o = revealPassword({ name, role, password: r.temporary_password, days: r.expires_in_days, title });
  o.onclose = () => load();
}

const send = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}
const field = (attrs = {}) => Object.assign(el("input", "field"), attrs);
const STATUS = { essai: ["Essai gratuit", "info"], actif: ["À jour", "ok"], bientot: ["Bientôt expiré", "wait"], expire: ["Expiré", "bad"], aucun: ["Aucun suivi", ""] };
const dateFr = (iso) => iso ? new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }) : "—";
const ago = (utc) => {
  if (!utc) return "jamais";
  const d = Math.floor((Date.now() - new Date(utc.replace(" ", "T") + "Z")) / 864e5);
  return d <= 0 ? "aujourd'hui" : d === 1 ? "hier" : `il y a ${d} jours`;
};
function badge(sub) { const [text, kind] = STATUS[sub.status]; return pill(text, kind); }
function kpi(label, value, hint) { const c = el("div"); c.append(el("span", "muted small", label), el("b", "", String(value))); if (hint) c.append(el("span", "muted small", hint)); return c; }

function overviewBlock() {
  const o = overview, box = el("div");
  const k = el("div", "stats");
  k.append(kpi("Restaurants actifs", `${o.restaurants.active} / ${o.restaurants.total}`, o.restaurants.suspended ? `${o.restaurants.suspended} suspendu(s)` : ""),
    kpi("Commandes payées, 7 jours", o.orders.last_7_days), kpi("Commandes payées, 30 jours", o.orders.last_30_days),
    kpi("À renouveler", o.subscriptions.expiring_soon + o.subscriptions.expired, `${o.subscriptions.expired} expiré(s), ${o.subscriptions.expiring_soon} bientôt`),
    kpi("En essai / à jour", `${o.subscriptions.trial} / ${o.subscriptions.active}`));
  box.append(k); return box;
}

function restaurantsTable() {
  const card = el("section", "card"); card.append(el("h2", "", `Restaurants (${overview.restaurants.total})`));
  if (!overview.restaurants_list.length) { card.append(el("div", "muted", "Aucun restaurant : créez le premier ci-dessous.")); return card; }
  const wrap = el("div", "scroll");
  const t = el("table"); const h = el("tr");
  for (const x of ["Restaurant", "Abonnement", "Dernière commande", "Commandes 30 j", "Équipe", "État", ""]) h.append(el("th", "", x)); t.append(h);
  for (const r of overview.restaurants_list) {
    const tr = el("tr", selected === r.id ? "sel" : "");
    const name = el("td"); name.append(el("b", "", r.name), el("div", "muted small", r.slug));
    const sub = el("td"); sub.append(badge(r.subscription), el("div", "muted small", r.subscription.paid_until ? `jusqu'au ${dateFr(r.subscription.paid_until)}` : ""));
    const st = el("td"); st.append(pill(r.active ? "Actif" : "Suspendu", r.active ? "ok" : "bad"));
    const go = el("button", "small", selected === r.id ? "Fermer" : "Gérer"); go.onclick = async () => { selected = selected === r.id ? null : r.id; msgText = ""; await load(); };
    const last = el("td"); last.append(go);
    tr.append(name, sub, el("td", "", ago(r.last_order_at)), el("td", "", String(r.orders_30d)), el("td", "", String(r.users)), st, last); t.append(tr);
  }
  wrap.append(t); card.append(wrap); return card;
}

function detailBlock() {
  const d = detail, card = el("section", "card"); card.append(el("h2", "", d.name));
  card.append(el("div", "muted", `Créé le ${dateFr(d.created_at.slice(0, 10))}, ${d.cards} carte(s), ${d.menu_items} plat(s). Équipe : ${Object.entries(d.team).map(([r, n]) => `${n} ${r}`).join(", ") || "aucune"}.`));
  const link = el("a", "", `Ouvrir sa page : /r/${d.slug}/patron`); link.href = `/r/${d.slug}/patron`; card.append(link);

  // abonnement
  card.append(el("h2", "section-title", "Abonnement"));
  const sRow = el("div", "chips"); sRow.append(badge(d.subscription),
    el("span", "muted", d.subscription.paid_until ? `jusqu'au ${dateFr(d.subscription.paid_until)} (${d.subscription.days_left} jour(s))` : "pas de date"));
  card.append(sRow);
  const pay = el("div", "chips");
  for (const [label, days] of [["+ 1 mois", 30], ["+ 3 mois", 90], ["+ 12 mois", 365]]) {
    const b = el("button", "small", label); b.type = "button";
    b.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/subscription`, { extend_days: days }), `Paiement enregistré pour « ${d.name} »`); pay.append(b);
  }
  const date = field({ type: "date", value: d.subscription.paid_until || "" }); const setDate = el("button", "small", "Fixer la date"); setDate.type = "button";
  setDate.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/subscription`, { paid_until: date.value }), "Date enregistrée");
  pay.append(date, setDate); card.append(pay);
  card.append(el("p", "muted small", "Le suivi est manuel : un abonnement expiré ne bloque pas le restaurant. Pour le bloquer, utilisez « Suspendre »."));

  // patrons : le propriétaire ne choisit JAMAIS leur mot de passe
  card.append(el("h2", "section-title", "Patrons"));
  for (const p of d.patrons) {
    const row = el("div", "chips");
    row.append(el("b", "", p.name), acctBadge(p), el("span", "muted", p.active ? "" : "(désactivé)"));
    const set = el("button", "small", "Nouveau mot de passe provisoire"); set.type = "button";
    set.onclick = () => { if (!set.dataset.armed) { set.dataset.armed = "1"; set.textContent = "Confirmer ?"; setTimeout(() => { delete set.dataset.armed; if (set.isConnected) set.textContent = "Nouveau mot de passe provisoire"; }, 4000); return; }
      send(`/api/admin/users/${p.id}/reset-password`).then((r) => reveal(r, p.name, "patron", "Nouveau mot de passe provisoire")).catch((e) => { msgText = "Erreur : " + e.message; load(); }); };
    const del = el("button", "small danger", "Supprimer"); del.type = "button"; del.title = "Définitif";
    del.onclick = () => { if (!del.dataset.armed) { del.dataset.armed = "1"; del.textContent = "Supprimer pour toujours ?"; setTimeout(() => { delete del.dataset.armed; if (del.isConnected) del.textContent = "Supprimer"; }, 5000); return; }
      api(`/api/admin/users/${p.id}`, { method: "DELETE" }).then(() => { msgText = `Patron « ${p.name} » supprimé.`; load(); }).catch((e) => { msgText = "Erreur : " + e.message; load(); }); };
    row.append(set, del); card.append(row);
  }
  card.append(el("p", "muted small", "Le patron remplace ce mot de passe provisoire dès sa première connexion : vous ne connaîtrez jamais son vrai mot de passe."));
  const add = el("form", "chips");
  const an = field({ placeholder: "Nom du nouveau patron", required: true, minLength: 2 });
  add.append(an, el("button", "small", "Ajouter un patron"));
  add.onsubmit = (e) => { e.preventDefault(); send(`/api/admin/restaurants/${d.id}/patrons`, { name: an.value }).then((r) => reveal(r, r.name, "patron", "Patron ajouté")).catch((err) => { msgText = "Erreur : " + err.message; load(); }); };
  card.append(add);

  // suspension
  card.append(el("h2", "section-title", "Accès"));
  const sus = el("button", "small " + (d.active ? "danger" : ""), d.active ? "Suspendre ce restaurant" : "Réactiver ce restaurant"); sus.type = "button";
  sus.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/${d.active ? "suspend" : "activate"}`), d.active ? "Restaurant suspendu : son équipe est déconnectée et ses clients ne peuvent plus commander" : "Restaurant réactivé");
  card.append(sus);

  // suppression définitive
  card.append(el("h2", "section-title", "Supprimer ce restaurant"));
  if (d.active) card.append(el("p", "muted small", "La suppression est définitive et efface toutes ses données (commandes, équipe, menu, cartes). Suspendez d'abord le restaurant pour la rendre possible."));
  else {
    card.append(banner("Définitif : toutes les données de ce restaurant seront effacées (commandes, équipe, menu, cartes, réglages). Une copie de sécurité de la base est faite juste avant, sur le serveur. Refusé s'il reste un paiement en ligne à régler.", "bad"));
    const row = el("div", "chips");
    const confirm = field({ placeholder: `Tapez « ${d.slug} » pour confirmer`, autocomplete: "off" }); confirm.classList.add("grow");
    const go = el("button", "small danger", "Supprimer définitivement"); go.type = "button"; go.disabled = true;
    confirm.oninput = () => { go.disabled = confirm.value !== d.slug; };
    go.onclick = () => send(`/api/admin/restaurants/${d.id}/delete`, { confirm: confirm.value })
      .then((r) => { selected = null; msgText = `Restaurant « ${d.name} » supprimé.` + (r.backup ? ` Copie de sécurité : ${r.backup}` : ""); load(); })
      .catch((e) => { msgText = "Erreur : " + e.message; load(); });
    row.append(confirm, go); card.append(row);
  }
  return card;
}

function newRestaurantBlock() {
  const det = el("details"); det.className = "card"; det.open = showNew; det.ontoggle = () => { showNew = det.open; };
  det.append(el("summary", "", "Nouveau restaurant"));
  const f = el("form", "fields");
  const mk = (ph, type = "text") => field({ placeholder: ph, type, required: true });
  const name = mk("Nom du restaurant"), slug = mk("Adresse (ex : chez-ayaba)"), pn = mk("Nom du patron");
  slug.pattern = "[a-z0-9][a-z0-9\\-]{1,38}[a-z0-9]"; slug.title = "minuscules, chiffres et tirets";
  const cards = field({ type: "number", value: 20, min: 0, max: 200, title: "Nombre de cartes QR" });
  const demo = el("label", "check"); const cb = el("input"); cb.type = "checkbox"; demo.append(cb, "Menu d'exemple");
  f.append(name, slug, pn, cards, demo, el("button", "", "Créer"));
  f.onsubmit = (e) => { e.preventDefault(); showNew = false;
    send("/api/admin/restaurants", { name: name.value, slug: slug.value, patron_name: pn.value, cards: +cards.value, demo_menu: cb.checked })
      .then((r) => { selected = r.id; msgText = `Restaurant créé : essai gratuit commencé. Page du patron : /r/${r.slug}/patron`; reveal(r, r.patron, "patron", "Restaurant créé"); })
      .catch((err) => { msgText = "Erreur : " + err.message; load(); }); };
  det.append(f); return det;
}

function adminsBlock() {
  const card = el("section", "card"); card.append(el("h2", "", "Administrateurs de la plateforme"));
  card.append(el("p", "muted small", "Ils ont accès à cette page, mais jamais aux commandes ni à l'argent des restaurants. Leur mot de passe provisoire est généré par le système : ils le remplacent dès leur première connexion."));
  for (const a of admins) {
    const row = el("div", "chips"); row.append(el("b", "", a.name), acctBadge(a), el("span", "muted", a.active ? "" : "(désactivé)"));
    if (a.name !== me.name) {
      const b = el("button", "small " + (a.active ? "danger" : ""), a.active ? "Désactiver" : "Réactiver"); b.type = "button";
      b.onclick = () => act(() => send(`/api/admin/admins/${a.id}/${a.active ? "deactivate" : "reactivate"}`), a.active ? `« ${a.name} » désactivé` : `« ${a.name} » réactivé`); row.append(b);
      const del = el("button", "small danger", "Supprimer"); del.type = "button";
      del.onclick = () => { if (!del.dataset.armed) { del.dataset.armed = "1"; del.textContent = "Supprimer pour toujours ?"; setTimeout(() => { delete del.dataset.armed; if (del.isConnected) del.textContent = "Supprimer"; }, 5000); return; }
        act(() => api(`/api/admin/admins/${a.id}`, { method: "DELETE" }), `« ${a.name} » supprimé`); };
      row.append(del);
    } else row.append(el("span", "muted small", "C'est vous : changez votre mot de passe depuis le menu en haut à droite."));
    card.append(row);
  }
  const f = el("form", "chips");
  const n = field({ placeholder: "Nom du nouvel administrateur", required: true, minLength: 2 });
  f.append(n, el("button", "small", "Ajouter un administrateur"));
  f.onsubmit = (e) => { e.preventDefault(); send("/api/admin/admins", { name: n.value }).then((r) => reveal(r, r.name, "administrateur", "Administrateur ajouté")).catch((err) => { msgText = "Erreur : " + err.message; load(); }); };
  card.append(f); return card;
}

let me = null;
async function load() {
  [overview, admins] = await Promise.all([api("/api/admin/overview"), api("/api/admin/admins")]);
  detail = selected ? await api(`/api/admin/restaurants/${selected}`).catch(() => null) : null;
  const main = document.getElementById("main"); main.replaceChildren();
  if (msgText) main.append(banner(msgText, msgText.startsWith("Erreur") ? "bad" : "ok"));
  main.append(overviewBlock(), restaurantsTable());
  if (detail) main.append(detailBlock());
  main.append(newRestaurantBlock(), adminsBlock());
}
(async () => { me = await init(); if (me) load().catch(() => {}); })();
