// « Mon restaurant » : logo, nom, couleur (automatique par défaut), mode de service, et un aperçu de ce que verra le client.
let ident = null, msg = "", draftColor = null, previewTheme = null, timer = null;

const post = (path, body) => api(path, { method: "POST", body });
async function save(fields, okText) {
  try { ident = await api("/api/restaurant", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(fields) }); msg = okText; draftColor = null; }
  catch (e) { msg = "Erreur : " + e.message; }
  render();
}

function mock(mode, t, ident) {
  // Une maquette de l'écran du client, avec les couleurs que le système déduit (clair ou sombre).
  // Les couleurs viennent du thème calculé par le serveur : elles ne peuvent pas être des classes fixes.
  const dark = mode === "dark", k = t[mode];
  const surface = dark ? "#17211c" : "#ffffff", bg = dark ? "#0e1512" : "#f4f6f5", fg = dark ? "#e8efeb" : "#14201b", line = dark ? "#2d3b34" : "#d6dfda";
  const box = el("div", "mock"); box.style.cssText = `background:${bg};color:${fg};border-color:${line};font:15px system-ui,sans-serif`;
  const top = el("div"); top.style.cssText = `display:flex;align-items:center;gap:10px;padding:10px 12px;background:${surface};border-bottom:1px solid ${line}`;
  if (ident.logo) { const i = el("img"); i.src = ident.logo; i.alt = ""; i.style.cssText = "width:32px;height:32px;object-fit:contain;border-radius:8px"; top.append(i); }
  const name = el("b", "", ident.name); name.style.flex = "1";
  const chip = el("span", "", "Carte 6"); chip.style.cssText = `background:${k.accent_soft};color:${k.accent};padding:3px 10px;border-radius:99px;font-weight:600;font-size:13px`;
  top.append(name, chip);
  const body = el("div"); body.style.cssText = "padding:12px;display:flex;flex-direction:column;gap:10px";
  const dish = el("div"); dish.style.cssText = `background:${surface};border:1px solid ${line};border-radius:12px;padding:10px 12px;display:flex;justify-content:space-between;align-items:center`;
  const d = el("div"); const price = el("span", "", "3 500 F"); price.style.opacity = ".7"; d.append(el("b", "", "Poulet braisé"), el("br"), price);
  const plus = el("span", "", "+"); plus.style.cssText = `background:${k.accent};color:${k.accent_fg};width:34px;height:34px;border-radius:10px;display:grid;place-items:center;font-weight:700`;
  dish.append(d, plus);
  const btn = el("div", "", "Voir ma commande (2 plats), 7 500 F"); btn.style.cssText = `background:${k.accent};color:${k.accent_fg};text-align:center;padding:12px;border-radius:12px;font-weight:700`;
  const status = el("div", "", ident.service_mode === "comptoir" ? "Prête ! Venez la récupérer au comptoir." : "Prête ! On vous l'apporte à votre table.");
  status.style.cssText = `background:${k.accent_soft};padding:10px 12px;border-radius:10px`;
  body.append(dish, btn, status); box.append(top, body);
  const wrap = el("div"); wrap.append(el("span", "muted small", dark ? "Thème sombre" : "Thème clair"), box); return wrap;
}

