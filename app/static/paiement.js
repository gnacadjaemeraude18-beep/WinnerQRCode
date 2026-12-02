// Paiement en ligne : le patron relie SON compte de paiement. L'argent de ses clients va directement chez lui.
// La clé secrète est chiffrée côté serveur et n'est JAMAIS réaffichée (seuls les 4 derniers caractères le sont).
let st = null, msgText = "", msgBad = false;
const LABEL = { fedapay: "FedaPay (MTN, Moov, Celtiis)" };

const send = (method, body) => api("/api/payments/settings", { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
async function act(fn, ok) {
  try { st = (await fn()) || st; msgText = ok; msgBad = false; } catch (e) { msgText = e.message; msgBad = true; }
  render();
}

function stateBadge() {
  if (st.key_unreadable) return pill("Clé illisible : à ressaisir", "bad");
  if (!st.configured) return pill("Non configuré");
  if (!st.enabled) return pill("Configuré, désactivé", "wait");
  return pill(`Activé (${st.mode === "live" ? "réel" : "test"})`, "ok");
}

function render() {
  const main = document.getElementById("main"); main.replaceChildren();
  if (msgText) main.append(banner(msgText, msgBad ? "bad" : "ok"));

  const intro = el("section", "card"); intro.append(el("h2", "", "Recevoir les paiements Mobile Money"));
  intro.append(el("p", "", "Vos clients paient avec leur téléphone, et l'argent va directement sur VOTRE compte de paiement. Nous ne le touchons jamais."));
  const row = el("div", "chips"); row.append(el("span", "muted", "État :"), stateBadge()); intro.append(row);
  if (st.key_unreadable) {
    intro.append(banner("Votre clé enregistrée n'est plus lisible : la clé de chiffrement du serveur a changé depuis. Vos clients ne voient plus le paiement Mobile Money. Collez à nouveau votre clé secrète ci-dessous et enregistrez.", "bad"));
  }
  if (!st.master_enabled) intro.append(banner("Le paiement en ligne n'est pas encore ouvert sur la plateforme : vos clients ne le verront pas tant qu'il n'est pas activé par le propriétaire du service."));
  main.append(intro);

  const form = el("form", "card"); form.append(el("h2", "", "Votre compte de paiement"));
  const grid = el("div", "fields roomy");
  const prov = el("select", "field"); prov.setAttribute("aria-label", "Service de paiement"); for (const p of st.providers) prov.append(new Option(LABEL[p] || p, p)); prov.value = st.provider || st.providers[0];
  const mode = el("select", "field"); mode.setAttribute("aria-label", "Mode : test ou réel"); mode.append(new Option("Test (aucun vrai argent)", "sandbox"), new Option("Réel", "live")); mode.value = st.mode || "sandbox";
  const key = el("input", "field"); key.type = "password"; key.autocomplete = "off"; key.spellcheck = false; key.pattern = "\\S{16,200}"; key.title = "Collez la clé secrète de votre compte, sans espaces";
  key.placeholder = st.key_unreadable ? "Collez à nouveau votre clé secrète" : st.configured ? `Clé enregistrée (…${st.key_hint}). Laissez vide pour la garder` : "Clé secrète de votre compte de paiement";
  key.className = "field wide";
  const en = el("label", "check wide");
  const cb = el("input"); cb.type = "checkbox"; cb.checked = st.enabled; en.append(cb, "Proposer le paiement Mobile Money à mes clients");
  grid.append(prov, mode, key, en); form.append(grid);
  form.append(el("p", "muted small", "La clé est chiffrée sur nos serveurs et ne s'affiche plus jamais. Elle commence souvent par « sk_ ». Pour essayer sans risque, choisissez « Test » avec la clé de test de votre compte."));
  const actions = el("div", "chips");
  actions.append(el("button", "", "Enregistrer"));
  const test = el("button", "small", "Tester la connexion"); test.type = "button"; test.disabled = !st.configured;
  test.onclick = () => act(async () => { await api("/api/payments/settings/test", { method: "POST" }); return null; }, "Connexion réussie : votre clé est acceptée.");
  const del = el("button", "small danger", "Supprimer ma clé"); del.type = "button"; del.disabled = !st.configured;
  del.onclick = () => { if (!del.dataset.armed) { del.dataset.armed = "1"; del.textContent = "Confirmer la suppression ?"; setTimeout(() => { delete del.dataset.armed; del.textContent = "Supprimer ma clé"; }, 4000); return; }
    act(() => send("DELETE"), "Clé supprimée. Le paiement en ligne est désactivé."); };
  actions.append(test, del); form.append(actions);
  form.onsubmit = (e) => { e.preventDefault();
    const body = { provider: prov.value, mode: mode.value, enabled: cb.checked }; if (key.value) body.secret_key = key.value.trim();
    (async () => { try { st = await send("PUT", body);
      msgText = st.warning ? `Enregistré et activé, mais attention : ${st.warning}` : cb.checked ? "Enregistré et activé : vos clients peuvent payer par Mobile Money." : "Enregistré.";
      msgBad = !!st.warning; } catch (e) { msgText = e.message; msgBad = true; } render(); })(); };
  main.append(form);

  const hook = el("section", "card"); hook.append(el("h2", "", "Adresse de notification (webhook)"));
  hook.append(el("p", "muted", "Dans le tableau de bord de votre compte de paiement, ajoutez cette adresse comme adresse de notification : votre compte nous prévient ainsi dès qu'un paiement est fait. Même sans elle, nous vérifions les paiements en cours toutes les quelques secondes."));
  const url = el("code", "url", st.webhook_url);
  const copy = el("button", "small", "Copier l'adresse"); copy.type = "button";
  copy.onclick = async () => { try { await navigator.clipboard.writeText(st.webhook_url); copy.textContent = "Copiée"; } catch (e) { const r = document.createRange(); r.selectNodeContents(url); getSelection().removeAllRanges(); getSelection().addRange(r); copy.textContent = "Sélectionnée : copiez-la"; } };
  hook.append(url, copy);
  main.append(hook);
}

(async () => { if (await init()) { st = await api("/api/payments/settings"); render(); } })();
