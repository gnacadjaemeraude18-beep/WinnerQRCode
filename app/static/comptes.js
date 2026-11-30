const ROLES = { caissier: "Caissier", cuisine: "Cuisine", patron: "Patron" };
let me = null;

async function post(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
}

let last = { text: "", bad: false };  // gardé pour survivre au rafraîchissement de la liste
function message(text, bad) {
  last = { text, bad };
  const m = document.getElementById("msg");
  if (m) { m.textContent = text; m.style.color = bad ? "var(--danger)" : "var(--ok)"; }
}

async function act(fn, okText) {
  try { await fn(); last = { text: okText, bad: false }; await load(); } catch (e) { message(e.message, true); }
}

function newAccountForm() {
  const card = el("div", "card");
  card.append(el("h2", "", "Nouveau compte"));
  const form = el("form"); form.style.cssText = "display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));align-items:end";
  const name = el("input"); name.placeholder = "Nom"; name.required = true; name.autocomplete = "off";
  const role = el("select"); for (const [v, l] of Object.entries(ROLES)) role.append(new Option(l, v));
  const pw = el("input"); pw.type = "password"; pw.placeholder = "Mot de passe (6+)"; pw.minLength = 6; pw.required = true; pw.autocomplete = "new-password";
  for (const i of [name, role, pw]) i.className = "field";
  form.append(name, role, pw, el("button", "", "Créer"));
  form.onsubmit = (e) => {
    e.preventDefault();
    act(() => post("/api/users", { name: name.value.trim(), role: role.value, password: pw.value }), `Compte « ${name.value.trim()} » créé`);
  };
  card.append(form);
  return card;
}

function row(u) {
  const tr = el("tr");
  tr.append(el("td", "", u.name), el("td", "", ROLES[u.role]));
  const st = el("td", "", u.active ? "Actif" : "Désactivé"); st.style.color = u.active ? "var(--ok)" : "var(--muted)";
  const actions = el("td", "num");
  const pwBtn = el("button", "small", "Mot de passe");
  pwBtn.onclick = () => {
    const input = el("input", "field"); input.type = "password"; input.placeholder = "Nouveau mot de passe"; input.minLength = 6;
    const ok = el("button", "small", "OK");
    ok.onclick = () => act(() => post(`/api/users/${u.id}/password`, { password: input.value }), `Mot de passe de « ${u.name} » changé`);
    actions.replaceChildren(input, ok); input.focus();
  };
  const toggle = el("button", "small " + (u.active ? "danger" : ""), u.active ? "Désactiver" : "Réactiver");
  toggle.disabled = u.active && me && u.name === me.name;   // on ne coupe pas son propre compte
  toggle.onclick = () => act(() => post(`/api/users/${u.id}/${u.active ? "deactivate" : "reactivate"}`),
    u.active ? `« ${u.name} » désactivé` : `« ${u.name} » réactivé`);
  actions.append(pwBtn, toggle);
  tr.append(st, actions);
  return tr;
}

async function load() {
  const users = await api("/api/users");
  const main = document.getElementById("main");
  main.replaceChildren(newAccountForm());
  const msg = el("div", "muted"); msg.id = "msg"; msg.textContent = last.text; msg.style.color = last.bad ? "var(--danger)" : "var(--ok)"; msg.style.minHeight = "1.4em"; msg.style.margin = "4px 0 12px";
  const card = el("div", "card"); card.append(el("h2", "", "Comptes"));
  const t = el("table");
  const head = el("tr"); for (const h of ["Nom", "Rôle", "État", ""]) head.append(el("th", h ? "" : "num", h));
  t.append(head);
  for (const u of users) t.append(row(u));
  card.append(t);
  main.append(msg, card);
}

(async () => { me = await init(); if (me) load().catch(() => {}); })();
