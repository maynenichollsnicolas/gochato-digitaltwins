"""Caro's explicit actions: immutable sources, version checks and release receipts."""

import hashlib
import io
import re
import uuid
import zipfile

from backoffice.files import read_state
from backoffice.readmodels import Reader, Unavailable, parse_document
from backoffice.runtime import atomic, clean_text, json_file, now, timestamp, write_json


def plan_content(text):
    body = parse_document(text, "plan", "").body
    body = re.split(r'\n## Sources\s*\n',body,maxsplit=1)[0]
    approval = r"^\s*(?:\*\*)?(?:\[Aprobación de Caro: pendiente\]|\[Caro's approval: pending\]|Revisado y aprobado por Caro el [^\n]+\.|Reviewed and approved by Caro on [^\n]+\.)(?:\*\*)?\s*$"
    return re.sub(approval, "", body, flags=re.M).strip()


class ReviewStore:
    def __init__(self, repo):
        self.repo = repo

    def actions(self, slug):
        self.repo.require(slug)
        return json_file(self.repo.data / f"reviews/{slug}.json", [])

    def view(self, slug):
        user = self.repo.require(slug)
        reader = Reader(self.repo.root)
        row = next((r for r in reader.state if r["item"] == slug), None)
        folder = reader.safe(f"stores/{slug}/review")
        versions = []
        for path in folder.glob("plan-*-for-caro.html"):
            match = re.fullmatch(r"plan-(\d{4}-\d{2}-\d{2})(?:-v(\d+))?-for-caro.html", path.name)
            if match:
                reader.safe(str(path.relative_to(self.repo.root)))
                versions.append((match[1], int(match[2] or 1), path))
        if not versions:
            raise Unavailable("Todavía se está preparando el plan. / The plan is still being prepared.")
        date, number, _ = max(versions)
        version = date + (f"-v{number}" if number > 1 else "")
        files = [f"plan-{version}-for-caro.{ext}" for ext in ("html", "docx")] + [f"worksheets-{version}-for-caro.xlsx"]
        digest = hashlib.sha256()
        for name in ["knowledge/plan.md", *["review/" + n for n in files]]:
            p = reader.safe(f"stores/{slug}/{name}")
            if not p.is_file():
                raise Unavailable("La versión aún no está completa. / The version is not complete yet.")
            digest.update(name.encode()); digest.update(p.read_bytes())
        questions = ""
        paths = sorted(reader.safe(f"stores/{slug}/runs").glob("*/questions.md"))
        if paths:
            questions = reader.text(str(paths[-1].relative_to(self.repo.root)))
        pending_questions = bool(row and re.search(r"question list to accept|lista de preguntas.*acept|preguntas.*por aceptar", row["result"], re.I))
        if pending_questions:
            digest.update(questions.encode())
        report_paths = sorted(reader.safe(f"stores/{slug}/runs").glob("*/caro-review.md"))
        report = reader.text(str(report_paths[-1].relative_to(self.repo.root))) if report_paths else ""
        return {"slug":slug,"user":user,"row":row,"version":version,"number":number,"revision":digest.hexdigest(),"files":files,"questions":questions if pending_questions else "","report":report,"can_act":bool(row and row["job"]=="caro" and row["status"]=="waiting"),"actions":self.actions(slug)}

    def upload(self, slug, filename, body):
        self.repo.require(slug)
        extension = ".xlsx" if filename.lower().endswith(".xlsx") else (".docx" if filename.lower().endswith(".docx") else "")
        if not extension or len(body) > 20_000_000:
            raise ValueError("Usa un Excel o Word de menos de 20 MB. / Use an Excel or Word file smaller than 20 MB.")
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                names = archive.namelist()
                expected = "xl/workbook.xml" if extension==".xlsx" else "word/document.xml"
                if expected not in names or any(n.lower().endswith("vbaproject.bin") for n in names) or sum(i.file_size for i in archive.infolist()) > 60_000_000:
                    raise ValueError()
                from backoffice.runtime import SECRET
                if any(SECRET.search(archive.read(n).decode('utf-8',errors='replace')) for n in names if n.endswith('.xml')):
                    raise ValueError()
        except (ValueError, zipfile.BadZipFile):
            raise ValueError("El archivo no es un documento compatible. / The document is not supported.") from None
        identifier = uuid.uuid4().hex
        atomic(self.repo.data / f"review-uploads/{slug}/{identifier}{extension}", body)
        return {"id":identifier,"extension":extension,"name":filename.rsplit("/",1)[-1][:120]}

    def save_action(self, slug, values):
        """Caller holds the store execution lock and service mutex."""
        identifier = values.get("id", "")
        if not isinstance(identifier,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}",identifier):
            raise ValueError("Identificador inválido. / Invalid identifier.")
        existing = next((a for a in self.actions(slug) if a["id"]==identifier),None)
        if existing:
            return existing
        view = self.view(slug)
        if not view["can_act"] or values.get("revision") != view["revision"]:
            raise ValueError("Esta versión cambió. Actualízala antes de continuar. / This version changed. Refresh before continuing.")
        action = values.get("action")
        if action not in ("review","accept-questions","approve"):
            raise ValueError("Acción no disponible. / Action unavailable.")
        if action == "approve" and view["questions"]:
            raise ValueError("Primero resuelve la ronda de preguntas. / Resolve the question round first.")
        if action == "accept-questions" and (not view["questions"] or any(a["action"]=="accept-questions" for a in view["actions"])):
            raise ValueError("Solo hay una ronda de preguntas. / Only one question round is available.")
        body = values.get("body", "")
        if body:
            body = clean_text(body)
        comments = values.get("comments",[])
        if not isinstance(comments,list) or len(comments)>8:
            raise ValueError("Comentarios inválidos. / Invalid comments.")
        lines=[]
        for item in comments:
            if not isinstance(item,dict):raise ValueError('Comentario inválido. / Invalid comment.')
            try:part=int(item.get("part",0))
            except (ValueError,TypeError):raise ValueError('Parte inválida. / Invalid part.') from None
            if part not in range(1,9):raise ValueError("Parte inválida. / Invalid part.")
            lines += [f"## Parte {part}",clean_text(item.get("body",""),2000),""]
        uploads=values.get("uploads",[])
        if not isinstance(uploads,list) or len(uploads)>2:
            raise ValueError("Archivos inválidos. / Invalid files.")
        staged=[]
        for item in uploads:
            if not isinstance(item,str) or not re.fullmatch(r"[a-f0-9]{32}\.(?:xlsx|docx)",item):
                raise ValueError("Archivo no disponible. / File unavailable.")
            source=self.repo.data/f"review-uploads/{slug}/{item}"
            if not source.is_file() or source.is_symlink():raise ValueError("Archivo no disponible. / File unavailable.")
            staged.append(source)
        if action=="review" and not(body or lines or staged):
            raise ValueError("Escribe un comentario o adjunta un archivo. / Add a comment or a file.")
        if action=='approve' and (body or lines or staged):
            raise ValueError('Envía los ajustes y revisa su resultado antes de aprobar. / Submit changes and review their result before approving.')
        date=now().date().isoformat()
        marker={"review":"Enviar revisión","accept-questions":"Acepto estas preguntas","approve":"Apruebo esta versión"}[action]
        text=f"# {slug} · revisión de Caro · {timestamp()}\n\nReviewer: Caro\nVersion: {view['version']}\nRevision: {view['revision']}\nAction: {action}\nSimulated review: {'yes' if view['user']['simulated'] else 'no'}\n\n{marker}: {view['version']}\n\n"+"\n".join(lines)+(body+"\n" if body else "")
        folder=self.repo.root/f"stores/{slug}"
        def unique(topic,extension):
            candidate=folder/f"sources/{topic}{extension}"
            i=2
            while candidate.exists():
                candidate=folder/f"sources/{topic}-{i}{extension}";i+=1
            return candidate
        paths=[]
        for source in staged:
            topic=f"review-{date}-caro-{'worksheets' if source.suffix=='.xlsx' else 'plan'}"
            target=unique(topic,source.suffix);atomic(target,source.read_bytes());paths.append(str(target.relative_to(folder)))
        target=unique(f"chat-{date}-caro-review",".md")
        atomic(target,text.encode());paths.append(str(target.relative_to(folder)))
        event=f"{date}-backoffice-{identifier}"
        with (folder/'log.md').open('a') as stream:
            stream.write(f"\n## [{timestamp()}] {event} | back office | Caro: {marker} ({view['version']})\n- read: review/{view['files'][0]}\n- wrote: {'; '.join(paths)}\n- next: caro-review, waiting\n")
        with (folder/'index.md').open('a') as stream:
            stream.write("\n"+"\n".join(f"- [{p}]({p}) · {date} · Caro, {marker}" for p in paths)+"\n")
        record=read_state(self.repo.root/'records/state.md')
        record.update(record.row_for(slug),{'job':'caro-review','status':'waiting','since':timestamp(),'result':f"stores/{slug}/{paths[-1]} — {marker}: {view['version']}"}).write()
        result={'id':identifier,'action':action,'body':body,'comments':comments,'version':view['version'],'revision':view['revision'],'sources':paths,'at':timestamp()}
        if action=='approve':
            result['content']=plan_content((folder/'knowledge/plan.md').read_text())
        write_json(self.repo.data/f"reviews/{slug}.json",view['actions']+[result])
        write_json(self.repo.data/f"review-drafts/{slug}.json",{})
        return result

    def approval(self, slug):
        return next((a for a in reversed(self.actions(slug)) if a['action']=='approve'),None)

    def confirm_kinds(self,slug,body):
        user=self.repo.require(slug);body=clean_text(body)
        date=now().date().isoformat();identifier=uuid.uuid4().hex
        relative=f'sources/chat-{date}-nicolas-classification-{identifier[:8]}.md'
        folder=self.repo.root/f'stores/{slug}'
        text=f'# {slug} · clasificación de Nicolás · {timestamp()}\n\nReviewer: Nicolás\nSimulated: {"yes" if user["simulated"] else "no"}\n\n'+body+'\n'
        atomic(folder/relative,text.encode())
        with (folder/'log.md').open('a') as stream:
            stream.write(f'\n## [{timestamp()}] {date}-backoffice-{identifier} | back office | Nicolás confirmed change kinds\n- read: Nicolás’s words\n- wrote: {relative}\n- next: Caro, review and approve latest version\n')
        with (folder/'index.md').open('a') as stream:
            stream.write(f'\n- [{relative}]({relative}) · {date} · clasificación de Nicolás\n')
        return relative

    def release(self, slug):
        reader=Reader(self.repo.root)
        folder=reader.safe(f"stores/{slug}/deliverables")
        receipt={"at":timestamp(),"files":{str(p.relative_to(self.repo.root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file() and not p.is_symlink()}}
        p=reader.safe(f"stores/{slug}/knowledge/plan.md")
        receipt['plan_sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
        write_json(self.repo.data/f"delivery/{slug}.json",receipt)
