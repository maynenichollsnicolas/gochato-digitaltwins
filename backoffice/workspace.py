"""Presentation models for the conversation/document workspace.

The interactive example is fictional and never reads a store. File views keep
Reader's approval boundaries; no conversation is reconstructed from sources.
"""

from markdown_it import MarkdownIt
import csv
import io
import re

from backoffice.readmodels import PAGES, Unavailable


def sections(body):
    """Split at actual Markdown headings, ignoring heading-like fenced code."""
    lines = body.splitlines()
    tokens = MarkdownIt().parse(body)
    starts = [token.map[0] for token in tokens if token.type == "heading_open" and token.tag == "h2"]
    if starts and starts[0] > 0:
        starts.insert(0, 0)
    if not starts:
        starts = [0]
    result = []
    for i, start in enumerate(starts):
        chunk = lines[start: starts[i + 1] if i + 1 < len(starts) else len(lines)]
        title = ""
        if chunk and chunk[0].startswith("## "):
            title = chunk.pop(0)[3:].strip()
        elif chunk and chunk[0].startswith("# "):
            chunk.pop(0)  # the artifact header already contains the document title
        result.append({"kind": "prose", "title": title, "body": "\n".join(chunk).strip()})
    return result


def document_artifact(document, title=None):
    return {
        "id": document.name, "title": title or document.meta.get("title", document.name),
        "subtitle": "", "status": document.status, "version": document.meta.get("version", ""),
        "sections": sections(document.body), "changes": [],
        "sources": [document.source], "activity": document.meta.get("activity", ""),
        "downloads": [],
    }


def campaign_artifact(reader, artifact, path):
    """Draw only the saved worksheet values; never invent a campaign or budget."""
    try:rows=list(csv.DictReader(io.StringIO(reader.text(path))))
    except (Unavailable,ValueError):return artifact
    groups={}
    for row in rows:
        campaign,adset=row.get('campaign',''),row.get('ad set','')
        if not campaign or not adset:continue
        sets=groups.setdefault(campaign,{})
        if adset not in sets:
            sets[adset]={'name':adset,'segment':row.get('segment',''),'budget':next((v for k,v in row.items() if k and k.startswith('budget for the period')),''),'ads':[]}
        ad=row.get('ad','')
        if ad and ad not in sets[adset]['ads']:sets[adset]['ads'].append(ad)
    if groups:
        for section in artifact['sections']:
            if re.match(r'4(?:\.|\s|[):])',section['title']):
                section['campaigns']=[{'name':name,'sets':list(sets.values())} for name,sets in groups.items()]
                artifact['sources'].append(path)
                break
    return artifact


def file_workspace(reader, role, lang, selected="", page=""):
    t = lambda es, en: es if lang == "es" else en
    artifacts, queue, checklist = [], [], []
    if role == "owner":
        owner = reader.owner(selected) if selected else None
        store = owner["store"] if owner else None
        if owner:
            artifacts = [document_artifact(p, PAGES[p.name][1 if lang == "es" else 2]) for p in owner["pages"]]
            if owner["delivery"]:
                delivery = owner["delivery"]
                plan = document_artifact(delivery["page"], t("Tu plan para Meta", "Your Meta plan"))
                campaign_artifact(reader,plan,f"stores/{selected}/deliverables/structure-{delivery['date']}.csv")
                plan["id"] = "plan"
                plan["downloads"] = [{"name": t("Descargar Excel", "Download Excel") if name.endswith(".xlsx") else name, "href": f"/office/download/{selected}/{name}"} for name in delivery["files"] if not name.endswith(".html")]
                artifacts.append(plan)
                checklist = delivery["checklist"]
        message = t("Estos son los documentos disponibles de tu tienda. Puedes abrirlos al lado y volver a la conversación en cualquier momento.", "These are your store’s available documents. Open them alongside this conversation and return at any time.")
    else:
        queue = reader.queue()
        selected = selected if any(row["item"] == selected for row in queue) else (queue[0]["item"] if queue else "")
        store = reader.store(selected) if selected else None
        if selected and store:
            for name, title in (("caro-brief", t("Brief de la tienda", "Store brief")), ("plan", t("Plan para revisar", "Plan to review"))):
                try:
                    document = reader.document(f"stores/{selected}/knowledge/{name}.md")
                    if document.meta.get("store", selected) == selected:
                        artifacts.append(document_artifact(document, title))
                except Unavailable:
                    pass
        message = t("Aquí puedes consultar los documentos de la tienda asignada a tu revisión. Los comentarios y las aprobaciones están disponibles como ejemplo en la demo interactiva.", "Read the documents for the store assigned to your review here. Comments and approvals can be explored in the interactive example.")
    return {
        "demo": False, "role": role, "store": store, "stores": reader.stores,
        "selected_store": selected, "queue": queue, "artifacts": artifacts,
        "initial": page or ("plan" if any(a["id"] == "plan" for a in artifacts) else (artifacts[0]["id"] if artifacts else "")),
        "messages": [{"who": "system", "body": message, "cards": [a["id"] for a in artifacts[:2]]}],
        "suggestions": [], "checklist": checklist, "stages": owner["stages"] if role == "owner" and owner else [],
        "responses": {}, "warnings": reader.warnings,
        "active_stage": owner["active_stage"] if role == "owner" and owner else None,
    }


