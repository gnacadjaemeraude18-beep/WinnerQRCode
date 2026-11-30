async function load() {
  const nums = await api("/api/cards");
  const main = document.getElementById("main");
  main.replaceChildren();
  const bar = el("div", "noprint"); bar.style.cssText = "display:flex;gap:10px;align-items:center;margin-bottom:16px;flex-wrap:wrap";
  const count = el("input", "field"); count.type = "number"; count.min = 1; count.max = 200; count.value = 10; count.style.width = "6em";
  const add = el("button", "small", "Ajouter des cartes");
  add.onclick = async () => { await api("/api/cards", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ count: +count.value }) }); load(); };
  const print = el("button", "small", "Imprimer"); print.onclick = () => window.print();
  bar.append(count, add, print, el("span", "muted", `${nums.length} cartes. Imprimez, puis mettez-les dans la boîte à l'entrée.`));
  const grid = el("div", "qrgrid");
  for (const n of nums) {
    const c = el("div", "qrcard"); const img = el("img"); img.src = `/api/cards/${n}/qr.png`; img.alt = `QR de la carte ${n}`;
    const copy = el("button", "small noprint", "Copier le lien"); copy.type = "button"; copy.style.marginTop = "6px";
    copy.onclick = async () => {   // le lien du QR code, à envoyer par message à quelqu'un qui ne peut pas scanner l'écran
      try { const { url } = await api(`/api/cards/${n}/link`); await navigator.clipboard.writeText(url); copy.textContent = "Lien copié"; }
      catch (e) { copy.textContent = "Copie impossible"; }
      setTimeout(() => { copy.textContent = "Copier le lien"; }, 2500);
    };
    c.append(img, el("b", "", `Carte ${n}`), el("br"), copy); grid.append(c);
  }
  main.append(bar, grid);
}
(async () => { if (await init()) load().catch(() => {}); })();
