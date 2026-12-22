"""Live expert workspace and explicit review/mail actions. No embedded documents."""

import hashlib
import json
from urllib.parse import unquote

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from backoffice.orchestrator import AgentError
from backoffice.readmodels import Reader, Unavailable, markdown
from backoffice.review import ReviewStore
from backoffice.workspace import document_artifact, sections, campaign_artifact


def review_workspace(service,slug,lang):
    user=service.repo.require(slug);reader=Reader(service.repo.root)
    view=ReviewStore(service.repo).view(slug)
    artifacts=[]
    for name,title in [('caro-brief','Brief de la tienda' if lang=='es' else 'Store brief'),('plan','Plan para revisar' if lang=='es' else 'Plan to review')]:
        artifact=document_artifact(reader.document(f'stores/{slug}/knowledge/{name}.md'),title)
        artifact['version']=view['version']
        if name=='plan':
            campaign_artifact(reader,artifact,f'stores/{slug}/knowledge/structure.csv')
            artifact['downloads']=[{'name':('Descargar Excel' if lang=='es' else 'Download Excel') if n.endswith('.xlsx') else ('Descargar Word' if lang=='es' else 'Download Word'),'href':f'/review/{slug}/download/{n}'} for n in view['files'] if not n.endswith('.html')]
            for section in artifact['sections']:
                import re
                match=re.match(r'([1-8])(?:\.|\s|[):])',section['title'])
                if match:section['review_part']=int(match[1])
            if view['report']:
                artifact['change_report']=view['report']
        artifacts.append(artifact)
    if view['questions']:
        artifacts.append({'id':'questions','title':'Preguntas para la dueña' if lang=='es' else 'Questions for the owner','status':'draft','version':view['version'],'sections':sections(view['questions']),'sources':[],'downloads':[],'changes':[]})
    messages=[{'id':'review-intro','who':'system','body':('Lee el brief y el plan al lado. Puedes comentar cada parte, adjuntar tu Excel o Word y enviar una revisión. Tu aprobación se guarda para esta versión exacta.' if lang=='es' else 'Read the brief and plan alongside. Comment on each section, attach Excel or Word, and submit your review. Approval is saved for this exact version.'),'cards':[a['id'] for a in artifacts]}]
    for action in view['actions']:
        label={'review':'Revisión enviada','approve':'Aprobación registrada','accept-questions':'Preguntas aceptadas'}[action['action']]
        body='\n\n'.join([f"**{label} · {action['version']}**",*[f"Parte {c['part']}:\n{c['body']}" for c in action['comments']],action['body']]).strip()
        messages.append({'id':action['id'],'who':'user','body':body,'cards':[]})
    state=service.public_state(slug)
    if view['can_act'] and not service.repo.state(slug).get('current') and state['status'] not in ('failed','interrupted'):
        state['status']='reviewing'
    state.update(started=True)
    from backoffice.lanes import case as lane_case
    return {'case':lane_case(service,slug,lang,reader),'live':True,'review':True,'demo':False,'role':'caro','user':user,'store':reader.store(slug),'selected_store':slug,'queue':[r for r in reader.queue() if service.repo.user(r['item'])],'artifacts':artifacts,'initial':'questions' if view['questions'] else 'plan','messages':messages,'suggestions':[],'responses':{},'checklist':[],'stages':[],'active_stage':5,'warnings':reader.warnings,'state':state,'review_view':view}