function render() {
  const main = document.getElementById("main"); main.replaceChildren();
  if (msg) main.append(banner(msg, msg.startsWith("Erreur") ? "bad" : "ok"));

  // --- identité ---
  const id = el("section", "card"); id.append(el("h2", "", "Identité"));
  const row = el("div", "row");
  const logo = el("div", "logo-box");
  if (ident.logo) { const i = el("img"); i.src = ident.logo; i.alt = "Logo"; logo.append(i); } else logo.textContent = "Pas de logo";
  const side = el("div", "stack start");
  const file = el("input"); file.type = "file"; file.accept = "image/png,image/jpeg,image/webp"; file.hidden = true;
  file.onchange = async () => { if (!file.files[0]) return; try { ident = await post("/api/restaurant/logo", file.files[0]); draftColor = null; msg = ident.color_is_auto ? "Logo enregistré. La couleur du restaurant a été déduite du logo." : "Logo enregistré."; } catch (e) { msg = "Erreur : " + e.message; } render(); };
  const pick = el("button", "small", ident.logo ? "Changer le logo" : "Ajouter mon logo"); pick.type = "button"; pick.onclick = () => file.click();
  side.append(pick, file);
  if (ident.logo) { const rm = el("button", "small danger", "Retirer le logo"); rm.type = "button"; rm.onclick = async () => { ident = await api("/api/restaurant/logo", { method: "DELETE" }); msg = "Logo retiré."; render(); }; side.append(rm); }
  side.append(el("span", "muted small", "PNG, JPEG ou WebP, 5 Mo maximum. Un fond transparent convient très bien."));
  row.append(logo, side); id.append(row);
  const nameLab = el("label", "stack", "Nom du restaurant"); const name = el("input", "field"); name.value = ident.name; name.maxLength = 80;
  nameLab.append(name); id.append(nameLab);
  main.append(id);

  // --- couleur ---
  const col = el("section", "card"); col.append(el("h2", "", "Couleur"));
  col.append(el("p", "muted", "L'écran de vos clients et vos écrans de travail prennent cette couleur. Les contrastes, le thème sombre et les boutons s'ajustent tout seuls pour rester lisibles."));
  const auto = el("label", "check"); const cb = el("input"); cb.type = "checkbox"; cb.checked = draftColor === null ? ident.color_is_auto : false;
  auto.append(cb, ident.logo_color ? "Automatique : la couleur de mon logo" : "Automatique (ajoutez un logo pour qu'elle en soit déduite)");
  const pickRow = el("div", "row");
  const color = el("input", "swatch"); color.type = "color"; color.value = draftColor || ident.color; color.disabled = cb.checked; color.setAttribute("aria-label", "Couleur du restaurant");
  const hex = el("code", "", (draftColor || ident.color).toUpperCase());
  cb.onchange = () => { if (cb.checked) { draftColor = null; color.disabled = true; color.value = ident.logo_color || "#0e8a5f"; hex.textContent = color.value.toUpperCase(); refreshPreview(ident.logo_color || null); } else { color.disabled = false; draftColor = color.value; refreshPreview(color.value); } };
  color.oninput = () => { draftColor = color.value; hex.textContent = color.value.toUpperCase(); cb.checked = false; refreshPreview(color.value); };
  pickRow.append(color, hex); col.append(auto, pickRow); main.append(col);

  // --- mode de service ---
  const sv = el("section", "card"); sv.append(el("h2", "", "Mode de service"));
  const modes = [["table", "À table", "On apporte la commande à la table du client (carte posée sur la table)."], ["comptoir", "Au comptoir", "Le client vient récupérer sa commande au comptoir avec sa carte (fast food)."]];
  let chosen = ident.service_mode;
  const mRow = el("div", "choices");
  for (const [v, t, d] of modes) {
    const l = el("label", "choice"); const r = el("input"); r.type = "radio"; r.name = "mode"; r.value = v; r.checked = chosen === v;
    r.onchange = () => { chosen = v; ident = { ...ident, service_mode: v }; refreshPreview(undefined, true); };
    const w = el("div"); w.append(el("b", "", t), el("div", "muted small", d)); l.append(r, w); mRow.append(l);
  }
  sv.append(mRow); main.append(sv);

  // --- aperçu ---
  const pv = el("section", "card"); pv.append(el("h2", "", "Aperçu de l'écran du client"));
  const pr = el("div", "preview"); pr.id = "preview";
  pv.append(pr); main.append(pv);
  window.drawPreview = (t) => { pr.replaceChildren(mock("light", t, ident), mock("dark", t, ident)); };
  window.drawPreview(previewTheme || ident.theme);

  const saveBtn = el("button", "", "Enregistrer"); saveBtn.type = "button";
  saveBtn.onclick = () => save({ name: name.value.trim(), service_mode: chosen, brand_color: cb.checked ? null : color.value }, "Réglages enregistrés.");
  main.append(saveBtn);
}

function refreshPreview(color, keep) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try { previewTheme = keep ? previewTheme : (color ? await api(`/api/theme?color=${encodeURIComponent(color)}`) : ident.theme); } catch (e) { return; }
    if (window.drawPreview) window.drawPreview(previewTheme || ident.theme);
  }, 150);
}

(async () => { if (await init()) { ident = await api("/api/restaurant"); render(); } })();
