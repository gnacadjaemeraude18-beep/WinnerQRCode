const iso = (d) => d.toLocaleDateString("sv-SE");  // AAAA-MM-JJ en heure locale
const MOYEN = { cash: "Espèces", mobile_money: "Mobile Money", dev: "Test" };
let start = iso(new Date(Date.now() - 6 * 864e5)), end = iso(new Date()), openDay = null;

const hour = (utc) => new Date(utc.replace(" ", "T") + "Z").toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
const dayLabel = (d) => new Date(d + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });

const daysAgo = (n) => iso(new Date(Date.now() - n * 864e5));
const PRESETS = [["Aujourd'hui", () => [iso(new Date()), iso(new Date())]], ["7 jours", () => [daysAgo(6), iso(new Date())]],
  ["30 jours", () => [daysAgo(29), iso(new Date())]], ["Ce mois", () => { const n = new Date(); return [iso(new Date(n.getFullYear(), n.getMonth(), 1)), iso(n)]; }]];

function filters() {
  const f = el("form", "noprint"); f.style.cssText = "display:flex;gap:10px;align-items:end;flex-wrap:wrap;margin-bottom:20px";
  const mk = (label, v) => { const w = el("label", "muted", label + " "); const i = el("input", "field"); i.type = "date"; i.value = v; i.required = true; w.append(el("br"), i); return [w, i]; };
  const [w1, i1] = mk("Du", start), [w2, i2] = mk("Au", end);
  f.append(w1, w2, el("button", "small", "Afficher"));
  for (const [label, range] of PRESETS) {
    const b = el("button", "small", label); b.type = "button";
    b.onclick = () => { [start, end] = range(); openDay = null; load(); };
    f.append(b);
  }
  f.onsubmit = (e) => { e.preventDefault(); start = i1.value; end = i2.value; openDay = null; load(); };
  return f;
}

async function showDay(day) {
  openDay = day;
  const orders = await api(`/api/history/orders?day=${day}`);
  const box = document.getElementById("detail"); box.replaceChildren();
  document.querySelectorAll("tr[data-day]").forEach((r) => { r.style.background = r.dataset.day === day ? "var(--line)" : ""; });
  const card = el("div", "card"); card.append(el("h2", "", dayLabel(day)));
  const t = el("table");
  const h = el("tr"); for (const x of ["Heure", "Carte", "Plats", "Paiement", "Encaissé par"]) h.append(el("th", "", x)); h.append(el("th", "num", "Montant")); t.append(h);
  for (const o of orders) {
    const tr = el("tr");
    tr.append(el("td", "", hour(o.paid_at)), el("td", "", `Carte ${o.card_number}`),
      el("td", "", o.lines.map((l) => `${l.qty}× ${l.name}`).join(", ")),
      el("td", "", MOYEN[o.payment_method] || "—"), el("td", "", o.cashier || "—"), el("td", "num", fcfa(o.total)));
    t.append(tr);
  }
  const sum = orders.reduce((a, o) => a + o.total, 0);
  card.append(el("div", "muted", `${orders.length} commande(s) payée(s), ${fcfa(sum)}`), t); box.append(card);
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function load() {
  const d = await api(`/api/history?start=${start}&end=${end}`);
  const main = document.getElementById("main"); main.replaceChildren(filters());
  const kpis = el("div", "kpis");
  const k = (l, v) => { const c = el("div", "card kpi"); c.append(el("span", "muted", l), el("b", "", v)); kpis.append(c); };
  k("Chiffre sur la période", fcfa(d.totals.revenue)); k("Commandes payées", String(d.totals.orders));
  k("Espèces", fcfa(d.totals.cash)); k("Mobile Money", fcfa(d.totals.mobile_money));
  main.append(kpis);

  const card = el("div", "card"); card.append(el("h2", "", "Jour par jour"));
  if (!d.days.length) card.append(el("div", "muted", "Aucune vente sur cette période."));
  else {
    const t = el("table"); const h = el("tr");
    for (const x of ["Jour", "Commandes"]) h.append(el("th", "", x));
    for (const x of ["Espèces", "Mobile Money", "Total", ""]) h.append(el("th", "num", x)); t.append(h);
    for (const day of d.days) {
      const tr = el("tr"); tr.dataset.day = day.day; const b = el("button", "small", "Détail"); b.onclick = () => showDay(day.day);
      const last = el("td", "num"); last.append(b);
      tr.append(el("td", "", dayLabel(day.day)), el("td", "", String(day.orders)), el("td", "num", fcfa(day.cash)),
        el("td", "num", fcfa(day.mobile_money)), el("td", "num", fcfa(day.revenue)), last);
      t.append(tr);
      if (day.cash_by_cashier.length) {
        const sub = el("tr"); const c = el("td", "muted", "Espèces : " + day.cash_by_cashier.map((c) => `${c.name} ${fcfa(c.total)}`).join(" · "));
        c.colSpan = 6; c.style.cssText = "font-size:.85rem;padding-top:0"; sub.append(c); t.append(sub);
      }
    }
    card.append(t);
  }
  main.append(card);
  const det = el("div"); det.id = "detail"; main.append(det);  // détail du jour juste sous le tableau
  if (d.top_items.length) {
    const tc = el("div", "card"); tc.append(el("h2", "", "Plats les plus vendus sur la période"));
    const t = el("table"); for (const i of d.top_items) { const r = el("tr"); r.append(el("td", "", i.name), el("td", "num", `${i.qty}×`), el("td", "num", fcfa(i.amount))); t.append(r); }
    tc.append(t); main.append(tc);
  }
  if (openDay) showDay(openDay);
}
(async () => { if (await init()) load().catch(() => {}); })();
