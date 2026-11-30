// Page du propriétaire : vue d'ensemble, détail d'un restaurant, abonnement, administrateurs, mon compte.
// L'administrateur voit l'ACTIVITÉ des restaurants (nombres, dates), jamais leurs commandes ni leur argent.
let overview = null, admins = [], selected = null, detail = null, msgText = "", showNew = false;

const send = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}
const field = (attrs = {}) => Object.assign(el("input", "field"), attrs);
const STATUS = { essai: ["Essai gratuit", "var(--info)"], actif: ["À jour", "var(--ok)"], bientot: ["Bientôt expiré", "var(--wait)"], expire: ["Expiré", "var(--danger)"], aucun: ["Aucun suivi", "var(--muted)"] };
const dateFr = (iso) => iso ? new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }) : "—";
const ago = (utc) => {
  if (!utc) return "jamais";
  const d = Math.floor((Date.now() - new Date(utc.replace(" ", "T") + "Z")) / 864e5);
  return d <= 0 ? "aujourd'hui" : d === 1 ? "hier" : `il y a ${d} jours`;
};
function badge(sub) {
  const [text, color] = STATUS[sub.status]; const b = el("span", "", text);
  b.style.cssText = `color:${color};border:1px solid ${color};border-radius:99px;padding:2px 10px;font-size:.8rem;white-space:nowrap`; return b;
}
function kpi(label, value, hint) { const c = el("div", "card kpi"); c.append(el("span", "muted", label), el("b", "", String(value))); if (hint) c.append(el("span", "muted small", hint)); return c; }

function overviewBlock() {
  const o = overview, box = el("div");
  const k = el("div", "kpis");
  k.append(kpi("Restaurants actifs", `${o.restaurants.active} / ${o.restaurants.total}`, o.restaurants.suspended ? `${o.restaurants.suspended} suspendu(s)` : ""),
    kpi("Commandes payées, 7 jours", o.orders.last_7_days), kpi("Commandes payées, 30 jours", o.orders.last_30_days),
    kpi("À renouveler", o.subscriptions.expiring_soon + o.subscriptions.expired, `${o.subscriptions.expired} expiré(s), ${o.subscriptions.expiring_soon} bientôt`),
    kpi("En essai / à jour", `${o.subscriptions.trial} / ${o.subscriptions.active}`));
  box.append(k); return box;
}

function restaurantsTable() {
  const card = el("div", "card"); card.append(el("h2", "", `Restaurants (${overview.restaurants.total})`));
  if (!overview.restaurants_list.length) { card.append(el("div", "muted", "Aucun restaurant : créez le premier ci-dessous.")); return card; }
  const wrap = el("div"); wrap.style.overflowX = "auto";
  const t = el("table"); const h = el("tr");
  for (const x of ["Restaurant", "Abonnement", "Dernière commande", "Commandes 30 j", "Équipe", "État", ""]) h.append(el("th", "", x)); t.append(h);
  for (const r of overview.restaurants_list) {
    const tr = el("tr"); if (selected === r.id) tr.style.background = "var(--line)";
    const name = el("td"); name.append(el("b", "", r.name), el("br"), el("span", "muted small", r.slug));
    const sub = el("td"); sub.append(badge(r.subscription), el("br"), el("span", "muted small", r.subscription.paid_until ? `jusqu'au ${dateFr(r.subscription.paid_until)}` : ""));
    const st = el("td", "", r.active ? "Actif" : "Suspendu"); st.style.color = r.active ? "var(--ok)" : "var(--danger)";
    const go = el("button", "small", selected === r.id ? "Fermer" : "Gérer"); go.onclick = async () => { selected = selected === r.id ? null : r.id; msgText = ""; await load(); };
    const last = el("td"); last.append(go);
    tr.append(name, sub, el("td", "", ago(r.last_order_at)), el("td", "", String(r.orders_30d)), el("td", "", String(r.users)), st, last); t.append(tr);
  }
  wrap.append(t); card.append(wrap); return card;
}

