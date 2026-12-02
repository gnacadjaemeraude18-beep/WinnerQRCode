const iso = (d) => d.toLocaleDateString("sv-SE");  // AAAA-MM-JJ en heure locale
const MOYEN = { cash: "Espèces", mobile_money: "Mobile Money", dev: "Test" };
let start = iso(new Date(Date.now() - 6 * 864e5)), end = iso(new Date()), openDay = null;

const hour = (utc) => new Date(utc.replace(" ", "T") + "Z").toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
const dayLabel = (d) => new Date(d + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
const daysAgo = (n) => iso(new Date(Date.now() - n * 864e5));
const PRESETS = [["Aujourd'hui", () => [iso(new Date()), iso(new Date())]], ["7 jours", () => [daysAgo(6), iso(new Date())]],
  ["30 jours", () => [daysAgo(29), iso(new Date())]], ["Ce mois", () => { const n = new Date(); return [iso(new Date(n.getFullYear(), n.getMonth(), 1)), iso(n)]; }]];

function filters() {
  const f = el("form", "row noprint");
  const mk = (label, v) => { const w = el("label", "stack", label); const i = el("input", "field"); i.type = "date"; i.value = v; i.required = true; w.append(i); return [w, i]; };
  const [w1, i1] = mk("Du", start), [w2, i2] = mk("Au", end);
  const go = el("button", "", "Afficher"); f.append(w1, w2, go);
  const seg = el("div", "segments");
  for (const [label, range] of PRESETS) {
    const b = el("button", "small", label); b.type = "button";
    b.onclick = () => { [start, end] = range(); openDay = null; load(); };
    seg.append(b);
  }
  f.append(seg);
  f.onsubmit = (e) => { e.preventDefault(); start = i1.value; end = i2.value; openDay = null; load(); };
  return f;
}

async function showDay(day) {
  openDay = day;
  const orders = await api(`/api/history/orders?day=${day}`);
  const box = document.getElementById("detail"); box.replaceChildren();
  document.querySelectorAll("tr[data-day]").forEach((r) => r.classList.toggle("sel", r.dataset.day === day));
  const card = el("section", "card"); card.append(el("h2", "", dayLabel(day)));
  const sum = orders.reduce((a, o) => a + o.total, 0);
  card.append(el("p", "muted", `${orders.length} commande${orders.length > 1 ? "s" : ""} payée${orders.length > 1 ? "s" : ""}, ${fcfa(sum)} au total.`));
  const t = el("table"), h = el("tr");
  for (const x of ["Heure", "Carte", "Plats", "Paiement", "Encaissé par"]) h.append(el("th", "", x)); h.append(el("th", "num", "Montant")); t.append(h);
  for (const o of orders) {
    const tr = el("tr");
    tr.append(el("td", "num", hour(o.paid_at)), el("td", "", `Carte ${o.card_number}`),
      el("td", "", o.lines.map((l) => `${l.qty}× ${l.name}`).join(", ")),
      el("td", "", MOYEN[o.payment_method] || "—"), el("td", "", o.cashier || "—"), el("td", "num", fcfa(o.total)));
    t.append(tr);
  }
  const wrap = el("div", "scroll"); wrap.append(t); card.append(wrap); box.append(card);
  box.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
}

async function load() {
  const d = await api(`/api/history?start=${start}&end=${end}`);
  const main = document.getElementById("main"); main.replaceChildren(filters());

  const hero = el("section", "hero");
  hero.append(el("span", "muted", "Chiffre sur la période"), el("div", "value", fcfa(d.totals.revenue)),
    el("p", "", d.totals.orders === 0 ? "Aucune commande payée sur cette période." : `${d.totals.orders} commande${d.totals.orders > 1 ? "s" : ""} payée${d.totals.orders > 1 ? "s" : ""}.`));
  const stats = el("div", "stats");
  const stat = (l, v) => { const s = el("div"); s.append(el("span", "muted small", l), el("b", "", v)); return s; };
  stats.append(stat("Espèces", fcfa(d.totals.cash)), stat("Mobile Money", fcfa(d.totals.mobile_money)));
  main.append(hero, stats);

  const card = el("section", "card"); card.append(el("h2", "", "Jour par jour"));
  if (!d.days.length) card.append(el("p", "muted", "Aucune vente sur cette période."));
  else {
    const t = el("table"), h = el("tr");
    for (const x of ["Jour", "Commandes"]) h.append(el("th", "", x));
    for (const x of ["Espèces", "Mobile Money", "Total", ""]) h.append(el("th", "num", x)); t.append(h);
    for (const day of d.days) {
      const tr = el("tr"); tr.dataset.day = day.day;
      const b = el("button", "small", "Voir le détail"); b.onclick = () => showDay(day.day);
      const last = el("td", "num"); last.append(b);
      const first = el("td"); first.append(el("b", "", dayLabel(day.day)));
      if (day.cash_by_cashier.length) first.append(el("div", "muted small", "Espèces : " + day.cash_by_cashier.map((c) => `${c.name} ${fcfa(c.total)}`).join(", ")));
      tr.append(first, el("td", "num", String(day.orders)), el("td", "num", fcfa(day.cash)),
        el("td", "num", fcfa(day.mobile_money)), el("td", "num", fcfa(day.revenue)), last);
      t.append(tr);
    }
    const wrap = el("div", "scroll"); wrap.append(t); card.append(wrap);
  }
  main.append(card);
  const det = el("div"); det.id = "detail"; main.append(det);  // détail du jour juste sous le tableau
  if (d.top_items.length) {
    const tc = el("section", "card"); tc.append(el("h2", "", "Plats les plus vendus sur la période"));
    const max = Math.max(...d.top_items.map((i) => i.qty)), t = el("table");
    for (const i of d.top_items) {
      const r = el("tr"), n = el("td", "", i.name), bar = el("span", "bar-fill"); bar.style.width = `${Math.max(3, Math.round((i.qty / max) * 100))}%`; n.append(bar);
      r.append(n, el("td", "num", `${i.qty}×`), el("td", "num", fcfa(i.amount))); t.append(r);
    }
    const wrap = el("div", "scroll"); wrap.append(t); tc.append(wrap); main.append(tc);
  }
  if (openDay) showDay(openDay);
}
(async () => { if (await init()) load().catch(() => {}); })();
