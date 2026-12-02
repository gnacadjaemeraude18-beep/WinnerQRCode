// Menu du patron : catégories, plats avec description et photo.
let cats = [], items = [], msgText = "";
const armedDel = {};

const send = (path, method, body) => api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}
function field(tag, attrs = {}) { const e = el(tag, "field"); Object.assign(e, attrs); return e; }
function categorySelect(value) {
  const s = field("select"); s.setAttribute("aria-label", "Catégorie"); s.append(new Option("Sans catégorie", ""));
  for (const c of cats) s.append(new Option(c.name, c.id)); s.value = value === null || value === undefined ? "" : String(value); return s;
}

function categoriesCard() {
  const card = el("section", "card"); card.append(el("h2", "", "Catégories"));
  card.append(el("p", "muted", "Regroupez vos plats (Burgers, Boissons, Desserts…). Vos clients les voient dans cet ordre."));
  const add = el("form", "chips"); const name = field("input", { placeholder: "Nouvelle catégorie", maxLength: 40, required: true });
  add.append(name, el("button", "small", "Ajouter"));
  add.onsubmit = (e) => { e.preventDefault(); act(() => send("/api/menu/categories", "POST", { name: name.value }), `Catégorie « ${name.value} » ajoutée`); };
  card.append(add);
  cats.forEach((c, i) => {
    const row = el("div", "chips");
    const n = field("input", { value: c.name, maxLength: 40 }); n.classList.add("grow"); n.setAttribute("aria-label", `Nom de la catégorie ${c.name}`);
    const move = (d) => { const ids = cats.map((x) => x.id); [ids[i], ids[i + d]] = [ids[i + d], ids[i]]; act(() => send("/api/menu/categories/order", "PUT", { ids }), "Ordre enregistré"); };
    const up = el("button", "small", "↑"); up.type = "button"; up.disabled = i === 0; up.setAttribute("aria-label", "Monter"); up.onclick = () => move(-1);
    const down = el("button", "small", "↓"); down.type = "button"; down.disabled = i === cats.length - 1; down.setAttribute("aria-label", "Descendre"); down.onclick = () => move(1);
    const save = el("button", "small", "Renommer"); save.type = "button"; save.onclick = () => act(() => send(`/api/menu/categories/${c.id}`, "PATCH", { name: n.value }), "Catégorie renommée");
    const del = el("button", "small danger", armedDel[c.id] ? "Confirmer ?" : "Supprimer"); del.type = "button";
    del.onclick = () => {
      if (!armedDel[c.id]) { armedDel[c.id] = true; del.textContent = "Confirmer ?"; setTimeout(() => { delete armedDel[c.id]; if (del.isConnected) del.textContent = "Supprimer"; }, 4000); return; }
      delete armedDel[c.id]; act(() => send(`/api/menu/categories/${c.id}`, "DELETE"), `« ${c.name} » supprimée (ses plats sont gardés, sans catégorie)`);
    };
    row.append(n, up, down, save, del); card.append(row);
  });
  return card;
}

function newItemCard() {
  const card = el("section", "card"); card.append(el("h2", "", "Nouveau plat"));
  const f = el("form", "fields");
  const name = field("input", { placeholder: "Nom du plat", required: true, maxLength: 80 });
  const price = field("input", { type: "number", min: 0, placeholder: "Prix (F)", required: true });
  const cat = categorySelect(null);
  const desc = field("textarea", { placeholder: "Description (facultatif) : ingrédients, accompagnement…", maxLength: 200, rows: 2 }); desc.className = "field wide";
  f.append(name, price, cat, desc, el("button", "", "Ajouter le plat"));
  f.onsubmit = (e) => { e.preventDefault(); act(() => send("/api/menu/items", "POST", { name: name.value, price: +price.value, description: desc.value, category_id: cat.value ? +cat.value : null }), `« ${name.value} » ajouté`); };
  card.append(f); return card;
}

function itemCard(it) {
  const card = el("div", "card item");
  const left = el("div", "stack start");
  if (it.photo) { const i = el("img", "thumb"); i.src = it.photo; i.alt = it.name; left.append(i); } else left.append(el("div", "thumb", "Pas de photo"));
  const file = el("input"); file.type = "file"; file.accept = "image/png,image/jpeg,image/webp"; file.hidden = true;
  file.onchange = () => { if (file.files[0]) act(() => api(`/api/menu/items/${it.id}/photo`, { method: "POST", body: file.files[0] }), `Photo de « ${it.name} » enregistrée`); };
  const pick = el("button", "small", it.photo ? "Changer la photo" : "Ajouter une photo"); pick.type = "button"; pick.onclick = () => file.click();
  left.append(pick, file);
  if (it.photo) { const rm = el("button", "small danger", "Retirer la photo"); rm.type = "button"; rm.onclick = () => act(() => send(`/api/menu/items/${it.id}/photo`, "DELETE"), "Photo retirée"); left.append(rm); }

  const right = el("div", "fields");
  const name = field("input", { value: it.name, maxLength: 80 }); const price = field("input", { type: "number", min: 0, value: it.price });
  name.setAttribute("aria-label", `Nom du plat ${it.name}`); price.setAttribute("aria-label", `Prix de ${it.name}, en francs`);
  const cat = categorySelect(it.category_id);
  const desc = field("textarea", { value: it.description, maxLength: 200, rows: 2, placeholder: "Description (facultatif)" }); desc.className = "field wide";
  const save = el("button", "small", "Enregistrer"); save.type = "button";
  save.onclick = () => act(() => send(`/api/menu/items/${it.id}`, "PATCH", { name: name.value, price: +price.value, description: desc.value, category_id: cat.value ? +cat.value : null }), `« ${name.value} » enregistré`);
  const tog = el("button", "small " + (it.available ? "" : "danger"), it.available ? "Disponible" : "Indisponible"); tog.type = "button";
  tog.onclick = () => act(() => send(`/api/menu/items/${it.id}`, "PATCH", { available: !it.available }), `« ${it.name} » ${it.available ? "retiré du menu" : "remis au menu"}`);
  const actions = el("div", "chips"); actions.className = "chips wide"; actions.append(tog, save);
  right.append(name, price, cat, desc, actions);
  card.append(left, right); return card;
}

async function load() {
  [cats, items] = await Promise.all([api("/api/menu/categories"), api("/api/menu/items")]);
  const main = document.getElementById("main"); main.replaceChildren();
  if (msgText) main.append(banner(msgText, msgText.startsWith("Erreur") ? "bad" : "ok"));
  main.append(categoriesCard(), newItemCard());
  if (!items.length) { const e = el("div", "empty"); e.append(el("b", "", "Aucun plat pour l'instant"), "Ajoutez le premier avec le formulaire « Nouveau plat »."); main.append(e); return; }
  const groups = [...cats.map((c) => [c.name, items.filter((i) => i.category_id === c.id)]), [cats.length ? "Sans catégorie" : "Plats", items.filter((i) => i.category_id === null)]];
  for (const [title, list] of groups) {
    if (!list.length) continue;
    main.append(el("h2", "section-title", `${title} (${list.length})`));
    const g = el("div", "stack");
    for (const it of list) g.append(itemCard(it));
    main.append(g);
  }
}
(async () => { if (await init()) load().catch(() => {}); })();
