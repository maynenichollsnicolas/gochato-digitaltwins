/* Buildless UI. Fictional examples stay in memory; live owner requests use only
   this app's same-origin API. Agent events are never accepted as chat content. */
(() => {
  "use strict";
  const app = document.querySelector(".ws-app");
  if (!app) return;
  const config = JSON.parse(document.getElementById("ws-config").textContent);
  const $ = (selector, root = app) => root.querySelector(selector);
  const $$ = (selector, root = app) => Array.from(root.querySelectorAll(selector));
  const t = (es, en) => config.lang === "es" ? es : en;
  const thread = $("#ws-thread");
  const input = $("#ws-message");
  const composer = $("#ws-composer");
  const send = $(".ws-send");
  const library = $("#ws-library-dialog");
  const approval = $("#ws-approval-dialog");
  const versions = $("#ws-versions-dialog");
  let active = app.dataset.initial;
  let messageContext = null;
  let toastTimer;
  const plan = { latest: 1, viewed: 1, approved: false };
  let posting = false;
  let pendingSend = null;
  let uploads = [];
  let revision = null;
  let pollTimer;
  let polling = false;
  let liveState = {};
  let reviewState = {};
  let progressPosting = 0;
  let feedbackDirty = false;
  let pendingFeedback = null;
  const reviewComments = new Map();
  let draftTimer;
  let draftLoaded = false;
  const apiRoot = `/api/${config.review ? 'review' : 'chat'}/${encodeURIComponent(config.store)}`;

  function serverFragment(html) {
    // Only HTML rendered by our same-origin Jinja/Markdown boundary enters here.
    // Raw HTML and images in message Markdown are disabled on the server.
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const fragment = document.createDocumentFragment();
    fragment.append(...parsed.body.childNodes);
    return fragment;
  }

  function updateSend() {
    const dirty = input.value.trim() || uploads.length || (config.review && reviewComments.size);
    send.disabled = input.disabled || posting || !(config.demo || (config.live && liveState.started)) || !dirty || (config.review && !reviewState.can_act);
    if (config.review) $$('[data-review-action]').forEach(button => {
      button.disabled = posting || !reviewState.can_act || !!dirty || (button.dataset.reviewAction === 'approve' && reviewState.questions);
    });
  }

  function connectionError(message, retry = true) {
    if (!config.live) return;
    const box = $("#ws-connection");
    box.hidden = false;
    $("[data-connection-message]", box).textContent = message;
    $("[data-live-retry]", box).hidden = !retry;
  }

  function renderLiveState(state) {
    liveState = state;
    const busy = ["running", "checking", "new", "assembling"].includes(state.status) && state.started;
    const label = $("#ws-live-status");
    label.dataset.busy = String(busy);
    const words = {new:t("Preparando tu conversación…", "Preparing your conversation…"),running:t("Estoy trabajando con tu respuesta… Puedes seguir leyendo tus documentos.", "Working with your answer… You can keep reading your documents."),checking:t("Estoy revisando que esta etapa esté completa y respaldada.", "Checking that this stage is complete and supported."),waiting:t("Te leo. Seguimos cuando quieras.", "I’m listening. Continue whenever you are ready."),failed:t("La conexión se interrumpió.", "The connection was interrupted."),interrupted:t("Retomemos la conversación.", "Let’s resume the conversation."),handover:t("Los datos están listos para preparar el plan.", "The information is ready for plan preparation."),escalated:t("GoChato revisará cómo seguir contigo.", "GoChato will review how to continue with you."),stopped:t("El servicio está pausado.", "The service is paused.")};
    words.reviewing=config.review ? t('Esta versión está lista para tu revisión.','This version is ready for your review.') : t('Elena está revisando tu plan. Te avisaremos por correo.','Elena is reviewing your plan. We will email you.');
    words.delivered=config.review ? t('Aprobaste este plan y ya está entregado a la tienda.','You approved this plan and it has been delivered to the store.') : t('Tu plan está aprobado y disponible. Puedes dejar una pregunta para Elena al final del plan.','Your approved plan is available. You can leave a question for Elena at the end of the plan.');
    words.assembling=t('Preparando tu plan y sus documentos…','Preparing your plan and its documents…');
    label.textContent = state.work_message || (state.opening ? t("Preparando el inicio de tu conversación…", "Preparing the start of your conversation…") : words[state.status]) || "";
    if (state.pending) label.textContent += ` · ${state.pending} ${t("mensaje(s) en espera", "message(s) waiting")}`;
    if (state.can_retry) connectionError(t("Tu conversación está guardada. Reintenta la conexión para continuar desde el último punto.", "Your conversation is saved. Retry the connection to continue from the last point."));
    else $("#ws-connection").hidden = true;
    input.disabled = !state.started || ["handover","escalated","stopped","reviewing","delivered","assembling"].includes(state.status);
    if (config.review) input.disabled = !reviewState.can_act || busy;
    updateSend();
  }

  function liveMessage(message) {
    let article = $$("[data-message-id]").find(item => item.dataset.messageId === message.id);
    if (!article) {
      article = document.createElement("article");
      article.className = `ws-message ws-message--${message.who === "user" ? "user" : "assistant"}`;
      article.dataset.messageId = message.id;
      const author = document.createElement("div");
      author.className = "ws-message-author";
      author.textContent = message.who === "user" ? (config.review ? 'Elena' : t("Tú", "You")) : (message.who === 'system' ? 'GoChato' : t("IA de Elena", "Elena’s AI"));
      const body = document.createElement("div");
      body.className = "ws-message-body bo-prose";
      body.append(serverFragment(message.html));
      article.append(author, body);
      if (message.context?.title) {
        const reference = document.createElement('small');
        reference.className = 'ws-muted';
        reference.textContent = t('Sobre: ','About: ') + message.context.title;
        article.prepend(reference);
      }
      thread.append(article);
    }
    const signature = JSON.stringify(message.cards || []);
    if (article.dataset.cards !== signature) {
      $(".ws-generated-artifacts", article)?.remove();
      $(".ws-message-artifacts", article)?.remove();
      if (message.cards?.length) {
        const cards = document.createElement("div");
        cards.className = "ws-generated-artifacts";
        message.cards.forEach(id => {
          const original = $$(".ws-sidebar [data-open-artifact]").find(button => button.dataset.openArtifact === id);
          if (original) {
            const card = original.cloneNode(true);
            card.className = "ws-artifact-card";
            cards.append(card);
          }
        });
        article.append(cards);
      }
      article.dataset.cards = signature;
    }
  }

  async function poll() {
    if (!config.live || polling || document.hidden) return;
    polling = true;
    try {
      const response = await fetch(`${apiRoot}?lang=${config.lang}`, {cache:"no-store",credentials:"same-origin"});
      if (!response.ok) throw new Error(t("No pudimos recuperar la conversación.", "We could not retrieve the conversation."));
      const data = await response.json();
      if (config.review) {
        reviewState=data.review;
        if (!draftLoaded) {
          draftLoaded=true;
          if (data.draft?.revision===reviewState.revision) {
            input.value=data.draft.body || '';
            (data.draft.comments || []).forEach(c=>reviewComments.set(String(c.part),c.body));
          }
        }
      }
      const nearBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < thread.clientHeight / 3;
      const count = $$("[data-message-id]").length;
      if (revision !== data.revision && !progressPosting && !feedbackDirty) {
        const view = app.dataset.mobileView;
        const opened = app.dataset.documentOpen === "true";
        const expandedBefore = app.dataset.expanded === "true";
        const hadDocuments = $$("[data-artifact]").length > 0;
        const previous = $$("[data-artifact]").find(item => item.dataset.artifact === active);
        const tab = previous ? $('[role="tab"][aria-selected="true"]', previous)?.dataset.tab : "content";
        const scroll = previous ? $(".ws-artifact-scroll", previous)?.scrollTop : 0;
        $(".ws-document").replaceChildren(serverFragment(data.documents));
        $$(".ws-library").forEach(library => library.replaceChildren(serverFragment(data.library)));
        $("#ws-progress").replaceChildren(serverFragment(data.progress));
        if (data.artifact_ids.length) {
          const selected = data.artifact_ids.includes(active) ? active : data.artifact_ids[0];
          openArtifact(selected, {tab:tab || "content"});
          const current = $$("[data-artifact]").find(item => item.dataset.artifact === selected);
          if (current && scroll) $(".ws-artifact-scroll", current).scrollTop = scroll;
          if (!opened && revision !== null && hadDocuments) app.dataset.documentOpen = "false";
        } else app.dataset.documentOpen = "false";
        expanded(expandedBefore);
        mobileView(view);
        revision = data.revision;
        if (config.review) $$('[data-review-part]').forEach(field=>{field.value=reviewComments.get(field.dataset.reviewPart)||'';});
      }
      data.messages.forEach(liveMessage);
      if (data.stage_label && $('#ws-stage-label')) $('#ws-stage-label').textContent = data.stage_label;
      if (nearBottom && count !== data.messages.length) thread.scrollTop = thread.scrollHeight;
      renderLiveState(data.state);
    } catch (error) {
      connectionError(error.message || t("Se perdió la conexión.", "Connection lost."));
    } finally {
      polling = false;
      clearTimeout(pollTimer);
      const unit = parseFloat(getComputedStyle(app).getPropertyValue("--gc-duration-slow"));
      pollTimer = setTimeout(poll, unit * (liveState.status === "running" || liveState.status === "checking" ? 2 : 5));
    }
  }

  async function livePost(path, data) {
    const response = await fetch(`${apiRoot}/${path}`, {method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-GoChato-CSRF":config.csrf},body:JSON.stringify(data)});
    if (!response.ok) {
      const error = await response.json();
      throw new Error(typeof error.detail === "string" ? error.detail : t("No se pudo enviar el mensaje.", "The message could not be sent."));
    }
    return response.json();
  }

  async function liveSend() {
    if (config.review) { await reviewAction('review'); return; }
    if (posting) return;
    const body = input.value.trim() ? input.value : (uploads.length ? t("Te envío esta captura.", "Here is the screenshot.") : "");
    if (!body) return;
    const attachments = uploads.map(item => item.id);
    const context = messageContext ? {title:messageContext,artifact:active} : null;
    if (!pendingSend || pendingSend.body !== body || JSON.stringify(pendingSend.attachments) !== JSON.stringify(attachments) || JSON.stringify(pendingSend.context) !== JSON.stringify(context)) pendingSend = {id:crypto.randomUUID(),body,attachments,context};
    posting = true;
    updateSend();
    try {
      await livePost("messages", pendingSend);
      input.value = "";
      uploads = [];
      $("#ws-upload-list").replaceChildren();
      pendingSend = null;
      clearContext();
      await poll();
      thread.scrollTop = thread.scrollHeight;
    } catch (error) { connectionError(error.message, false); }
    finally { posting = false; updateSend(); }
  }

  function reviewPayload() {
    const comments=[...reviewComments].map(([part,body])=>({part:Number(part),body}));
    let body=input.value;
    const selectedPart=config.review && active==='plan' && messageContext ? /^([1-8])(?:\.|\s|[):])/.exec(messageContext) : null;
    if(selectedPart && body.trim()) {
      const part=Number(selectedPart[1]);
      const existing=comments.find(item=>item.part===part);
      if(existing)existing.body+='\n\n'+body;
      else comments.push({part,body});
      body='';
    }
    return {revision:reviewState.revision,body,comments,uploads:uploads.map(item=>item.file)};
  }

  function saveReviewDraft() {
    if (!config.review || !reviewState.revision) return;
    clearTimeout(draftTimer);
    const delay=parseFloat(getComputedStyle(app).getPropertyValue('--gc-duration-slow'));
    draftTimer=setTimeout(async()=>{
      try {await livePost('draft',reviewPayload());}
      catch(error){connectionError(t('No se pudo guardar tu borrador. Conserva esta página abierta.','Could not save your draft. Keep this page open.'),false);}
    },delay*2);
  }

  async function reviewAction(action) {
    if(posting || !reviewState.can_act)return;
    const payload={...reviewPayload(),action};
    if(!pendingSend || JSON.stringify(pendingSend.payload)!==JSON.stringify(payload))pendingSend={id:crypto.randomUUID(),payload};
    posting=true;updateSend();clearTimeout(draftTimer);
    try {
      await livePost('actions',{id:pendingSend.id,...payload});
      input.value='';reviewComments.clear();uploads=[];pendingSend=null;clearContext();
      $('#ws-upload-list').replaceChildren();
      $$('[data-review-part]').forEach(field=>{field.value='';field.disabled=true;});
      reviewState.can_act=false;
      await poll();
    }catch(error){connectionError(error.message,false);}
    finally{posting=false;updateSend();}
  }

  function announce(text) {
    const toast = $(".ws-toast");
    clearTimeout(toastTimer);
    toast.textContent = text;
    toast.hidden = false;
    const duration = parseFloat(getComputedStyle(app).getPropertyValue("--gc-duration-slow"));
    toastTimer = setTimeout(() => { toast.hidden = true; }, duration * 6);
  }

  function mobileView(view) {
    app.dataset.mobileView = view;
    $$(".ws-mobile-tabs button").forEach(button => {
      button.setAttribute("aria-pressed", String(view === (button.dataset.mobileView || "artifact")));
    });
  }

  function expanded(value) {
    app.dataset.expanded = String(value);
    $$("[data-action='expand']").forEach(item => {
      item.setAttribute("aria-pressed", String(value));
      item.setAttribute("aria-label", value ? t("Volver a chat y documento", "Return to chat and document") : t("Ampliar documento", "Expand document"));
    });
  }

  function tabView(article, name, focus = false) {
    if (!article) return;
    $$("[data-tab]", article).forEach(button => {
      const selected = button.dataset.tab === name;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
      if (focus && selected) button.focus();
    });
    $$("[data-tab-panel]", article).forEach(panel => { panel.hidden = panel.dataset.tabPanel !== name; });
  }

  function openArtifact(id, options = {}) {
    const article = $$("[data-artifact]").find(item => item.dataset.artifact === id);
    if (!article) {
      announce(t("Todavía no hay un documento disponible. Puedes explorar la demo interactiva.", "No document is available yet. Explore the interactive example."));
      return;
    }
    active = id;
    $$("[data-artifact]").forEach(item => { item.hidden = item !== article; });
    $$("[data-open-artifact]").forEach(button => {
      if (button.dataset.openArtifact === id) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    });
    app.dataset.documentOpen = "true";
    mobileView("artifact");
    if (library.open) library.close();
    if (options.tab) tabView(article, options.tab);
    if (options.section) {
      tabView(article, "content");
      const section = $$("[data-section-kind]", article).find(item => item.dataset.sectionKind === options.section);
      section?.scrollIntoView({ block: "start" });
    }
    const url = new URL(location.href);
    url.searchParams.set("artifact", id);
    // A legacy page parameter must not select a different document on reload.
    url.searchParams.delete("page");
    url.hash = "";
    history.replaceState(null, "", url);
    if (options.focus) {
      const heading = $(".ws-artifact-heading h2", article);
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }

  function appendMessage(who, text, artifact) {
    const article = document.createElement("article");
    article.className = `ws-message ws-message--${who}`;
    const author = document.createElement("div");
    author.className = "ws-message-author";
    author.textContent = who === "user" ? (config.expert ? "Elena" : t("Tú", "You")) : t("Respuesta de ejemplo", "Example response");
    const body = document.createElement("div");
    body.className = "ws-message-body bo-prose";
    text.split(/\n\n/).forEach(paragraph => {
      const p = document.createElement("p");
      p.textContent = paragraph;
      body.append(p);
    });
    article.append(author, body);
    if (messageContext && who === "user") {
      const context = document.createElement("small");
      context.className = "ws-muted";
      context.textContent = t("Sobre: ", "About: ") + messageContext;
      article.prepend(context);
    }
    if (artifact) {
      const original = $$(".ws-artifact-card").find(button => button.dataset.openArtifact === artifact);
      if (original) article.append(original.cloneNode(true));
    }
    thread.append(article);
    thread.scrollTop = thread.scrollHeight;
  }

  function clearContext() {
    messageContext = null;
    $(".ws-selection").hidden = true;
    $$("[data-commented]").forEach(section => section.removeAttribute("data-commented"));
  }

  function renderPlanState() {
    if (!config.demo || !config.expert) return;
    app.dataset.planVersion = String(plan.viewed);
    $$("[data-plan-version-label]").forEach(label => { label.textContent = String(plan.viewed); });
    $$("[data-plan-activity]").forEach(label => { label.textContent = `demo-plan-${plan.viewed}`; });
    const state = $("[data-plan-status]");
    state.replaceChildren();
    const badge = document.createElement("span");
    const approved = plan.approved && plan.viewed === plan.latest;
    badge.className = "gc-verdict " + (approved ? "gc-verdict--fail" : "gc-verdict--pass");
    const mark = document.createElement("span");
    mark.className = "gc-verdict__mark";
    mark.setAttribute("aria-hidden", "true");
    badge.append(mark, document.createTextNode(approved ? t("Aprobado por Elena · demo", "Approved by Elena · demo") : (plan.viewed < plan.latest ? t("Versión anterior", "Previous version") : t("Pendiente de tu revisión", "Awaiting your review"))));
    state.append(badge);
    const button = $('[data-action="approve"]');
    button.disabled = approved || plan.viewed < plan.latest;
    $("[data-approval-footer]").textContent = approved ? t("Aprobación simulada · esta versión", "Simulated approval · this version") : t("Tu revisión tiene la última palabra", "Your review has the final say");
    $$('[data-show-version="2"]').forEach(item => { item.disabled = plan.latest < 2; });
    $$('[data-show-version]').forEach(item => item.setAttribute("aria-pressed", String(Number(item.dataset.showVersion) === plan.viewed)));
    // Artifact cards identify the same version as the open document.
    $$('[data-open-artifact="plan"] small').forEach(item => { item.textContent = `${t("Versión", "Version")} ${plan.viewed} · ${t("Abrir documento", "Open document")}`; });
  }

  function suggestion(action, customText = "") {
    if (!config.demo) return;
    const response = config.responses[action] || config.responses.custom;
    if (action === "adjust" && config.expert) {
      if (plan.latest === 2) {
        openArtifact("plan", { tab: "changes" });
        announce(t("El ajuste de ejemplo ya está en la versión 2.", "The example adjustment is already in version 2."));
        return;
      }
      plan.latest = 2;
      plan.viewed = 2;
      plan.approved = false; // A substantive change invalidates the earlier approval.
      renderPlanState();
    }
    appendMessage("user", customText || response.question || "");
    clearContext();
    appendMessage("assistant", response.reply, response.artifact);
    if (response.artifact) openArtifact(response.artifact, response);
    input.value = "";
    send.disabled = true;
    mobileView("chat");
  }

  app.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button || button.disabled) return;
    if (button.dataset.reviewAction) { reviewAction(button.dataset.reviewAction); return; }
    if (button.dataset.openArtifact) {
      expanded(false);
      openArtifact(button.dataset.openArtifact, { focus: true });
    } else if (button.dataset.tab) {
      tabView(button.closest("[data-artifact]"), button.dataset.tab);
    } else if (button.dataset.jump) {
      const target = document.getElementById(button.dataset.jump);
      if (target && !target.closest("[hidden]")) target.scrollIntoView({ block: "start" });
    } else if (button.dataset.suggestion) {
      suggestion(button.dataset.suggestion);
    } else if (button.dataset.comment) {
      const feedback = $('[data-owner-feedback]');
      if (config.live && !config.review && liveState.status === 'delivered' && feedback) {
        openArtifact('plan', { tab: 'content' });
        feedback.elements.answer.value = 'question';
        const field = feedback.elements.body;
        const context = t('Sobre «', 'About “') + button.dataset.comment + t('»:', '”:');
        field.value = field.value.trim() ? field.value + '\n\n' + context + '\n' : context + '\n\n';
        feedbackDirty = true;
        mobileView('artifact');
        feedback.scrollIntoView({ block: 'center' });
        field.focus();
        return;
      }
      messageContext = button.dataset.comment;
      $("[data-selection-label]").textContent = messageContext;
      $(".ws-selection").hidden = false;
      $$("[data-commented]").forEach(section => section.removeAttribute("data-commented"));
      button.closest(".ws-document-section").dataset.commented = "true";
      mobileView("chat");
      input.focus();
    } else if (button.dataset.showVersion) {
      plan.viewed = Number(button.dataset.showVersion);
      renderPlanState();
      versions.close();
      openArtifact("plan", { tab: "content", focus: true });
    } else if (button.hasAttribute("data-close-dialog")) {
      button.closest("dialog").close();
    } else if (button.dataset.mobileView) {
      mobileView(button.dataset.mobileView);
      expanded(false);
    } else {
      switch (button.dataset.action) {
        case "conversation":
          if (library.open) library.close();
          expanded(false);
          mobileView("chat");
          if (app.dataset.layout !== "narrow") app.dataset.documentOpen = "false";
          input.focus();
          break;
        case "library": library.showModal(); break;
        case "close-document":
          app.dataset.documentOpen = "false";
          expanded(false);
          mobileView("chat");
          $(".ws-chat-heading [data-action='show-document']").focus();
          break;
        case "show-document": openArtifact(active || app.dataset.initial, { focus: true }); break;
        case "expand":
          expanded(app.dataset.expanded !== "true");
          break;
        case "clear-context": clearContext(); input.focus(); break;
        case "versions": renderPlanState(); versions.showModal(); break;
        case "reset": location.reload(); break;
        case "approve":
          if (plan.viewed === plan.latest && !plan.approved) approval.showModal();
          break;
        case "confirm-approval":
          if (plan.viewed !== plan.latest || plan.approved) break;
          plan.approved = true;
          renderPlanState();
          approval.close();
          appendMessage("assistant", t(`Aprobaste la versión ${plan.viewed} en esta simulación. En el flujo real, esta aprobación identifica exactamente la versión que recibirá el dueño.`, `You approved version ${plan.viewed} in this simulation. In the real flow, this approval identifies the exact version the owner will receive.`));
          announce(t("Aprobación simulada. No se publicó ni se envió nada.", "Approval simulated. Nothing was published or sent."));
          break;
      }
    }
  });

  app.addEventListener("keydown", event => {
    const tab = event.target.closest("[role='tab']");
    if (tab && ["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const tabs = $$("[role='tab']", tab.parentElement);
      const current = tabs.indexOf(tab);
      const index = event.key === "Home" ? 0 : (event.key === "End" ? tabs.length - 1 : (current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length);
      tabView(tab.closest("[data-artifact]"), tabs[index].dataset.tab, true);
    }
    if (event.key === "Escape" && !$("dialog[open]")) {
      expanded(false);
      mobileView("chat");
    }
  });

  composer.addEventListener("submit", event => {
    event.preventDefault();
    if (config.live) { liveSend(); return; }
    const text = input.value.trim();
    if (config.demo && text) suggestion("custom", text);
  });
  input.addEventListener("input", () => {updateSend();saveReviewDraft();});
  app.addEventListener('input',event=>{
    if(event.target.closest('[data-owner-feedback]')) feedbackDirty=true;
    if(!event.target.matches('[data-review-part]'))return;
    const field=event.target;
    if(field.value.trim())reviewComments.set(field.dataset.reviewPart,field.value);
    else reviewComments.delete(field.dataset.reviewPart);
    updateSend();saveReviewDraft();
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!send.disabled) composer.requestSubmit();
    }
  });
  $$(".ws-checklist").forEach(list => list.addEventListener("change", () => {
    const checked = $$("input:checked", list).length;
    const total = $$("input", list).length;
    $("[data-checklist-progress]", list.parentElement).textContent = `${checked} / ${total} ${t("listos", "done")}`;
  }));

  app.addEventListener('change', async event => {
    if(event.target.closest('[data-owner-feedback]'))feedbackDirty=true;
    const field=event.target.closest('[data-checklist-item]');
    if(!field || !config.live || config.review)return;
    const list=field.closest('[data-persistent-checklist]');
    const status=$('[data-checklist-status]',list);
    const previous=!field.checked;
    progressPosting++;field.disabled=true;
    status.textContent=t('Guardando…','Saving…');
    let saved=false;
    try {
      const result=await livePost('checklist',{revision:list.dataset.checklistRevision,item:field.dataset.checklistItem,checked:field.checked});
      $('[data-checklist-progress]',list).textContent=`${result.completed} / ${result.total} ${t('listos','done')}`;
      status.textContent=t('Guardado para esta versión.','Saved for this version.');
      saved=true;
    }catch(error){field.checked=previous;status.textContent=t('No se guardó. ','Not saved. ')+error.message;}
    finally{field.disabled=false;progressPosting--;if(saved)await poll();}
  });

  app.addEventListener('submit', async event => {
    const form=event.target.closest('[data-owner-feedback]');
    if(!form)return;
    event.preventDefault();
    if(progressPosting)return;
    const payload={revision:form.dataset.feedbackRevision,answer:form.elements.answer.value,body:form.elements.body.value};
    if(!pendingFeedback || JSON.stringify(pendingFeedback.payload)!==JSON.stringify(payload))pendingFeedback={id:crypto.randomUUID(),payload};
    const button=$('button[type="submit"]',form),status=$('[data-feedback-status]',form);
    button.disabled=true;progressPosting++;status.textContent=t('Guardando…','Saving…');
    let saved=false;
    try {
      await livePost('feedback',{id:pendingFeedback.id,...payload});
      status.textContent=t('Tu comentario quedó guardado.','Your comment was saved.');
      pendingFeedback=null;feedbackDirty=false;saved=true;
    }catch(error){status.textContent=t('No se guardó. ','Not saved. ')+error.message;}
    finally{button.disabled=false;progressPosting--;if(saved)await poll();}
  });

  const unit = $(".ws-token-measure").getBoundingClientRect().width;
  const layout = () => {
    const width = app.getBoundingClientRect().width;
    app.dataset.layout = width < unit * 9 ? "narrow" : width < unit * 12 ? "compact" : "wide";
  };
  new ResizeObserver(layout).observe(app);
  layout();
  if (active) {
    openArtifact(active);
    mobileView("chat");
  }
  renderPlanState();
  if (config.live) {
    $('[data-live-retry]').addEventListener('click', async () => {
      try { if(config.review){await fetch(`/api/chat/${encodeURIComponent(config.store)}/retry`,{method:'POST',headers:{'X-GoChato-CSRF':config.csrf,'Content-Type':'application/json'},body:'{}'});}else{await livePost('retry', {});} await poll(); }
      catch (error) { connectionError(error.message); }
    });
    $('[data-live-upload]').addEventListener('click', () => $('#ws-upload').click());
    $('#ws-upload').addEventListener('change', async event => {
      const file = event.target.files[0];
      if (!file) return;
      if (file.size > (config.review ? 20000000 : 10000000) || uploads.length >= (config.review ? 2 : 4)) {
        connectionError(config.review ? t('Usa hasta dos archivos Excel o Word de menos de 20 MB.','Use up to two Excel or Word files smaller than 20 MB.') : t('Usa hasta cuatro imágenes, de menos de 10 MB cada una.', 'Use up to four images, smaller than 10 MB each.'), false);
        return;
      }
      try {
        const response = await fetch(`${apiRoot}/uploads`, {method:'POST',credentials:'same-origin',headers:{'Content-Type':file.type,'X-Filename':encodeURIComponent(file.name),'X-GoChato-CSRF':config.csrf},body:file});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail);
        uploads.push(data);
        const chip = document.createElement('span');
        chip.className = 'ws-upload-chip';
        chip.textContent = data.name;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'ws-text-button';
        remove.textContent = '×';
        remove.setAttribute('aria-label',t('Quitar captura','Remove screenshot'));
        remove.addEventListener('click',()=>{uploads=uploads.filter(item=>item.id!==data.id);chip.remove();updateSend();});
        chip.append(remove);
        $('#ws-upload-list').append(chip);
        updateSend();
      } catch (error) { connectionError(error.message,false); }
      event.target.value = '';
    });
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)poll();});
    window.addEventListener('pagehide',()=>clearTimeout(pollTimer));
    poll();
    requestAnimationFrame(() => { thread.scrollTop = thread.scrollHeight; });
  }
  app.dataset.ready = "true";
})();
