/* Caro's definitions review: checklist + assistant chat. Buildless, no storage. */
(() => {
  const config = JSON.parse(document.getElementById("rd-config").textContent);
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const t = (es, en) => (config.lang === "en" ? en : es);
  const api = `/api/review/${encodeURIComponent(config.slug)}/definitions`;
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const uid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/[^a-zA-Z0-9]/g, "").slice(0, 32);
  const ICON = {
    yes: '<svg class="ws-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>',
    no: '<svg class="ws-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>',
    cmt: '<svg class="ws-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 4h16v12H9l-5 5V4Z"/></svg>',
  };
  let data = config.initial;
  let contextId = null;
  let busy = false;
  let rendered = "";
  let askedGenerate = false;
  let pollTimer = null;
  let tab = null;            // "context" | "defs"
  const local = {};          // unsaved words per item: {reason, action, comment}
  const openComment = new Set();
  const saveTimers = {};

  const items = () => (data.definitions ? data.definitions.sections.flatMap((s) => s.items.map((i) => ({ ...i, section: s }))) : []);
  const entry = (id) => ({ s: null, notes: [], reason: "", action: "", comment: "", ...(data.draft.items[id] || {}), ...(local[id] || {}) });
  const hasWords = (e) => !!((e.reason || "").trim() || (e.action || "").trim() || (e.comment || "").trim() || (e.notes || []).length);
  const explained = (e) => !!((e.reason || "").trim() || (e.action || "").trim() || (e.notes || []).length);
  const changed = (e) => e.s === "no" || hasWords(e);
  const item = (id) => items().find((i) => i.id === id);
  const working = () => ["new", "running", "checking", "assembling"].includes(data.state?.status) && data.state?.started;
  const locked = () => !data.can_act || working();

  async function call(path, body, quiet = false) {
    busy = !quiet;
    try {
      const response = await fetch(api + path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-GoChato-CSRF": config.csrf }, body: JSON.stringify(body || {}) });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || t("No se pudo guardar.", "Could not save."));
      data = payload;
      if (quiet) { renderTally(); renderSide(); } else render();
      return payload;
    } catch (error) {
      toast(error.message);
      throw error;
    } finally {
      busy = false;
      schedule();
    }
  }
  async function refresh() {
    if (busy) return schedule();
    try {
      const response = await fetch(api, { credentials: "same-origin", cache: "no-store" });
      if (response.ok) { data = await response.json(); render(); }
    } catch (_) { /* keep the last view */ }
    schedule();
  }
  function schedule() {
    clearTimeout(pollTimer);
    const fast = data.status?.state === "generating" || data.thinking || working();
    pollTimer = setTimeout(refresh, fast ? 3000 : 15000);
  }
  function toast(message) {
    const box = $("#rd-toast");
    box.textContent = message; box.hidden = false;
    clearTimeout(box._t); box._t = setTimeout(() => (box.hidden = true), 3200);
  }

  /* ---------------------------------------------------------------- render */
  function render() {
    renderPanel();
    renderChat();
    renderTally();
  }

  function renderOnePager(d) {
    const pager = d.one_pager;
    const box = $("#rd-onepager");
    if (!pager) { box.innerHTML = `<div class="rd-banner"><div><strong>${t("Sin resumen para esta versión", "No summary for this version")}</strong><p>${t("Las definiciones se pueden revisar igual.", "You can still review the definitions.")}</p></div></div>`; return; }
    const facts = d.context.facts.map((f) => `<div class="rd-fact"><span>${esc(f.label)}</span><strong>${esc(f.value)}</strong></div>`).join("");
    const parts = pager.sections.map((p, i) => `<section class="rd-op-part rd-op-part--${p.id}"><h3><span>${i + 1}</span>${esc(p.title)}</h3><ul>${p.bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></section>`).join("");
    box.innerHTML = `<article class="rd-op">
      <header class="rd-op-head"><p class="cx-eyebrow">${t("One pager del negocio", "Business one pager")}</p><h2>${esc(config.store)}</h2><p class="rd-op-headline">${esc(pager.headline)}</p>
        ${pager.expertise.level ? `<div class="rd-op-expertise"><span class="rd-op-level">${esc(pager.expertise.level)}</span><span>${esc(pager.expertise.note)}</span></div>` : ""}
        <div class="rd-facts">${facts}</div></header>
      <div class="rd-op-grid">${parts}</div>
      <footer class="rd-op-foot"><p>${t("Con esto tienes el contexto completo. Ahora revisa cada definición: apruébala o dinos qué cambiar.", "That is the full context. Now review each definition: approve it or tell us what to change.")}</p><button class="cx-btn cx-btn--primary" type="button" data-tab="defs">${t("Revisar las definiciones", "Review the definitions")} →</button></footer>
    </article>`;
  }

  function renderPanel() {
    const d = data.definitions;
    if (d && tab === null) tab = d.one_pager && !Object.values(data.draft.items || {}).some((e) => e.s) ? "context" : "defs";
    const onContext = d && tab === "context";
    $("#rd-tabs").hidden = !d;
    $$("#rd-tabs [data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === (onContext ? "context" : "defs"))));
    if (d) $("#rd-tab-count").textContent = `${items().filter((i) => entry(i.id).s).length}/${items().length}`;
    $("#rd-onepager").hidden = !onContext;
    $("#rd-sections").hidden = !!onContext;
    $("#rd-questions").hidden = !!onContext;
    if (onContext) renderOnePager(d);
    const banner = $("#rd-banner");
    const state = data.status?.state;
    banner.hidden = false;
    if (working()) {
      banner.className = "rd-banner rd-banner--progress";
      banner.innerHTML = `<span class="rd-spinner" aria-hidden="true"></span><div><strong>${t("Tu gemelo está trabajando", "Your twin is working")}</strong><p>${t("Aplica tu revisión y prepara la siguiente versión. Te avisamos por correo; puedes cerrar esta página.", "It is applying your review and preparing the next version. We will email you; you can close this page.")}</p></div>`;
    } else if (data.state?.can_retry && ["blocked", "applying"].includes(data.case?.key)) {
      banner.className = "rd-banner rd-banner--alert";
      banner.innerHTML = `<div><strong>${t("Tu gemelo no pudo terminar de aplicar tu revisión", "Your twin could not finish applying your review")}</strong><p>${t("Tu revisión quedó guardada. Reintenta para que la aplique desde el principio.", "Your review is saved. Retry so it is applied from the start.")}</p></div><button class="cx-btn cx-btn--ghost cx-btn--sm" type="button" data-agent-retry>${t("Reintentar", "Retry")}</button>`;
    } else if (!data.can_act) {
      banner.className = "rd-banner";
      banner.innerHTML = `<div><strong>${t("Esta versión no espera tu revisión", "This version is not waiting for your review")}</strong><p>${esc(data.case?.label || "")}</p></div>`;
    } else if (!d && state === "failed") {
      banner.className = "rd-banner rd-banner--alert";
      banner.innerHTML = `<div><strong>${t("No pudimos preparar las definiciones", "We could not prepare the definitions")}</strong><p>${t("Puedes intentarlo de nuevo o revisar el plan completo.", "Try again or review the full plan.")}</p></div><button class="cx-btn cx-btn--ghost cx-btn--sm" type="button" data-generate>${t("Reintentar", "Retry")}</button>`;
    } else if (!d) {
      banner.className = "rd-banner rd-banner--progress";
      banner.innerHTML = `<span class="rd-spinner" aria-hidden="true"></span><div><strong>${t("Preparando tus definiciones…", "Preparing your definitions…")}</strong><p>${t("Tu gemelo resume las decisiones del plan en una lista corta. Toma uno o dos minutos.", "Your twin is summarising the plan's decisions into a short list. It takes a minute or two.")}</p></div>`;
      if (!askedGenerate && state !== "generating" && data.can_act) { askedGenerate = true; call("/generate").catch(() => {}); }
    } else banner.hidden = true;

    const ctx = $("#rd-ctx");
    if (d && !onContext) {
      ctx.hidden = false;
      const facts = d.context.facts.map((f) => `<div class="rd-fact"><span>${esc(f.label)}</span><strong>${esc(f.value)}</strong></div>`).join("");
      ctx.innerHTML = `<div class="rd-ctx-head"><div><p class="cx-eyebrow">${t("Contexto", "Context")}</p><h2>${esc(config.store)}</h2><p class="cx-muted">${esc(d.context.summary)}</p></div>${d.one_pager ? `<button class="cx-btn cx-btn--ghost cx-btn--sm" type="button" data-tab="context">${t("Ver el one pager", "Open the one pager")}</button>` : ""}</div><div class="rd-facts">${facts}</div>`;
    } else ctx.hidden = true;

    const qbox = $("#rd-questions");
    if (data.questions && data.can_act) {
      qbox.innerHTML = `<section class="rd-section rd-section--questions"><div class="rd-sec-head"><span class="rd-sec-num">?</span><div class="rd-grow"><h3>${t("Preguntas para la dueña", "Questions for the owner")}</h3><p class="cx-muted">${t("Tu gemelo propone preguntarle esto antes de aplicar tus cambios. Hay una sola ronda.", "Your twin proposes asking this before applying your changes. One round only.")}</p></div></div><div class="rd-questions-body bo-prose">${data.questions_html || esc(data.questions)}</div><div class="rd-questions-foot"><button class="cx-btn cx-btn--primary" type="button" data-accept-questions ${working() ? "disabled" : ""}>${t("Acepto estas preguntas", "I accept these questions")}</button></div></section>`;
    } else qbox.innerHTML = "";

    $("#rd-progress").hidden = !d || onContext;
    const key = JSON.stringify([tab, d?.version, d?.at, data.draft, contextId, data.can_act, working(), [...openComment]]);
    if (key === rendered) return;
    if (document.activeElement && document.activeElement.closest && document.activeElement.closest("#rd-sections textarea")) { renderSide(); return; }
    rendered = key;
    const root = $("#rd-sections");
    $("#rd-progress").hidden = !d || onContext;
    if (!d) { root.innerHTML = ""; $("#rd-side-secs").innerHTML = ""; return; }
    const open = new Set($$(".rd-src.open").map((el) => el.closest("[data-id]").dataset.id));
    root.innerHTML = d.sections.map((section, index) => {
      const done = section.items.filter((i) => entry(i.id).s).length;
      const drafts = section.items.filter((i) => changed(entry(i.id))).length;
      const rows = section.items.map((i) => {
        const e = entry(i.id);
        const notes = (e.notes || []).map((n) => `<div class="rd-note">${ICON.cmt}<div>${esc(n)}<small>${t("Desde el chat", "From the chat")}</small></div></div>`).join("");
        const need = e.s === "no" && !explained(e);
        const showComment = e.s !== "no" && (openComment.has(i.id) || (e.comment || "").trim());
        const form = e.s === "no" ? `<div class="rd-form" data-form="${i.id}">
            <label class="rd-field"><span>${t("Razón", "Reason")} <small>${t("¿Por qué no está bien?", "Why isn't it right?")}</small></span><textarea data-text="reason" rows="2" maxlength="1500" placeholder="${t("Ej.: el tramo 45–55 también compra para regalar", "E.g. the 45–55 bracket also buys gifts")}" ${locked() ? "disabled" : ""}>${esc(e.reason)}</textarea></label>
            <label class="rd-field"><span>${t("Acción", "Action")} <small>${t("¿Qué debería hacer en vez, o qué agregar?", "What should it do instead, or what to add?")}</small></span><textarea data-text="action" rows="2" maxlength="1500" placeholder="${t("Ej.: amplía el público a 25–55", "E.g. widen the audience to 25–55")}" ${locked() ? "disabled" : ""}>${esc(e.action)}</textarea></label>
            <div class="rd-saved" data-saved>${(e.reason || e.action) ? t("Guardado como borrador", "Saved as draft") : t("Se guarda solo, como borrador", "Saves automatically as a draft")}</div></div>`
          : showComment ? `<div class="rd-form" data-form="${i.id}"><label class="rd-field"><span>${t("Comentario", "Comment")} <small>${t("Opcional: tu gemelo lo toma en cuenta", "Optional: your twin takes it into account")}</small></span><textarea data-text="comment" rows="2" maxlength="1500" ${locked() ? "disabled" : ""}>${esc(e.comment)}</textarea></label><div class="rd-saved" data-saved>${e.comment ? t("Guardado como borrador", "Saved as draft") : t("Se guarda solo, como borrador", "Saves automatically as a draft")}</div></div>` : "";
        return `<div class="rd-item${contextId === i.id ? " rd-item--focus" : ""}" data-id="${i.id}" data-state="${e.s || ""}">
          <div><div class="rd-label">${esc(i.label)}</div><div class="rd-value">${esc(i.value)}</div></div>
          <div class="rd-actions"><button class="rd-act rd-act--yes" type="button" data-act="ok" aria-pressed="${e.s === "ok"}" ${locked() ? "disabled" : ""}>${ICON.yes}<span>${t("Apruebo", "Approve")}</span></button><button class="rd-act rd-act--no" type="button" data-act="no" aria-pressed="${e.s === "no"}" ${locked() ? "disabled" : ""}>${ICON.no}<span>${t("No apruebo", "Don't approve")}</span></button>${e.s === "no" ? "" : `<button class="rd-act rd-act--icon${showComment ? " on" : ""}" type="button" data-act="cmt" title="${t("Agregar comentario", "Add a comment")}" aria-label="${t("Agregar comentario", "Add a comment")}" ${locked() ? "disabled" : ""}>${ICON.cmt}</button>`}</div>
          <p class="rd-decision"><span>${t("Decisión:", "Decision:")}</span> ${esc(i.decision)}</p>
          <div class="rd-meta">${i.quote ? `<button class="rd-src-toggle" type="button" data-src>${t("De dónde sale", "Where it comes from")}</button>` : ""}<button class="rd-src-toggle rd-ask" type="button" data-ask-about>${t("Preguntar al asistente", "Ask the assistant")}</button>${need ? `<span class="rd-need">${t("Escribe la razón o la acción", "Write the reason or the action")}</span>` : ""}</div>
          ${i.quote ? `<div class="rd-src${open.has(i.id) ? " open" : ""}">${esc(i.quote)}${i.cite ? `<cite>${esc(i.cite)}</cite>` : ""}</div>` : ""}
          ${form}
          ${notes ? `<div class="rd-notes">${notes}</div>` : ""}
        </div>`;
      }).join("");
      return `<section class="rd-section" id="sec-${section.id}"><div class="rd-sec-head"><span class="rd-sec-num">${index + 1}</span><div class="rd-grow"><h3>${esc(section.title)}</h3></div>${drafts ? `<span class="rd-drafts">${drafts} ${drafts === 1 ? t("cambio en borrador", "draft change") : t("cambios en borrador", "draft changes")}</span>` : ""}<span class="rd-sec-count">${done}/${section.items.length}</span>${done < section.items.length && !locked() ? `<button class="cx-btn cx-btn--ghost cx-btn--sm" type="button" data-approve-rest="${section.id}">${t("Aprobar lo pendiente", "Approve the rest")}</button>` : ""}</div>${rows}</section>`;
    }).join("");
    renderSide();
  }

  function renderSide() {
    const d = data.definitions;
    if (!d) return;
    $("#rd-side-secs").innerHTML = d.sections.map((s, i) => {
      const done = s.items.filter((x) => entry(x.id).s).length;
      return `<button type="button" class="${done === s.items.length ? "done" : ""}" data-jump="sec-${s.id}"><span class="rd-num">${done === s.items.length ? ICON.yes : i + 1}</span>${esc(s.title)}<small>${done}/${s.items.length}</small></button>`;
    }).join("");
  }

  function renderChat() {
    const thread = $("#rd-thread");
    const atBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 60;
    const total = items().length;
    const intro = `<article class="rd-msg rd-msg--assistant"><div class="rd-who">${t("Asistente de Caro", "Caro’s assistant")} <span class="ws-ai-label">IA</span></div><div class="rd-body">${t("Hola Caro.", "Hi Caro.")} ${esc(config.store)} ${total ? t(`tiene <b>${total} definiciones</b> para revisar.`, `has <b>${total} definitions</b> to review.`) : t("está casi lista para tu revisión.", "is almost ready for your review.")} ${t("Apruébalas a la derecha. Si algo no te convence, marca <b>No apruebo</b> y escribe ahí mismo la razón y la acción; todo queda en borrador hasta que aprietes <b>Enviar revisión</b>, así puedes dejar varios cambios por etapa. Aquí puedes preguntarme lo que quieras del caso.", "Approve them on the right. If something is off, mark <b>Don't approve</b> and write the reason and the action right there; everything stays as a draft until you press <b>Submit review</b>, so you can leave several changes per stage. Ask me anything about the case here.")}</div></article>`;
    const messages = data.chat.map((m) => {
      const who = m.who === "caro" ? "Caro" : m.who === "assistant" ? `${t("Asistente de Caro", "Caro’s assistant")} <span class="ws-ai-label">IA</span>` : "GoChato";
      const about = m.about_label ? `<span class="rd-about">${t("Sobre:", "About:")} ${esc(m.about_label)}</span>` : "";
      return `<article class="rd-msg rd-msg--${m.who === "caro" ? "user" : m.who === "assistant" ? "assistant" : "app"}"><div class="rd-who">${who}${about}</div><div class="rd-body bo-prose">${m.html || esc(m.body)}</div></article>`;
    }).join("");
    const thinking = data.thinking ? `<div class="rd-typing"><span class="rd-spinner" aria-hidden="true"></span>${t("Pensando…", "Thinking…")}</div>` : "";
    const html = intro + messages + thinking;
    if (thread._html !== html) {
      thread.innerHTML = html; thread._html = html;
      if (atBottom || !thread._seen) thread.scrollTop = thread.scrollHeight;
      thread._seen = true;
    }
    const chips = $("#rd-chips");
    if (!chips.childElementCount) {
      [t("¿Qué es lo más riesgoso de este plan?", "What is the riskiest part of this plan?"), t("¿Qué dijo la dueña sobre su presupuesto?", "What did the owner say about her budget?"), t("Resume la estructura en una línea", "Sum up the structure in one line")].forEach((q) => {
        const b = document.createElement("button"); b.type = "button"; b.className = "rd-chip"; b.textContent = q; b.dataset.q = q; chips.append(b);
      });
    }
    $("#rd-context").classList.toggle("on", !!contextId);
    if (contextId && item(contextId)) $("#rd-context-label").textContent = `${t("Sobre:", "About:")} ${item(contextId).label}`;
    $("#rd-input").disabled = locked() && !data.definitions;
    updateSend();
  }

  function renderTally() {
    const all = items();
    const total = all.length;
    const ok = all.filter((i) => entry(i.id).s === "ok").length;
    const no = all.filter((i) => entry(i.id).s === "no").length;
    const noted = all.filter((i) => changed(entry(i.id))).length;
    const done = ok + no;
    const missing = all.filter((i) => entry(i.id).s === "no" && !explained(entry(i.id)));
    $("#rd-bar-ok").style.width = total ? (ok / total) * 100 + "%" : 0;
    $("#rd-bar-no").style.width = total ? (no / total) * 100 + "%" : 0;
    $("#rd-progress-label").innerHTML = `<b>${done}</b> ${t("de", "of")} ${total} ${t("revisadas", "reviewed")}`;
    $("#rd-side-total").textContent = total ? `${done}/${total}` : "";
    $("#rd-tally").innerHTML = total ? `<span><i class="rd-dot" style="background:var(--gc-accent)"></i><b>${ok}</b> ${t("aprobadas", "approved")}</span><span><i class="rd-dot" style="background:var(--gc-ink)"></i><b>${no}</b> ${t("no aprobadas", "not approved")}</span><span><b>${noted}</b> ${t("cambios en borrador", "draft changes")}</span><span><b>${total - done}</b> ${t("pendientes", "pending")}</span><span class="rd-tally-note">${t("Nada se envía hasta que aprietes Enviar revisión", "Nothing is sent until you press Submit review")}</span>` : "";
    const button = $("#rd-submit");
    button.disabled = !total || locked() || done < total || missing.length > 0 || (data.questions && no + noted === 0);
    button.textContent = !total || locked() ? t("Enviar revisión", "Submit review") : done < total ? t(`Faltan ${total - done}`, `${total - done} left`) : missing.length ? t("Falta una razón o acción", "A reason or action is missing") : no || noted ? t("Enviar revisión", "Submit review") : t("Aprobar todo", "Approve all");
  }

  function updateSend() {
    const text = $("#rd-input").value.trim();
    $("#rd-send").disabled = !text || busy || (contextId ? locked() : false);
  }

  /* --------------------------------------------------------------- actions */
  function setContext(id) {
    contextId = id;
    rendered = "";
    render();
    if (id) $("#rd-input").focus();
  }
  async function setVerdict(id, verdict) {
    const current = entry(id).s;
    const next = current === verdict ? null : verdict;
    await call("/item", { version: data.version, item: id, s: next });
    if (next === "no") setTimeout(() => $(`[data-form="${id}"] textarea`)?.focus(), 50);
  }
  async function send() {
    const body = $("#rd-input").value.trim();
    if (!body) return;
    const id = uid();
    $("#rd-input").value = "";
    updateSend();
    if (contextId) {
      const target = contextId;
      contextId = null;
      await call("/ask", { id, body, about: target }).catch(() => { $("#rd-input").value = body; contextId = target; });
    } else {
      await call("/ask", { id, body }).catch(() => { $("#rd-input").value = body; });
    }
  }
  function openSummary() {
    const all = items();
    const flagged = all.filter((i) => changed(entry(i.id)));
    const approved = all.filter((i) => entry(i.id).s === "ok").length;
    $("#rd-dlg-sub").textContent = flagged.length
      ? t(`${approved} definiciones aprobadas. Tu gemelo aplicará ${flagged.length === 1 ? "este comentario" : `estos ${flagged.length} comentarios`} y te mostrará solo lo que cambió:`, `${approved} definitions approved. Your twin will apply ${flagged.length === 1 ? "this comment" : `these ${flagged.length} comments`} and show you only what changed:`)
      : t(`Apruebas las ${all.length} definiciones de la versión ${data.version}. El plan se entrega a la dueña con tu nombre.`, `You approve all ${all.length} definitions of version ${data.version}. The plan is delivered to the owner with your name.`);
    const groups = [...new Set(flagged.map((i) => i.section.title))];
    $("#rd-sum").innerHTML = groups.map((g) => `<p class="rd-sum-stage">${esc(g)}</p>` + flagged.filter((i) => i.section.title === g).map((i) => { const e = entry(i.id); const lines = [e.reason && `<span><em>${t("Razón", "Reason")}:</em> ${esc(e.reason)}</span>`, e.action && `<span><em>${t("Acción", "Action")}:</em> ${esc(e.action)}</span>`, e.comment && `<span><em>${t("Comentario", "Comment")}:</em> ${esc(e.comment)}</span>`, ...(e.notes || []).map((n) => `<span><em>Chat:</em> ${esc(n)}</span>`)].filter(Boolean).join(""); return `<div><b>${esc(i.label)} · ${e.s === "no" ? t("No apruebo", "Not approved") : t("Apruebo con comentario", "Approved with comment")}</b>${lines}</div>`; }).join("")).join("");
    $("#rd-confirm").textContent = flagged.length ? t("Enviar a mi gemelo", "Send to my twin") : t("Aprobar y entregar", "Approve and deliver");
    $("#rd-dialog").showModal();
  }

  document.addEventListener("click", async (event) => {
    const act = event.target.closest("[data-act]");
    if (act && !act.disabled) {
      const id = act.closest("[data-id]").dataset.id;
      if (act.dataset.act === "cmt") { openComment.has(id) ? openComment.delete(id) : openComment.add(id); rendered = ""; renderPanel(); setTimeout(() => $(`[data-form="${id}"] textarea`)?.focus(), 30); }
      else setVerdict(id, act.dataset.act).catch(() => {});
      return;
    }
    const tabButton = event.target.closest("[data-tab]");
    if (tabButton) { tab = tabButton.dataset.tab; rendered = ""; renderPanel(); $("#rd-panel").scrollTop = 0; return; }
    if (event.target.closest("[data-ask-about]")) { setContext(event.target.closest("[data-id]").dataset.id); return; }
    if (event.target.closest("[data-src]")) { event.target.closest("[data-id]").querySelector(".rd-src").classList.toggle("open"); return; }
    const rest = event.target.closest("[data-approve-rest]");
    if (rest) {
      const section = data.definitions.sections.find((s) => s.id === rest.dataset.approveRest);
      for (const i of section.items) if (!entry(i.id).s) await call("/item", { version: data.version, item: i.id, s: "ok" }).catch(() => {});
      return;
    }
    const jump = event.target.closest("[data-jump]");
    if (jump) { document.getElementById(jump.dataset.jump)?.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
    const chip = event.target.closest("[data-q]");
    if (chip) { contextId = null; $("#rd-input").value = chip.dataset.q; send(); return; }
    if (event.target.closest("#rd-context-clear")) { setContext(null); return; }
    if (event.target.closest("[data-generate]")) { call("/generate").catch(() => {}); return; }
    if (event.target.closest("[data-agent-retry]")) {
      const button = event.target.closest("[data-agent-retry]"); button.disabled = true;
      fetch(`/api/chat/${encodeURIComponent(config.slug)}/retry`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-GoChato-CSRF": config.csrf }, body: "{}" })
        .then((response) => { if (!response.ok) throw new Error(t("No se pudo reintentar.", "Could not retry.")); return refresh(); })
        .catch((error) => { button.disabled = false; toast(error.message); });
      return;
    }
    if (event.target.closest("[data-accept-questions]")) {
      try {
        const response = await fetch(`/api/review/${encodeURIComponent(config.slug)}/actions`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-GoChato-CSRF": config.csrf }, body: JSON.stringify({ id: uid(), action: "accept-questions", revision: data.revision }) });
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || t("No se pudo enviar.", "Could not send."));
        toast(t("Preguntas aceptadas. Tu gemelo se las hace a la dueña.", "Questions accepted. Your twin will ask the owner."));
        refresh();
      } catch (error) { toast(error.message); }
      return;
    }
    if (event.target.closest("[data-close]")) $("#rd-dialog").close();
  });
  $("#rd-submit").addEventListener("click", openSummary);
  $("#rd-confirm").addEventListener("click", async () => {
    $("#rd-confirm").disabled = true;
    try {
      await call("/submit", { version: data.version, revision: data.revision, id: uid() });
      $("#rd-dialog").close();
      toast(t("Revisión enviada.", "Review submitted."));
    } catch (_) { /* toast shown */ } finally { $("#rd-confirm").disabled = false; }
  });
  $("#rd-input").addEventListener("input", updateSend);
  document.addEventListener("input", (event) => {
    const box = event.target.closest("[data-form] textarea");
    if (!box) return;
    const id = box.closest("[data-form]").dataset.form;
    local[id] = { ...(local[id] || {}), [box.dataset.text]: box.value };
    const saved = box.closest("[data-form]").querySelector("[data-saved]");
    saved.textContent = t("Guardando…", "Saving…");
    clearTimeout(saveTimers[id]);
    saveTimers[id] = setTimeout(async () => {
      const words = { ...local[id] };
      try {
        await call("/text", { version: data.version, item: id, ...words }, true);
        if (JSON.stringify(local[id]) === JSON.stringify(words)) delete local[id];
        saved.textContent = t("Guardado como borrador", "Saved as draft");
      } catch (_) { saved.textContent = t("No se pudo guardar", "Could not save"); }
    }, 600);
    renderTally();
  });
  $("#rd-input").addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); if (!$("#rd-send").disabled) send(); } });
  $("#rd-composer").addEventListener("submit", (event) => { event.preventDefault(); send(); });
  render();
  schedule();
})();