def add_review_routes(app,templates,service,context,fields,check_origin):
    def require(slug):
        try:service.repo.require(slug)
        except Unavailable:raise HTTPException(404,'Tienda no disponible / Store unavailable') from None

    @app.get('/api/review/{slug}')
    def snapshot(request:Request,slug:str,lang:str='es'):
        require(slug);lang=lang if lang in ('es','en') else 'es'
        try:ws=review_workspace(service,slug,lang)
        except Unavailable as error:raise HTTPException(409,str(error)) from None
        data={**context(lang,'caro'),'request':request,'ws':ws,'csrf':app.state.csrf}
        documents=templates.get_template('_live_documents.html').render(data)
        library=templates.get_template('_live_library.html').render(data)
        view=ws['review_view']
        review={k:view[k] for k in ('revision','version','can_act')}
        review['questions']=bool(view['questions'])
        from backoffice.runtime import json_file
        draft=json_file(service.repo.data/f'review-drafts/{slug}.json',{})
        return {'state':ws['state'],'review':review,'draft':draft,'stage_label':('Revisión de Caro' if lang=='es' else 'Caro’s review'),'messages':[{**m,'html':str(markdown(m['body']))} for m in ws['messages']],'documents':documents,'library':library,'progress':'','revision':hashlib.sha256(documents.encode()).hexdigest(),'artifact_ids':[a['id'] for a in ws['artifacts']]}

    @app.post('/api/review/{slug}/draft')
    async def draft(request:Request,slug:str):
        require(slug);data=await fields(request)
        from backoffice.runtime import clean_text, write_json
        from backoffice.review import ReviewStore
        if data.get('revision')!=ReviewStore(service.repo).view(slug)['revision']:
            raise HTTPException(409,'La versión cambió / The version changed')
        try:
            body=clean_text(data['body']) if data.get('body') else ''
            if not isinstance(data.get('comments',[]),list) or any(not isinstance(c,dict) for c in data.get('comments',[])):raise ValueError('Invalid comments')
            comments=[{'part':int(c['part']),'body':clean_text(c['body'],2000)} for c in data.get('comments',[]) if c.get('body')]
            if len(comments)>8 or any(c['part'] not in range(1,9) for c in comments):raise ValueError('Parte inválida')
        except (ValueError,TypeError,KeyError):raise HTTPException(422,'Revisa los comentarios / Check your comments') from None
        write_json(service.repo.data/f'review-drafts/{slug}.json',{'revision':data['revision'],'body':body,'comments':comments})
        return {'saved':True}

    @app.post('/api/review/{slug}/actions',status_code=202)
    async def action(request:Request,slug:str):
        require(slug);data=await fields(request)
        try:
            result=service.review(slug,data)
            return {'id':result['id'],'state':service.public_state(slug)}
        except (AgentError,ValueError,BlockingIOError) as error:
            raise HTTPException(409,str(error)) from None

    @app.post('/api/review/{slug}/uploads',status_code=201)
    async def upload(request:Request,slug:str):
        require(slug);check_origin(request)
        import hmac
        if not hmac.compare_digest(request.headers.get('x-gochato-csrf',''),app.state.csrf):
            raise HTTPException(403,'Actualiza la página / Refresh the page')
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>20_000_000:raise HTTPException(413,'El archivo supera 20 MB / File exceeds 20 MB')
        try:
            result=ReviewStore(service.repo).upload(slug,unquote(request.headers.get('x-filename','')),bytes(body))
            return {**result,'file':result['id']+result['extension']}
        except ValueError as error:raise HTTPException(422,str(error)) from None

    @app.get('/review/{slug}/download/{name}')
    def download(slug:str,name:str):
        require(slug)
        try:
            view=ReviewStore(service.repo).view(slug)
            if name not in view['files'] or not name.endswith(('.xlsx','.docx')):raise Unavailable('File unavailable')
            path=Reader(service.repo.root).safe(f'stores/{slug}/review/{name}')
        except Unavailable:raise HTTPException(404,'Archivo no disponible / File unavailable') from None
        return FileResponse(path,filename=name)

    @app.post('/mail/{key}/resend')
    async def resend(request:Request,key:str):
        data=await fields(request)
        try:await run_in_threadpool(app.state.mailer.resend,key,data.get('id',''))
        except ValueError as error:raise HTTPException(422,str(error)) from None
        return RedirectResponse('/office?role=nicolas#mail-delivery',status_code=303)

    @app.post('/mail/settings')
    async def settings(request:Request):
        data=await fields(request)
        try:app.state.mailer.configure_test(data.get('store',''),data.get('recipient',''))
        except ValueError as error:raise HTTPException(422,str(error)) from None
        return RedirectResponse('/office?role=nicolas#mail-delivery',status_code=303)

    @app.post('/review/{slug}/confirm-kinds')
    async def kinds(request:Request,slug:str):
        require(slug);data=await fields(request)
        from backoffice.runtime import lock
        try:
            with lock(service.repo.data/f'locks/agent-{slug}.lock',blocking=False):
                ReviewStore(service.repo).confirm_kinds(slug,data.get('body',''))
        except (ValueError,BlockingIOError) as error:raise HTTPException(409,str(error)) from None
        # A store escalated only for missing confirmations resumes the delivery of Caro's approved version (bug fix 2026-11-29).
        try:service.resume_after_classification(slug)
        except Exception:pass
        return RedirectResponse('/office?role=nicolas#conversations',status_code=303)