def demo_workspace(role, lang):
    """Two explicit scenarios: owner delivery and expert review, never live advice."""
    t = lambda es, en: es if lang == "es" else en
    expert = role == "caro"
    prose = lambda title, body: {"kind": "prose", "title": title, "body": body}
    artifacts = [
        {
            "id": "diagnosis", "title": t("Así está tu tienda", "Your store at a glance"),
            "subtitle": t("El punto de partida que construimos contigo.", "The starting point we built with you."),
            "status": "confirmed", "version": "1", "activity": "demo-diagnosis-1",
            "sections": [
                {"kind": "photo", "title": "Luma", "body": t("Objetos para la casa, elegidos con calma.", "Thoughtfully chosen objects for the home.")},
                prose(t("Lo que hace especial a Luma", "What makes Luma special"), t("Una tienda de objetos para la casa que vende por su sitio e Instagram. Sus productos se compran para regalar y para renovar espacios cotidianos.", "A homeware store selling through its website and Instagram. Its products are bought as gifts and to refresh everyday spaces.")),
                prose(t("Lo que queremos entender", "What we want to understand"), t("Qué productos atraen a nuevos compradores y cuáles ayudan a que vuelvan. El primer paso es ordenar lo que ya sabemos, antes de abrir más campañas.", "Which products attract new buyers and which bring them back. The first step is to organize what we know before opening more campaigns.")),
                prose(t("Confirmado contigo", "Confirmed with you"), t("- Vendes por tu sitio e Instagram.\n- Preparas los pedidos en tu taller.\n- Tienes fotos de producto y puedes grabar videos cortos.", "- You sell through your website and Instagram.\n- You prepare orders at your studio.\n- You have product photos and can record short videos.")),
            ], "changes": [], "sources": ["demo/owner-answers · ejemplo ficticio"], "downloads": [],
        },
        {
            "id": "objectives", "title": t("Lo que queremos lograr", "What we want to achieve"),
            "subtitle": t("Un objetivo compartido para las próximas cuatro semanas.", "One shared objective for the next four weeks."),
            "status": "confirmed", "version": "1", "activity": "demo-objectives-1",
            "sections": [
                prose(t("El objetivo", "The objective"), t("**Entender qué productos y mensajes ayudan a Luma a conseguir nuevos compradores.**\n\nLa idea de esta muestra es que puedas ver cómo un objetivo se transforma en un documento y sigue disponible mientras conversas.", "**Understand which products and messages help Luma reach new buyers.**\n\nThis example shows how an objective becomes a document that remains available as you talk.")),
                prose(t("Cómo lo vamos a mirar", "How we will review it"), t("- Las compras que registra la tienda.\n- El gasto de las campañas.\n- Los anuncios y productos que despiertan interés.\n\nEn una tienda real, cada línea tendrá su punto de partida y su fuente.", "- Purchases recorded by the store.\n- Campaign spending.\n- Ads and products that attract interest.\n\nFor a real store, each line has a baseline and a source.")),
            ], "changes": [], "sources": ["demo/objective · " + t("ejemplo ficticio", "fictional example")], "downloads": [],
        },
        {
            "id": "roas", "title": t("Los números de tu plan", "The numbers behind your plan"),
            "subtitle": t("La relación entre lo que inviertes y lo que vendes.", "The relationship between spending and sales."),
            "status": "confirmed", "version": "1", "activity": "demo-roas-1",
            "sections": [
                {"kind": "roas", "title": t("¿Qué significa ROAS?", "What does ROAS mean?"), "body": t("Ventas atribuidas a los anuncios ÷ gasto en anuncios", "Sales attributed to ads ÷ ad spending")},
                prose(t("Un ejemplo sencillo", "A simple example"), t("Si gastas $10.000 en anuncios y se atribuyen $30.000 en ventas, el ROAS es 3. Esto compara ventas con gasto publicitario; no significa que hayas ganado $20.000, porque todavía faltan los otros costos.\n\n**Este ejemplo no fija una meta para tu tienda.** En el proceso real, la calculamos con tus propios costos.", "If ad spending is $10,000 and attributed sales are $30,000, ROAS is 3. This compares sales with ad spending; it does not mean $20,000 of profit, because other costs still apply.\n\n**This example does not set a target for your store.** In the real process, we calculate it from your costs.")),
                prose(t("Siempre a mano", "Always at hand"), t("Puedes abrir esta explicación desde la conversación y preguntar sobre ella sin cerrar el plan que estás revisando.", "Open this explanation from the conversation and ask about it without losing your place in the plan.")),
            ], "changes": [], "sources": ["demo/roas-explanation · " + t("ejemplo aritmético", "arithmetic example")], "downloads": [],
        },
    ]
    plan = {
        "id": "plan", "title": t("Tu plan para Meta", "Your Meta plan"),
        "subtitle": t("Luma · Un camino claro para las próximas cuatro semanas.", "Luma · A clear path for the next four weeks."),
        "status": "draft" if expert else "approved", "version": "1" if expert else "2", "activity": "demo-plan-1" if expert else "demo-plan-2",
        "sections": [
            {"kind": "overview", "title": t("Una mirada al plan", "The plan at a glance"), "body": t("Presentar Luma, mostrar sus productos en uso y acompañar a quienes ya la conocen.", "Introduce Luma, show its products in use, and follow up with people who already know it.")},
            {"kind": "campaigns", "title": t("Así se conectan tus campañas", "How your campaigns fit together"), "body": t("Una vista ilustrativa de la estructura. Los nombres y montos son ficticios.", "An illustrative structure. Names and amounts are fictional."), "items": [
                {"title": t("Descubrir Luma", "Discover Luma"), "text": t("Personas que todavía no te conocen", "People who do not know you yet"), "amount": "$180.000"},
                {"title": t("Volver a mirar", "Take another look"), "text": t("Personas que ya mostraron interés", "People who have shown interest"), "amount": "$120.000"},
            ]},
            prose(t("Qué mostrar en los anuncios", "What to show in the ads"), t("**Un producto, en una situación real.**\n\nEn esta muestra, el documento reúne la idea, los materiales y los pasos para preparar una campaña. Puedes comentar una parte concreta y seguir conversando sobre ella al lado.", "**One product in a real situation.**\n\nIn this example, the document brings together the idea, materials, and steps to prepare a campaign. Comment on a particular section and keep discussing it alongside the document.")),
            {"kind": "checklist", "title": t("Tus próximos pasos", "Your next steps"), "body": t("Marca los pasos para probar la interacción. Se reinician al recargar esta demo.", "Tick the steps to try the interaction. They reset when this demo reloads."), "items": [t("Revisar que el pixel registre compras", "Check that the pixel records purchases"), t("Reunir fotos y videos de los productos", "Gather product photos and videos"), t("Preparar el primer anuncio", "Prepare the first ad")]},
        ],
        "changes": [t("La versión 2 reúne los próximos pasos en una sola lista.", "Version 2 brings the next steps into one checklist."), t("Caro pidió hacer más clara la diferencia entre las dos campañas.", "Caro asked for a clearer distinction between the two campaigns.")],
        "sources": ["demo/diagnosis-v1", "demo/objectives-v1", "demo/plan · " + t("contenido ficticio", "fictional content")], "downloads": [],
    }
    if expert:
        artifacts.insert(0, {
            "id": "brief", "title": t("Luma, en contexto", "Luma, in context"),
            "subtitle": t("Lo esencial antes de entrar al plan.", "The essentials before reviewing the plan."),
            "status": "draft", "version": "1", "activity": "demo-brief-1",
            "sections": [prose(t("La tienda", "The store"), t("Luma vende objetos para la casa por su sitio e Instagram. El dueño ya confirmó su diagnóstico, sus objetivos y los datos que entregó.", "Luma sells homeware through its website and Instagram. The owner has confirmed the diagnosis, objectives, and information provided.")), prose(t("Dónde poner tu atención", "Where to focus"), t("1. Si la estructura corresponde a lo que la tienda puede ejecutar.\n2. Si cada campaña tiene un propósito claro.\n3. Si el dueño entiende qué debe preparar.\n\nEste brief es un ejemplo de interfaz. No es una evaluación real de una tienda.", "1. Whether the structure fits what the store can execute.\n2. Whether every campaign has a clear purpose.\n3. Whether the owner understands what to prepare.\n\nThis brief is an interface example, not a real store assessment."))],
            "changes": [], "sources": ["demo/owner-answers"], "downloads": [],
        })
    artifacts.append(plan)
    if expert:
        messages = [
            {"who": "user", "body": t("Abramos el plan de Luma. ¿Qué debería mirar primero?", "Let’s open Luma’s plan. What should I look at first?"), "cards": []},
            {"who": "assistant", "body": t("Te dejé el plan abierto al lado. Partiría por la estructura y por lo que el dueño tendrá que preparar.\n\nEl brief reúne el contexto y las decisiones para que puedas volver a ellas mientras revisas.", "The plan is open alongside our conversation. I would start with the structure and what the owner needs to prepare.\n\nThe brief brings together the context and decisions so you can revisit them as you review."), "cards": ["brief"]},
            {"who": "assistant", "body": t("Puedes comentar una sección o pedirme un ajuste aquí. Te mostraré la versión que cambia y qué se modificó antes de que la apruebes.\n\nPara probarlo, elige **“Probar un ajuste”**.", "Comment on a section or request an adjustment here. I will show the updated version and the changes before you approve it.\n\nTo try it, choose **“Try an adjustment”**."), "cards": ["plan"]},
        ]
    else:
        messages = [
            {"who": "user", "body": t("Ya revisé mis objetivos. ¿Cómo seguimos?", "I have reviewed my objectives. What comes next?"), "cards": []},
            {"who": "assistant", "body": t("Tu plan ya está listo en este ejemplo. Caro revisó esta versión y puedes recorrerla al lado, sin salir de la conversación.\n\nPartamos por cómo se conectan tus campañas y qué necesitas preparar.", "Your plan is ready in this example. Caro has reviewed this version, and you can explore it alongside our conversation.\n\nLet’s start with how your campaigns fit together and what you need to prepare."), "cards": ["plan"]},
            {"who": "assistant", "body": t("También dejé a mano el diagnóstico y los números que fuimos construyendo. Si aparece una duda, abre el documento y conversemos sobre esa parte.", "The diagnosis and numbers we built together are also at hand. If a question comes up, open the document and we can discuss that section."), "cards": ["diagnosis", "roas"]},
        ]
    return {
        "demo": True, "role": role, "store": {"slug": "demo-luma", "title": "Luma", "simulated": True},
        "stores": [], "selected_store": "", "queue": [], "artifacts": artifacts, "initial": "plan",
        "messages": messages, "checklist": [], "stages": ["approved"] * 5 if not expert else ["confirmed"] * 4 + ["pending"],
        "suggestions": [
            {"action": "adjust", "label": t("Probar un ajuste", "Try an adjustment")} if expert else {"action": "roas", "label": t("Explícame el ROAS", "Explain ROAS")},
            {"action": "changes", "label": t("Ver qué cambió", "See what changed")},
            {"action": "question", "label": t("Preparar una pregunta", "Prepare a question")} if expert else {"action": "steps", "label": t("¿Por dónde empiezo?", "Where do I start?")},
        ],
        "responses": {
            "roas": {"question": t("Explícame el ROAS con un ejemplo.", "Explain ROAS with an example."), "reply": t("Abrí los números del plan al lado. El ejemplo compara $10.000 de gasto con $30.000 de ventas atribuidas: ROAS 3. No es una meta ni una medida de utilidad.\n\nEn el proceso real lo revisamos con los costos de tu tienda.", "The numbers are open alongside this conversation. The example compares $10,000 of spending with $30,000 of attributed sales: ROAS 3. It is neither a target nor a measure of profit.\n\nIn the real process, we review it with your store’s costs."), "artifact": "roas"},
            "steps": {"question": t("¿Por dónde empiezo con mi plan?", "Where do I start with my plan?"), "reply": t("Abrí la lista de próximos pasos. En esta demo puedes marcar las tareas para ver cómo el documento acompaña la conversación.\n\nEn una tienda real, los pasos serán los de su plan aprobado.", "The next-steps checklist is open. In this demo, tick the tasks to see how the document accompanies the conversation.\n\nFor a real store, these will be the steps in its approved plan."), "artifact": "plan", "section": "checklist"},
            "changes": {"question": t("Muéstrame qué cambió en esta versión.", "Show me what changed in this version."), "reply": t("Abrí “Qué cambió” en el documento. Cada ajuste queda ligado a una versión, para que puedas revisar el resultado sin perder la conversación.", "The document’s “What changed” tab is open. Each adjustment is tied to a version so you can review the result without losing the conversation."), "artifact": "plan", "tab": "changes"},
            "adjust": {"question": t("Deja una sola lista de próximos pasos y aclara para quién es cada campaña.", "Keep one next-steps checklist and clarify who each campaign is for."), "reply": t("Apliqué el ajuste de ejemplo a la versión 2. Reuní los próximos pasos y aclaré el propósito de las dos campañas. Puedes ver el detalle en “Qué cambió”.\n\nEsta simulación no ejecutó un agente ni modificó una tienda.", "The example adjustment is applied to version 2. I brought the next steps together and clarified the purpose of both campaigns. See the details in “What changed”.\n\nThis simulation did not run an agent or change a store."), "artifact": "plan", "tab": "changes"},
            "question": {"question": t("Preparemos una pregunta para el dueño.", "Let’s prepare a question for the owner."), "reply": t("Dejé una pregunta de ejemplo para que revises cómo se sentiría este paso: “¿Cuántos videos de producto puedes preparar por semana?”.\n\nEn el flujo real, el agente te mostrará la lista y esperará tu aceptación antes de enviarla.", "Here is an example question to show how this step would feel: “How many product videos can you prepare per week?”.\n\nIn the real flow, the agent will show you the list and wait for your acceptance before sending it."), "artifact": "brief"},
            "custom": {"reply": t("Tu mensaje quedó en esta conversación de prueba. Para explorar una respuesta preparada, usa las sugerencias de abajo.\n\nEsta demo muestra la interacción: todavía no está conectada a un agente.", "Your message is in this sample conversation. To explore a prepared response, use the suggestions below.\n\nThis demo shows the interaction and is not yet connected to an agent.")},
        }, "warnings": [],
    }