function detailBlock() {
  const d = detail, card = el("div", "card"); card.append(el("h2", "", d.name));
  card.append(el("div", "muted", `Créé le ${dateFr(d.created_at.slice(0, 10))} · ${d.cards} carte(s) · ${d.menu_items} plat(s) · équipe : ${Object.entries(d.team).map(([r, n]) => `${n} ${r}`).join(", ") || "aucune"}`));
  const link = el("a", "", `Ouvrir sa page : /r/${d.slug}/patron`); link.href = `/r/${d.slug}/patron`; link.style.color = "var(--info)"; card.append(link);

  // abonnement
  card.append(el("h2", "", "Abonnement")); card.append(el("div", "", ""));
  const sRow = el("div", "chips"); sRow.append(badge(d.subscription),
    el("span", "muted", d.subscription.paid_until ? `jusqu'au ${dateFr(d.subscription.paid_until)} (${d.subscription.days_left} jour(s))` : "pas de date"));
  card.append(sRow);
  const pay = el("div", "chips"); pay.style.marginTop = "10px";
  for (const [label, days] of [["+ 1 mois", 30], ["+ 3 mois", 90], ["+ 12 mois", 365]]) {
    const b = el("button", "small", label); b.type = "button";
    b.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/subscription`, { extend_days: days }), `Paiement enregistré pour « ${d.name} »`); pay.append(b);
  }
  const date = field({ type: "date", value: d.subscription.paid_until || "" }); const setDate = el("button", "small", "Fixer la date"); setDate.type = "button";
  setDate.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/subscription`, { paid_until: date.value }), "Date enregistrée");
  pay.append(date, setDate); card.append(pay);
  card.append(el("p", "muted small", "Le suivi est manuel : un abonnement expiré ne bloque pas le restaurant. Pour le bloquer, utilisez « Suspendre »."));

  // patrons
  card.append(el("h2", "", "Patrons"));
  for (const p of d.patrons) {
    const row = el("div", "chips"); row.style.marginTop = "8px";
    row.append(el("b", "", p.name), el("span", "muted", p.active ? "" : "(désactivé)"));
    const pw = field({ type: "password", placeholder: "Nouveau mot de passe", minLength: 8, autocomplete: "new-password" }); pw.style.maxWidth = "14rem";
    const set = el("button", "small", "Changer le mot de passe"); set.type = "button";
    set.onclick = () => act(() => send(`/api/admin/users/${p.id}/password`, { password: pw.value }), `Mot de passe de « ${p.name} » changé (ses sessions sont coupées)`);
    row.append(pw, set); card.append(row);
  }
  const add = el("form", "chips"); add.style.marginTop = "12px";
  const an = field({ placeholder: "Nom du nouveau patron", required: true, minLength: 2 }), ap = field({ type: "password", placeholder: "Mot de passe (8+)", required: true, minLength: 8, autocomplete: "new-password" });
  add.append(an, ap, el("button", "small", "Ajouter un patron"));
  add.onsubmit = (e) => { e.preventDefault(); act(() => send(`/api/admin/restaurants/${d.id}/patrons`, { name: an.value, role: "patron", password: ap.value }), `Patron « ${an.value} » ajouté`); };
  card.append(add);

  // suspension
  card.append(el("h2", "", "Accès"));
  const sus = el("button", "small " + (d.active ? "danger" : ""), d.active ? "Suspendre ce restaurant" : "Réactiver ce restaurant"); sus.type = "button";
  sus.onclick = () => act(() => send(`/api/admin/restaurants/${d.id}/${d.active ? "suspend" : "activate"}`), d.active ? "Restaurant suspendu : son équipe est déconnectée et ses clients ne peuvent plus commander" : "Restaurant réactivé");
  card.append(sus); return card;
}