def add_definition_routes(app, service, fields):
    """Caro's definitions checklist and assistant chat (see review_assist.py)."""
    from backoffice.review_assist import ReviewAssistant
    from backoffice.lanes import case

    assistant = ReviewAssistant(service)
    app.state.assistant = assistant
    service.on_review_ready = assistant.ensure

    def require(slug):
        try:
            service.repo.require(slug)
        except Unavailable:
            raise HTTPException(404, 'Tienda no disponible / Store unavailable') from None

    def payload(slug):
        try:
            view = assistant.view(slug)
        except Unavailable as error:
            raise HTTPException(409, str(error)) from None
        review = view.pop('review')
        state = service.public_state(slug)
        for message in view['chat']:
            message['html'] = str(markdown(message['body']))
        return {**view, 'revision': review['revision'], 'can_act': review['can_act'], 'questions': review['questions'], 'questions_html': str(markdown(review['questions'])) if review['questions'] else '', 'state': state, 'case': {k: v for k, v in case(service, slug).items() if k in ('key', 'label', 'tone', 'title', 'owner_name', 'version')}}

    app.state.definition_payload = payload

    @app.get('/api/review/{slug}/definitions')
    def definitions(slug: str):
        require(slug)
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/generate')
    async def generate(request: Request, slug: str):
        require(slug); await fields(request)
        assistant.ensure(slug)
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/item')
    async def item(request: Request, slug: str):
        require(slug); data = await fields(request)
        try:
            assistant.set_item(slug, data.get('version', ''), data.get('item', ''), data.get('s'))
        except (ValueError, Unavailable) as error:
            raise HTTPException(409, str(error)) from None
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/text')
    async def text(request: Request, slug: str):
        require(slug); data = await fields(request)
        try:
            assistant.set_text(slug, data.get('version', ''), data.get('item', ''), {k: data[k] for k in ('reason', 'action', 'comment') if k in data})
        except (ValueError, Unavailable) as error:
            raise HTTPException(409, str(error)) from None
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/note')
    async def note(request: Request, slug: str):
        require(slug); data = await fields(request)
        try:
            assistant.note(slug, data.get('version', ''), data.get('item', ''), data.get('id', ''), data.get('body', ''))
        except (ValueError, Unavailable) as error:
            raise HTTPException(409, str(error)) from None
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/ask', status_code=202)
    async def ask(request: Request, slug: str):
        require(slug); data = await fields(request)
        try:
            assistant.ask(slug, data.get('id', ''), data.get('body', ''), data.get('about') or None)
        except (ValueError, Unavailable) as error:
            raise HTTPException(409, str(error)) from None
        return payload(slug)

    @app.post('/api/review/{slug}/definitions/submit', status_code=202)
    async def submit(request: Request, slug: str):
        require(slug); data = await fields(request)
        try:
            assistant.submit(slug, data.get('version', ''), data.get('revision', ''), data.get('id', ''))
        except (AgentError, ValueError, BlockingIOError, Unavailable) as error:
            raise HTTPException(409, str(error)) from None
        return payload(slug)

    return assistant
