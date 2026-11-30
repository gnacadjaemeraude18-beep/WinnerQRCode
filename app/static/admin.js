let msgText = "";
async function post(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
}
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}

function createForm() {
  const card = el("div", "card"); card.append(el("h2", "", "Nouveau restaurant"));
  const f = el("form"); f.style.cssText = "display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));align-items:end";
  const mk = (ph, type = "text") => { const i = el("input", "field"); i.placeholder = ph; i.type = type; i.required = true; return i; };
  const name = mk("Nom du restaurant"), slug = mk("Adresse (ex : chez-ayaba)"), pn = mk("Nom du patron"), pp = mk("Mot de passe du patron", "password");
  pp.minLength = 6; slug.pattern = "[a-z0-9][a-z0-9\\-]{1,38}[a-z0-9]"; slug.title = "minuscules, chiffres et tirets";
  const cards = el("input", "field"); cards.type = "number"; cards.value = 20; cards.min = 0; cards.max = 200; cards.title = "Nombre de cartes QR";
  const demo = el("label", "muted"); const cb = el("input"); cb.type = "checkbox"; demo.append(cb, " Menu d'exemple");
  f.append(name, slug, pn, pp, cards, demo, el("button", "", "Créer"));
  f.onsubmit = (e) => { e.preventDefault();
    act(() => post("/api/admin/restaurants", { name: name.value, slug: slug.value, patron_name: pn.value, patron_password: pp.value, cards: +cards.value, demo_menu: cb.checked }),
      `Restaurant créé : /r/${slug.value}/patron`); };
  card.append(f); return card;
}

async function load() {
  const list = await api("/api/admin/restaurants");
  const main = document.getElementById("main");
  main.replaceChildren(createForm());
  const msg = el("div", "muted", msgText); msg.style.margin = "8px 0"; msg.style.minHeight = "1.4em";
  const card = el("div", "card"); card.append(el("h2", "", `Restaurants (${list.length})`));
  if (!list.length) card.append(el("div", "muted", "Aucun restaurant : créez le premier ci-dessus."));
  else {
    const t = el("table"); const h = el("tr"); for (const x of ["Restaurant", "Adresse", "État", "Comptes", "Commandes payées", ""]) h.append(el("th", "", x)); t.append(h);
    for (const r of list) {
      const tr = el("tr"); const a = el("a", "", `/r/${r.slug}/patron`); a.href = `/r/${r.slug}/patron`; a.style.color = "var(--info)";
      const adr = el("td"); adr.append(a);
      const st = el("td", "", r.active ? "Actif" : "Suspendu"); st.style.color = r.active ? "var(--ok)" : "var(--danger)";
      const b = el("button", "small " + (r.active ? "danger" : ""), r.active ? "Suspendre" : "Réactiver");
      b.onclick = () => act(() => post(`/api/admin/restaurants/${r.id}/${r.active ? "suspend" : "activate"}`), `« ${r.name} » ${r.active ? "suspendu" : "réactivé"}`);
      const last = el("td", "num"); last.append(b);
      tr.append(el("td", "", r.name), adr, st, el("td", "", String(r.users)), el("td", "", String(r.paid_orders)), last); t.append(tr);
    }
    card.append(t);
  }
  main.append(msg, card);
}
(async () => { if (await init()) load().catch(() => {}); })();