function newRestaurantBlock() {
  const det = el("details"); det.className = "card"; det.open = showNew; det.ontoggle = () => { showNew = det.open; };
  det.append(el("summary", "", "Nouveau restaurant"));
  const f = el("form"); f.style.cssText = "display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));align-items:end;margin-top:12px";
  const mk = (ph, type = "text") => field({ placeholder: ph, type, required: true });
  const name = mk("Nom du restaurant"), slug = mk("Adresse (ex : chez-ayaba)"), pn = mk("Nom du patron"), pp = mk("Mot de passe du patron", "password");
  pp.minLength = 8; pp.autocomplete = "new-password"; slug.pattern = "[a-z0-9][a-z0-9\\-]{1,38}[a-z0-9]"; slug.title = "minuscules, chiffres et tirets";
  const cards = field({ type: "number", value: 20, min: 0, max: 200, title: "Nombre de cartes QR" });
  const demo = el("label", "muted"); const cb = el("input"); cb.type = "checkbox"; demo.append(cb, " Menu d'exemple");
  f.append(name, slug, pn, pp, cards, demo, el("button", "", "Créer"));
  f.onsubmit = (e) => { e.preventDefault(); showNew = false;
    act(async () => { const r = await send("/api/admin/restaurants", { name: name.value, slug: slug.value, patron_name: pn.value, patron_password: pp.value, cards: +cards.value, demo_menu: cb.checked }); selected = r.id; },
      `Restaurant créé : essai gratuit commencé. Page du patron : /r/${slug.value}/patron`); };
  det.append(f); return det;
}

function adminsBlock() {
  const card = el("div", "card"); card.append(el("h2", "", "Administrateurs de la plateforme"));
  card.append(el("p", "muted small", "Ils ont accès à cette page, mais jamais aux commandes ni à l'argent des restaurants."));
  for (const a of admins) {
    const row = el("div", "chips"); row.style.marginTop = "8px"; row.append(el("b", "", a.name), el("span", "muted", a.active ? "" : "(désactivé)"));
    if (a.name !== me.name) {
      const b = el("button", "small " + (a.active ? "danger" : ""), a.active ? "Désactiver" : "Réactiver"); b.type = "button";
      b.onclick = () => act(() => send(`/api/admin/admins/${a.id}/${a.active ? "deactivate" : "reactivate"}`), a.active ? `« ${a.name} » désactivé` : `« ${a.name} » réactivé`); row.append(b);
    } else row.append(el("span", "muted small", "c'est vous"));
    card.append(row);
  }
  const f = el("form", "chips"); f.style.marginTop = "12px";
  const n = field({ placeholder: "Nom", required: true, minLength: 2 }), p = field({ type: "password", placeholder: "Mot de passe (8+)", required: true, minLength: 8, autocomplete: "new-password" });
  f.append(n, p, el("button", "small", "Ajouter un administrateur"));
  f.onsubmit = (e) => { e.preventDefault(); act(() => send("/api/admin/admins", { name: n.value, password: p.value }), `Administrateur « ${n.value} » ajouté`); };
  card.append(f); return card;
}

function accountBlock() {
  const card = el("div", "card"); card.append(el("h2", "", "Mon mot de passe"));
  const f = el("form", "chips");
  const cur = field({ type: "password", placeholder: "Mot de passe actuel", required: true, autocomplete: "current-password" });
  const nw = field({ type: "password", placeholder: "Nouveau (8 caractères minimum)", required: true, minLength: 8, autocomplete: "new-password" });
  f.append(cur, nw, el("button", "small", "Changer"));
  f.onsubmit = (e) => { e.preventDefault(); act(() => send("/api/admin/me/password", { current_password: cur.value, new_password: nw.value }), "Mot de passe changé. Vos autres appareils sont déconnectés."); };
  card.append(f); return card;
}

let me = null;
async function load() {
  [overview, admins] = await Promise.all([api("/api/admin/overview"), api("/api/admin/admins")]);
  detail = selected ? await api(`/api/admin/restaurants/${selected}`).catch(() => null) : null;
  const main = document.getElementById("main"); main.replaceChildren();
  if (msgText) { const m = el("div", "card", msgText); m.style.cssText = "margin-bottom:16px;border-color:var(--wait)"; main.append(m); }
  main.append(overviewBlock(), restaurantsTable());
  if (detail) { const sp = el("div"); sp.style.height = "16px"; main.append(sp, detailBlock()); }
  const sp2 = el("div"); sp2.style.height = "16px"; main.append(sp2, newRestaurantBlock());
  const sp3 = el("div"); sp3.style.height = "16px"; main.append(sp3, adminsBlock());
  const sp4 = el("div"); sp4.style.height = "16px"; main.append(sp4, accountBlock());
}
(async () => { me = await init(); if (me) load().catch(() => {}); })();
