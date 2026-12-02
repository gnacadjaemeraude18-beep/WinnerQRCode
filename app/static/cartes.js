async function load() {
  const [nums, ident] = await Promise.all([api("/api/cards"), api("/api/restaurant")]);
  const main = document.getElementById("main");
  main.replaceChildren();
  const bar = el("div", "row noprint");
  const count = el("input", "field narrow"); count.type = "number"; count.min = 1; count.max = 200; count.value = 10; count.setAttribute("aria-label", "Nombre de cartes à ajouter");
  const add = el("button", "", "Ajouter des cartes");
  add.onclick = async () => { await api("/api/cards", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ count: +count.value }) }); load(); };
  const print = el("button", "small", "Imprimer les cartes"); print.onclick = () => window.print();
  bar.append(count, add, print, el("span", "muted", `${nums.length} carte${nums.length > 1 ? "s" : ""}. Imprimez-les, puis mettez-les dans la boîte à l'entrée.`));
  const grid = el("div", "qrgrid");
  for (const n of nums) {
    const c = el("div", "qrcard"), band = el("div", "qrband");
    if (ident.logo) { const lg = el("img"); lg.src = ident.logo; lg.alt = ""; lg.width = 34; lg.height = 34; band.append(lg); }
    band.append(el("span", "", ident.name)); band.lastChild.translate = false;
    const img = el("img"); img.src = `/api/cards/${n}/qr.png`; img.alt = `QR code de la carte ${n}`; img.width = 220; img.height = 220;
    const copy = el("button", "small noprint", "Copier le lien"); copy.type = "button";
    copy.onclick = async () => {   // le lien du QR code, à envoyer par message à quelqu'un qui ne peut pas scanner l'écran
      try { const { url } = await api(`/api/cards/${n}/link`); await navigator.clipboard.writeText(url); copy.textContent = "Lien copié"; }
      catch (e) { copy.textContent = "Copie impossible"; }
      setTimeout(() => { copy.textContent = "Copier le lien"; }, 2500);
    };
    c.append(band, img, el("p", "qrcta", "Scannez pour commander"), el("p", "qrno", `Carte ${n}`),
      el("p", "qrnote", "Commandez et payez depuis votre téléphone."), copy); grid.append(c);
  }
  main.append(bar, grid);
}
(async () => { if (await init()) load().catch(() => {}); })();
