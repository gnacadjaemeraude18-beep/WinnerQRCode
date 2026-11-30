// Utilitaires communs aux pages du personnel (clé stockée dans ce navigateur).
const KEY = "staffKey";

function askKey() {
  if (document.querySelector(".overlay")) return;
  const o = document.createElement("div");
  o.className = "overlay";
  o.innerHTML = '<form><h1>Accès personnel</h1><input id="k" type="password" placeholder="Clé du personnel" autofocus><button>Entrer</button></form>';
  o.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    localStorage.setItem(KEY, o.querySelector("#k").value);
    location.reload();
  };
  document.body.append(o);
}

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "X-Staff-Key": localStorage.getItem(KEY) || "" } });
  if (r.status === 401) { askKey(); throw new Error("clé invalide"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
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

function poll(fn, ms = 3000) {
  const dot = document.getElementById("dot");
  const tick = async () => {
    try { await fn(); dot.className = "dot"; } catch (e) { dot.className = "dot off"; }
  };
  if (!localStorage.getItem(KEY)) askKey(); else { tick(); setInterval(tick, ms); }
}
const fcfa = (n) => n.toLocaleString("fr-FR") + " F";
