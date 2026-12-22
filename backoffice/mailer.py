"""Plain-text SMTP outbox with durable receipts and no automatic ambiguous retry."""

from collections import Counter
from email.message import EmailMessage
import hashlib
import json
import smtplib
import ssl
import threading

from backoffice.files import read_outbox
from backoffice.readmodels import Reader
from backoffice.runtime import json_file, lock, timestamp, write_json, is_demo_notice, DEMO_PREFIX
from backoffice.tools.check_requirements import SMTPConfig, email_address


class Mailer:
    def __init__(self, repo, transport=None):
        self.repo=repo
        self.transport=transport or self.smtp
        self.stopping=threading.Event()
        self.thread=None

    def settings(self):
        return json_file(self.repo.data/'mail-settings.json',{'enabled_stores':[],'test_recipients':{}})

    def configure_test(self, slug, recipient):
        if not isinstance(slug,str) or not isinstance(recipient,str):raise ValueError('Revisa la tienda y el correo.')
        user=self.repo.require(slug)
        if not user['simulated']:
            raise ValueError('Solo puedes redirigir correos de tiendas simuladas.')
        recipient=email_address(recipient)
        with lock(self.repo.data/'locks/mail.lock'):
            settings=self.settings()
            settings['enabled_stores']=list(dict.fromkeys(settings['enabled_stores']+[slug]))
            settings['test_recipients'][slug]=recipient
            write_json(self.repo.data/'mail-settings.json',settings)

    def rows(self):
        counts=Counter();result=[]
        for row in read_outbox(self.repo.root/'records/outbox.md').rows:
            identity=json.dumps({k:row[k] for k in row if k!='status'},sort_keys=True,ensure_ascii=False)
            counts[identity]+=1
            key=hashlib.sha256((identity+str(counts[identity])).encode()).hexdigest()
            result.append((key,row))
        return result

    def receipts(self):
        return json_file(self.repo.data/'mail-ledger.json',{})

    def info(self):
        ledger=self.receipts();settings=self.settings()
        try:
            config=SMTPConfig.from_environment();ready=True;sender=config.sender
        except ValueError:
            ready=False;sender=''
        try:rows=self.rows()
        except ValueError:rows=[]
        return {'ready':ready,'sender':sender,'settings':settings,'rows':[{'key':key,**dict(row),'receipt':ledger.get(key,{})} for key,row in rows if row['store'] in settings['enabled_stores']]}

    @staticmethod
    def smtp(config, message):
        with smtplib.SMTP(config.host,config.port,timeout=20) as server:
            server.ehlo();server.starttls(context=ssl.create_default_context());server.ehlo()
            server.login(config.user,config.password)
            return server.send_message(message)

    def _address(self, row, settings):
        user=self.repo.require(row['store'])
        if is_demo_notice(row) and row['to'] != 'nicolas':
            raise ValueError('Un aviso del reloj de demo solo puede dirigirse a Nicolás.')
        if user['simulated'] and row['store'] in settings['test_recipients']:
            address=settings['test_recipients'][row['store']]
        elif row['to']=='owner':
            address=user['email']
        else:
            address=next((u['email'] for u in self.repo.users() if u.get('role')==row['to']), '')
        address=email_address(address)
        if address.rsplit('@',1)[1].endswith(('.test','.invalid','.example')):
            raise ValueError('Configura un destinatario real para esta prueba.')
        return address

    def _mark_sent(self, key):
        with lock(self.repo.data/'locks/publish.lock'):
            current=read_outbox(self.repo.root/'records/outbox.md')
            selected=next((row for k,row in self.rows() if k==key),None)
            if selected and selected['status']=='queued':
                target=next(r for r in current.rows if r.line_number==selected.line_number)
                current.update(target,{'status':'sent'}).write()

    def dispatch(self):
        if self.stopping.is_set():return
        try:
            with lock(self.repo.data/'locks/mail.lock',blocking=False):
                settings=self.settings();ledger=self.receipts()
                for key,row in self.rows():
                    if row['status']!='queued' or row['store'] not in settings['enabled_stores']:
                        continue
                    receipt=ledger.get(key,{})
                    if receipt.get('status')=='sent':
                        self._mark_sent(key);continue
                    if receipt.get('status') in ('sending','unknown'):
                        if receipt.get('status')=='sending':
                            receipt.update(status='unknown',error='El envío se interrumpió: verifica la bandeja antes de reenviar.')
                            ledger[key]=receipt;write_json(self.repo.data/'mail-ledger.json',ledger)
                        continue
                    try:
                        with lock(self.repo.data/f"locks/agent-{row['store']}.lock",blocking=False):
                            self._send(key,row,settings,ledger)
                    except BlockingIOError:
                        continue
        except BlockingIOError:
            return

    def _send(self,key,row,settings,ledger):
        previous=ledger.get(key,{})
        try:
            config=SMTPConfig.from_environment()
            recipient=self._address(row,settings)
            reader=Reader(self.repo.root)
            if row['kind']=='plan-ready' and not reader.delivery(row['store']):
                raise ValueError('El plan aún no está aprobado y liberado para entrega.')
            if row['kind']=='question-from-caro':
                from backoffice.review import ReviewStore
                if not any(a['action']=='accept-questions' for a in ReviewStore(self.repo).actions(row['store'])):
                    raise ValueError('Caro aún no acepta estas preguntas.')
            destination=f"/office?role=caro&store={row['store']}" if row['to']=='caro' else (f"/workspace?role=owner&store={row['store']}" if row['to']=='owner' else '/office?role=nicolas')
            subject=row['subject']
            if self.repo.require(row['store'])['simulated']:
                subject=f"[Tienda simulada: {row['store']}] "+subject
            if is_demo_notice(row):
                subject=DEMO_PREFIX+' '+subject.replace(DEMO_PREFIX,'',1).strip()
            message=EmailMessage()
            message['From']=config.sender;message['To']=recipient;message['Subject']=subject
            attempt=previous.get('attempt',1)
            message['Message-ID']=f'<gochato.{key}.{attempt}@localhost>'
            message.set_content(row['body'].replace('<br>','\n')+'\n\nhttp://localhost:8000'+destination+'\n')
        except ValueError as error:
            ledger[key]={**previous,'status':'failed','error':str(error),'at':timestamp()}
            write_json(self.repo.data/'mail-ledger.json',ledger);return
        receipt={**previous,'status':'sending','to':recipient,'sender':config.sender,'at':timestamp(),'attempt':attempt,'message_id':message['Message-ID'],'error':''}
        ledger[key]=receipt;write_json(self.repo.data/'mail-ledger.json',ledger)
        try:
            refused=self.transport(config,message)
            if refused:raise smtplib.SMTPRecipientsRefused(refused)
        except (smtplib.SMTPResponseException,smtplib.SMTPRecipientsRefused) as error:
            receipt.update(status='failed',error=f'SMTP rechazó el envío ({type(error).__name__}); sigue en cola.')
        except Exception:
            # SMTP cannot prove non-delivery after a connection loss. Never retry it silently.
            receipt.update(status='unknown',error='No se pudo confirmar el envío. Verifica la bandeja antes de reenviar.')
        else:
            receipt.update(status='sent',sent_at=timestamp())
        write_json(self.repo.data/'mail-ledger.json',ledger)
        if receipt['status']=='sent':self._mark_sent(key)

    def resend(self,key,request_id):
        import re
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',request_id):
            raise ValueError('Identificador de reenvío inválido.')
        with lock(self.repo.data/'locks/mail.lock'):
            row=next((row for k,row in self.rows() if k==key),None)
            if not row or row['store'] not in self.settings()['enabled_stores']:
                raise ValueError('Correo no disponible.')
            ledger=self.receipts();receipt=ledger.get(key,{})
            if receipt.get('resend_id')==request_id:return
            history=receipt.get('history',[])+[{k:v for k,v in receipt.items() if k!='history'}]
            ledger[key]={'attempt':receipt.get('attempt',1)+1,'resend_id':request_id,'history':history,'status':'queued'}
            write_json(self.repo.data/'mail-ledger.json',ledger)
            with lock(self.repo.data/'locks/publish.lock'):
                table=read_outbox(self.repo.root/'records/outbox.md')
                target=next(r for r in table.rows if r.line_number==row.line_number)
                table.update(target,{'status':'queued'}).write()
        self.dispatch()

    def start(self):
        def sweep():
            while not self.stopping.is_set():
                try:self.dispatch()
                except Exception:pass  # individual errors remain in the ledger; preserve service availability
                self.stopping.wait(60)
        self.thread=threading.Thread(target=sweep,name='gochato-mailer',daemon=True);self.thread.start()

    def close(self):
        self.stopping.set()
        if self.thread:self.thread.join(timeout=25)
