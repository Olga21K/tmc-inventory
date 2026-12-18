"""Первичная регистрация сотрудников в личном диалоге MAX."""
import work_chat
import workday
import re
import mobile
import manager_help
import http.client
import json
import sqlite3
import time
import access
import staff
import invoices
import recognition
import monthly
import inventory
import secrets
from urllib.request import Request, urlopen
from menu import screen
from pathlib import Path
from urllib.parse import urlencode

from contextlib import closing


# Public MAX account explicitly assigned to this inventory application.
TMC_BOT_ID = 592127883
verified_token = None


def api(method, route, payload=None):
    global verified_token
    token = (Path.home() / '.config/tmc-inventory/max.token').read_text().strip()
    if token != verified_token:
        identity = max_request(token,'GET','/me')
        if identity.get('user_id') != TMC_BOT_ID or identity.get('is_bot') is not True:
            raise RuntimeError('MAX: подключён другой бот. Обработка ТМЦ остановлена.')
        verified_token = token
    return max_request(token,method,route,payload)


def max_request(token,method,route,payload=None):
    with closing(http.client.HTTPSConnection('platform-api2.max.ru', timeout=45)) as conn:
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request(method, route, body, {'Authorization': token, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f'MAX HTTP {response.status}')
        return json.load(response)


def handle(event, db):
    message = event.get('message', {})
    if event['update_type'] == 'message_callback':
        cb = event['callback']
        if message.get('recipient',{}).get('chat_type') != 'dialog':
            return
        uid = int(cb['user']['user_id'])
        with db:
            db.execute('DELETE FROM quantity_prompt WHERE uid=?',(uid,))
            db.execute('DELETE FROM count_input WHERE uid=?',(uid,))
            db.execute('DELETE FROM count_page_input WHERE uid=?',(uid,))
        with db:db.execute('DELETE FROM guide_prompt WHERE uid=?',(uid,))
        body = screen(db,uid,cb.get('payload',''))
        if cb.get('payload') == 'excel' and db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
            from report import build
            upload = api('POST','/uploads?type=file')
            boundary = secrets.token_hex(16)
            data = (f'--{boundary}\r\nContent-Disposition: form-data; name="data"; filename="TMC-report.xlsx"\r\n'
                    'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n').encode()
            request = Request(upload['url'],data=data+build(db)+f'\r\n--{boundary}--\r\n'.encode(),
                              headers={'Content-Type':'multipart/form-data; boundary='+boundary})
            with urlopen(request,timeout=30) as response:
                uploaded = json.load(response)
            token = uploaded.get('token') or upload.get('token')
            if not token:
                raise RuntimeError('MAX upload token missing')
            for delay in (1,2,4,8):
                time.sleep(delay)
                try:
                    api('POST','/messages?'+urlencode({'user_id':uid}),{'text':'Отчёт руководителя · Excel','attachments':[{'type':'file','payload':{'token':token}}]})
                    break
                except RuntimeError:
                    if delay==8:
                        raise
            body = screen(db,uid,'report')
        try:
            api('POST','/answers?' + urlencode({'callback_id':cb['callback_id']}),{'message':body})
        except RuntimeError as err:
            if str(err) not in ('MAX HTTP 400','MAX HTTP 404','MAX HTTP 410'):
                raise
        return
    if event['update_type'] == 'bot_started':
        user = event['user']
    elif event['update_type'] == 'message_created' and message['recipient']['chat_type'] == 'dialog':
        user = message['sender']
    else:
        return
    if user.get('is_bot'):
        return
    uid = int(user['user_id'])
    text = (message.get('body', {}).get('text') or '').strip().lower()
    payload=event.get('payload') if event['update_type']=='bot_started' else text.removeprefix('/start ') if text.startswith('/start ') else ''
    match=re.fullmatch(r'asset_([1-9][0-9]{0,17})',payload or '')
    if match:
        asset=int(match[1])
        try:
            mobile.asset_site(db,uid,asset)
        except PermissionError:
            body={'text':'Карточка недоступна. Проверьте, что вы подключены как менеджер нужного объекта.'}
        else:
            with db:
                mobile.init(db)
                token=mobile.issue(db,uid,'invite',900)
            button={'type':'link','text':'Открыть карточку','url':f'{mobile.ORIGIN}/tmc/?asset={asset}#{token}'}
            body={'text':'Оборудование · ЧистоДел','attachments':[{'type':'inline_keyboard','payload':{'buttons':[[button]]}}]}
        api('POST','/messages?'+urlencode({'user_id':uid}),body)
        return
    if text.startswith('/код '):
        reply=staff.redeem(db,uid,user.get('name') or user.get('first_name') or 'Сотрудник',text[5:].strip())
    elif text.startswith('/activate '):
        ok = access.activate(db,uid,text.split(maxsplit=1)[1])
        reply = 'Доступ руководителя подтверждён. Напишите «Объекты».' if ok else 'Код не подошёл или истёк.'
    elif rights := access.scopes(db,uid):
        if text and text not in ('меню','/start','объекты','отчёты') and work_chat.waiting(db,uid):
            answer=work_chat.screen(db,uid,text=message['body']['text'])
            api('POST','/messages?'+urlencode({'user_id':uid}),answer)
            return
        if rights[0][0]==workday.ROLE:
            api('POST','/messages?'+urlencode({'user_id':uid}),screen(db,uid,'work'))
            return
        body=message.get('body') or {}
        audio=next((a for a in body.get('attachments') or [] if a.get('type')=='audio'),None)
        if audio and rights[0][0] in ('Менеджер','Руководитель'):
            try:
                transcript=recognition.voice(invoices.fetch(audio.get('payload',{}).get('url','')))
                if not transcript: raise ValueError()
                if manager_help.waiting(db,uid) or manager_help.question(transcript):
                    response=manager_help.answer(db,uid,transcript)
                    api('POST','/messages?'+urlencode({'user_id':uid}),response)
                    return
                with db: db.execute('INSERT INTO voice_notes(uid,transcript) VALUES(?,?)',(uid,transcript))
                reply='Распознано: '+transcript+'\nГолосовой черновик доступен в разделе «Счета и приёмка». Выберите строку документа и проверьте распределение.'
            except Exception:
                reply='Не удалось разобрать запись. Отправьте короткое голосовое сообщение ещё раз.'
            api('POST','/messages?'+urlencode({'user_id':uid}),{'text':reply})
            return
        docs=[a for a in body.get('attachments') or [] if a.get('type') in ('file','image')]
        if docs and rights[0][0] in ('Менеджер','Руководитель'):
            reply=invoices.receive(db,uid,docs,body.get('text') or '')
            api('POST','/messages?'+urlencode({'user_id':uid}),{'text':reply})
            return
        if rights[0][0] in ('Менеджер','Руководитель'):
            if text in ('меню','/start','объекты','отчёты'):
                with db:db.execute('DELETE FROM guide_prompt WHERE uid=?',(uid,))
            elif text in ('помощь','/help','справка'):
                api('POST','/messages?'+urlencode({'user_id':uid}),manager_help.screen(db,uid,'guide'))
                return
            elif text and (manager_help.waiting(db,uid) or manager_help.question(text)):
                api('POST','/messages?'+urlencode({'user_id':uid}),manager_help.answer(db,uid,text))
                return
        route = {'объекты':'sites:0','отчёты':'report'}.get(text,'home')
        if text in ('меню','/start','объекты','отчёты'):
            with db:
                db.execute('DELETE FROM quantity_prompt WHERE uid=?',(uid,))
                db.execute('DELETE FROM count_input WHERE uid=?',(uid,))
                db.execute('DELETE FROM count_page_input WHERE uid=?',(uid,))
        else:
            route = inventory.enter(db,uid,text,rights) or monthly.quantity(db,uid,text,rights) or route
        api('POST','/messages?' + urlencode({'user_id':uid}),screen(db,uid,route))
        return
    elif text in ('доступ', '/access'):
        with db:
            db.execute('INSERT OR IGNORE INTO access_requests VALUES(?,?)',(uid,user.get('name') or user.get('first_name') or 'Сотрудник'))
        reply = 'Запрос зарегистрирован. Руководитель увидит его в кабинете учёта ТМЦ.'
    else:
        reply = 'Учёт ТМЦ · ЧистоДел. Чтобы запросить доступ к своему объекту, напишите «Доступ».'
    api('POST', '/messages?' + urlencode({'user_id': uid}), {'text': reply})


def deliver_requests(db,send):
    rows=db.execute("""SELECT n.site,n.month,n.uid,o.name,coalesce(a.name,cast(c.author as text))
        FROM request_notices n JOIN cleaner_sent c ON c.site=n.site AND c.month=n.month
        JOIN objects o ON o.id=n.site LEFT JOIN access_requests a ON a.user_id=c.author
        WHERE n.retry<=? ORDER BY n.retry LIMIT 25""",(time.time(),)).fetchall()
    for site,month,uid,obj,author in rows:
        key=(site,month,uid)
        if db.execute("SELECT 1 FROM grants WHERE site=? AND uid=? AND role='Менеджер'",(site,uid)).fetchone():
            try:
                send(uid,f'{author} отправил(а) заявку на материалы. Объект: {obj}. Месяц: {month}. Откройте кабинет менеджера → «Главная» → «Заявки клинеров к проверке».')
            except (OSError,RuntimeError,http.client.HTTPException):
                with db:db.execute('UPDATE request_notices SET retry=? WHERE site=? AND month=? AND uid=?',(time.time()+60,*key))
                continue
        with db:db.execute('DELETE FROM request_notices WHERE site=? AND month=? AND uid=?',key)


def main():
    db = sqlite3.connect(Path(__file__).with_name('inventory.sqlite3'))
    access.init(db)
    staff.init(db)
    workday.init(db)
    work_chat.init(db)
    manager_help.init(db)
    invoices.init(db)
    recognition.init(db)
    monthly.init(db)
    inventory.init(db)
    db.execute('CREATE TABLE IF NOT EXISTS access_requests(user_id INTEGER PRIMARY KEY,name TEXT NOT NULL)')
    staff.finish_pending(db)
    db.execute('CREATE TABLE IF NOT EXISTS max_cursor(id INTEGER PRIMARY KEY,marker INTEGER)')
    while True:
        try:
            workday.remind(db,lambda uid,text:api('POST',f'/messages?user_id={uid}',{'text':text}))
            deliver_requests(db,lambda uid,text:api('POST',f'/messages?user_id={uid}',{'text':text}))
            marker = db.execute('SELECT marker FROM max_cursor WHERE id=1').fetchone()
            params = {'timeout': 20}
            if marker:
                params['marker'] = marker[0]
            result = api('GET', '/updates?' + urlencode(params))
            for event in result['updates']:
                handle(event, db)
            if result.get('marker') is not None:
                with db:
                    db.execute('INSERT OR REPLACE INTO max_cursor VALUES(1,?)',(result['marker'],))
            print('MAX poll OK', flush=True)
        except (OSError, RuntimeError, http.client.HTTPException) as exc:
            print(type(exc).__name__, str(exc), flush=True)
            time.sleep(5)


if __name__ == '__main__':
    main()
