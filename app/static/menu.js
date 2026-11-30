let msgText = "";
async function call(path, method, body) {
  return api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}
async function act(fn, ok) {
  try { await fn(); msgText = ok; } catch (e) { msgText = "Erreur : " + e.message; }
  await load();
}

function addForm() {
  const card = el("div", "card"); card.append(el("h2", "", "Nouveau plat"));
  const f = el("form"); f.style.cssText = "display:grid;gap:10px;grid-template-columns:2fr 1fr auto;align-items:end";
  const name = el("input", "field"); name.placeholder = "Nom du plat"; name.required = true;
  const price = el("input", "field"); price.type = "number"; price.min = 0; price.placeholder = "Prix (F)"; price.required = true;
  f.append(name, price, el("button", "", "Ajouter"));
  f.onsubmit = (e) => { e.preventDefault(); act(() => call("/api/menu/items", "POST", { name: name.value, price: +price.value }), `« ${name.value} » ajouté`); };
  card.append(f); return card;
}

function row(it) {
  const tr = el("tr");
  const name = el("input", "field"); name.value = it.name; name.style.width = "100%";
  const price = el("input", "field"); price.type = "number"; price.min = 0; price.value = it.price; price.style.width = "7em";
  const save = el("button", "small", "Enregistrer");
  save.onclick = () => act(() => call(`/api/menu/items/${it.id}`, "PATCH", { name: name.value, price: +price.value }), `« ${name.value} » enregistré`);
  const tog = el("button", "small " + (it.available ? "" : "danger"), it.available ? "Disponible" : "Indisponible");
  tog.onclick = () => act(() => call(`/api/menu/items/${it.id}`, "PATCH", { available: !it.available }), `« ${it.name} » ${it.available ? "retiré du menu" : "remis au menu"}`);
  const c1 = el("td"); c1.append(name); const c2 = el("td"); c2.append(price, " F"); const c3 = el("td", "num"); c3.append(tog, save);
  tr.append(c1, c2, c3); return tr;
}

async function load() {
  const items = await api("/api/menu/items");
  const main = document.getElementById("main");
  main.replaceChildren(addForm());
  const msg = el("div", "muted", msgText); msg.style.margin = "8px 0"; msg.style.minHeight = "1.4em";
  const card = el("div", "card"); card.append(el("h2", "", "Plats du restaurant"));
  if (!items.length) card.append(el("div", "muted", "Aucun plat pour l'instant : ajoutez le premier ci-dessus."));
  else { const t = el("table"); for (const it of items) t.append(row(it)); card.append(t); }
  main.append(msg, card);
}
(async () => { if (await init()) load().catch(() => {}); })();
