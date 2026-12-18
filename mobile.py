import workday
import equipment
import hashlib
import json
import re
import secrets
import sqlite3
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import access
import inventory
import cleaner
import receipt
import invoices
import recognition
import purchasing
import transfers
import prices
import costs
import deadlines
import dashboard
import staff
import warehouse

ROOT = Path(__file__).parent
ORIGIN = 'https://klinerbot.ru'


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS mobile_keys (hash TEXT PRIMARY KEY,uid INTEGER,kind TEXT,expires INTEGER)')


def issue(db,uid,kind,seconds):
    token = secrets.token_hex(8).upper() if kind=='desktop' else secrets.token_urlsafe(32)
    db.execute('DELETE FROM mobile_keys WHERE expires<=?',(time.time(),))
    db.execute('INSERT INTO mobile_keys VALUES(?,?,?,?)',(digest(token),uid,kind,time.time()+seconds))
    return token


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def permitted(db,uid):
    names={n for r,n in access.scopes(db,uid) if r in ('Менеджер','Руководитель')}
    return [(i,n) for i,n in db.execute('SELECT id,name FROM objects ORDER BY name') if n in names]


def asset_site(db,uid,asset):
    row=db.execute('SELECT site FROM equipment WHERE id=?',(asset,)).fetchone()
    if not row or row[0] not in dict(permitted(db,uid)):
        raise PermissionError()
    return row[0]


def items(db,session):
    rows=db.execute("""SELECT l.id,l.item,l.expected,l.actual,coalesce(c.unit,''),coalesce(c.category,'Уточнить категорию'),coalesce(v.name,''),c.id,t.site
        FROM counted l JOIN counts t ON t.id=l.session LEFT JOIN catalog c ON c.official_name=l.item
        LEFT JOIN item_supplier v ON v.item=c.id WHERE l.session=? ORDER BY l.item""",(session,)).fetchall()
    return [(*r[:8],equipment.cards(db,r[8],r[7]) if r[5]=='Оборудование' else []) for r in rows]


def operate(db,uid,action,p):
    if action.startswith('clean-'):
        return cleaner.handle(db,uid,action,p)
    if action=='work-role':
        return workday.allowed(db,uid)
    if action.startswith('work-'):
        return workday.handle(db,uid,p)
    if workday.allowed(db,uid)==workday.ROLE:
        if action=='sites':
            return [r[:2] for r in workday.sites(db,uid)]
        if action=='owner-capability':
            return False
        if action=='desktop-code':
            db.execute("DELETE FROM mobile_keys WHERE uid=? AND kind='desktop'",(uid,))
            return issue(db,uid,'desktop',300)
        raise PermissionError()
    sites=permitted(db,uid)
    if not sites:
        raise PermissionError()
    if action in ('store-view','move-sites','move-info','move-post'):
        central=db.execute('SELECT o.id,o.name FROM central_store s JOIN objects o ON o.id=s.site').fetchone()
        if central and central not in sites:sites=[*sites,central]
    if action=='sites':
        return sites
    if action=='visit-ids':
        return [r[0] for r in workday.sites(db,uid)]
    if action=='locate-asset':
        return asset_site(db,uid,int(p['asset']))
    if action=='dashboard':
        return dashboard.overview(db,uid,sites)
    if action in ('staff-list','staff-create','staff-confirm'):
        return staff.cabinet(db,uid,sites,p)
    if action in ('deadlines-view','deadlines-save'):
        return deadlines.form(db,sites,p)
    if action in ('store-view','store-assign'):
        return warehouse.overview(db,uid,sites,action,p)
    if action=='owner-capability':
        return bool(db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone())
    if action in ('cost-view','cost-add','cost-plan'):
        return costs.report(db,uid,action,p)
    if action=='owner-prices':
        return prices.report(db,uid,p['period'])
    if action in ('move-sites','move-info','move-post'):
        return transfers.handle(db,uid,sites,action,p)
    if action in ('purchase-list','purchase-approve','purchase-extra','supplier-set'):
        return purchasing.handle(db,uid,sites,action,p)
    if action=='invoice-upload':
        return invoices.upload(db,uid,p)
    if action in ('receipt','receipt-save','receipt-notes','receipt-terms'):
        result=receipt.handle(db,uid,action,p)
        if action=='receipt-notes':
            result['vendors']=[name for name,_ in workday.vendors(db)]
        return result
    if action=='invoices':
        owner=db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone()
        return db.execute("""SELECT id,filename,note,datetime(received,'+3 hours'),
          CASE WHEN EXISTS(SELECT 1 FROM receipt_draft WHERE invoice=i.id)
            THEN CASE WHEN EXISTS(SELECT 1 FROM receipt_draft WHERE invoice=i.id AND ordered>coalesce(warehouse,0)+coalesce(car,0)+0.00001)
              THEN 'К приёмке' ELSE 'Принято' END
            ELSE coalesce(r.status,'Ожидает разбора') END
          FROM invoice_inbox i LEFT JOIN recognition r ON r.invoice=i.id
          WHERE uploader=? OR ? ORDER BY id DESC LIMIT 100""",(uid,bool(owner))).fetchall()
    if action=='desktop-code':
        db.execute("DELETE FROM mobile_keys WHERE uid=? AND kind='desktop'",(uid,))
        return issue(db,uid,'desktop',300)
    site=int(p['site'])
    if site not in dict(sites):
        raise PermissionError()
    if action in ('equipment-history','repair-save','equipment-past-save'):
        if action=='equipment-past-save' and int(p['previousSite']) not in dict(sites):raise PermissionError()
        if action!='equipment-history':db.execute('BEGIN IMMEDIATE')
        history=equipment.history(db,site,p)
        history['visits']=db.execute("""SELECT r.request,w.started,coalesce(a.name,'Сотрудник')
            FROM work_link l JOIN equipment_repair r ON r.id=l.ref
            JOIN work_log w ON w.id=l.entry LEFT JOIN access_requests a ON a.user_id=w.actor
            WHERE l.kind='Р' AND r.asset=? AND w.site=? ORDER BY w.started""",(p['asset'],site)).fetchall()
        return history
    if action in ('equipment-view','equipment-save'):
        if action=='equipment-save':
            db.execute('BEGIN IMMEDIATE')
        stock=db.execute("""SELECT c.id,c.official_name,coalesce(s.quantity,0),c.unit,c.category,coalesce(v.name,'')
            FROM catalog c LEFT JOIN current_stock s ON s.item=c.official_name AND s.site=?
            LEFT JOIN item_supplier v ON v.item=c.id WHERE c.category='Оборудование' AND
            (s.quantity>0 OR EXISTS(SELECT 1 FROM equipment e WHERE e.site=? AND e.item=c.id)) ORDER BY c.official_name""",(dict(sites)[site],site)).fetchall()
        if action=='equipment-save':
            item=int(p['item'])
            if item not in {r[0] for r in stock}:raise PermissionError()
            equipment.edit(db,site,item,p,next(r[2] for r in stock if r[0]==item))
        return [(None,name,q,None,unit,group,vendor,item,equipment.cards(db,site,item)) for item,name,q,unit,group,vendor in stock]
    if action=='item-options':
        return db.execute("""SELECT c.id,c.official_name,c.short_name,c.category,c.unit,coalesce(s.name,'')
            FROM catalog c LEFT JOIN item_supplier s ON s.item=c.id ORDER BY c.official_name""").fetchall()
    if action=='open':
        inventory.view(db,uid,sites,'countstart',site,0)
        sid=db.execute('SELECT id FROM counts WHERE site=? AND closed_at IS NULL',(site,)).fetchone()[0]
        return {'session':sid,'items':items(db,sid)}
    sid=int(p['session'])
    db.execute('BEGIN IMMEDIATE')
    if not db.execute('SELECT 1 FROM counts WHERE id=? AND site=? AND closed_at IS NULL',(sid,site)).fetchone():
        raise ValueError('Пересчёт уже закрыт. Откройте объект заново.')
    if action=='item-edit':
        row=db.execute('SELECT c.id,coalesce(l.actual,l.expected) FROM counted l JOIN catalog c ON c.official_name=l.item WHERE l.session=? AND l.id=?',(sid,int(p['line']))).fetchone()
        if not row:raise ValueError('Откройте позицию заново.')
        equipment.edit(db,site,row[0],p,row[1])
        return items(db,sid)
    if action=='item-add':
        qty=str(p['quantity']).strip().replace(',','.')
        if not re.fullmatch(r'\d{1,8}(?:\.\d{1,3})?',qty):
            raise ValueError('Укажите фактическое количество, до трёх знаков после запятой.')
        def field(key,limit):
            value=p[key].strip()
            if not value or len(value)>limit or any(ord(ch)<32 for ch in value):
                raise ValueError('Проверьте поля карточки.')
            return value
        official=field('official',240)
        matches=[(i,n) for i,n in db.execute('SELECT id,official_name FROM catalog') if n.casefold()==official.casefold()]
        if matches:
            item,official=next(((i,n) for i,n in matches if n==official),matches[0])
            if p.get('existing')!=item:
                raise ValueError('Такая позиция уже есть. Выберите её из справочника.')
        else:
            if p.get('existing'):raise ValueError('Обновите справочник.')
            item=db.execute('INSERT INTO catalog(official_name,short_name,category,unit) VALUES(?,?,?,?)',
                            (official,field('short',160),equipment.category(field('category',120),official),field('unit',24))).lastrowid
        if db.execute('SELECT 1 FROM counted WHERE session=? AND item=?',(sid,official)).fetchone():
            raise ValueError('Позиция уже в списке объекта. Внесите количество в её строке.')
        supplier=p.get('supplier','').strip()
        if supplier:
            field('supplier',120)
            db.execute("INSERT INTO item_supplier VALUES(?,?) ON CONFLICT(item) DO UPDATE SET name=excluded.name WHERE item_supplier.name=''",(item,supplier))
        obj=dict(sites)[site]
        db.execute('INSERT OR IGNORE INTO opening_stock(site,item,quantity,reserved,available) VALUES(?,?,0,0,0)',(obj,official))
        expected=db.execute('SELECT quantity FROM current_stock WHERE site=? AND item=?',(obj,official)).fetchone()[0]
        db.execute('INSERT INTO counted(session,item,expected,actual,actor) VALUES(?,?,?,?,?)',(sid,official,expected,float(qty),uid))
        return items(db,sid)
    if action=='save':
        raw=str(p['value']).replace(',','.')
        if raw and not re.fullmatch(r'\d{1,8}(?:\.\d{1,3})?',raw):
            raise ValueError('Введите количество от 0, до трёх знаков после запятой.')
        updated=db.execute('UPDATE counted SET actual=?,actor=? WHERE session=? AND id=? AND actual IS ?',
                           (float(raw) if raw else None,uid,sid,int(p['line']),p['previous']))
        if not updated.rowcount:
            raise ValueError('Строка изменилась. Откройте объект заново.')
        return {}
    if action=='post':
        rows=items(db,sid)
        if [[r[0],r[3]] for r in rows]!=p['snapshot'] or not any(r[3] is not None for r in rows):
            raise ValueError('Данные изменились. Откройте объект и сверьте остатки ещё раз.')
        db.execute('UPDATE counts SET closed_by=?,closed_at=CURRENT_TIMESTAMP WHERE id=?',(uid,sid))
        return {}
    raise ValueError('Неизвестная операция')


class Handler(BaseHTTPRequestHandler):
    def reply(self,status,data,mime='application/json',cookie=None):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        if cookie:
            self.send_header('Set-Cookie',cookie)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path=='/tmc/?resource=workday':
            return self.reply(200,(ROOT/'workday.js').read_bytes(),'application/javascript')
        if self.path=='/tmc/?resource=qr-generator':
            return self.reply(200,(ROOT/'qr-generator.js').read_bytes(),'application/javascript')
        if self.path.split('?')[0] not in ('/tmc/','/tmc/cleaner'):
            return self.send_error(404)
        self.reply(200,(ROOT/('cleaner.html' if self.path.startswith('/tmc/cleaner') else 'mobile.html')).read_bytes(),'text/html')

    def do_POST(self):
        if self.headers.get('Origin')!=ORIGIN or self.path!='/tmc/api':
            return self.send_error(403)
        db=sqlite3.connect(ROOT/'inventory.sqlite3')
        try:
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<=800000:
                raise ValueError('Размер запроса')
            p=json.loads(self.rfile.read(size))
            login=p['action'] in ('login','login-code')
            cookies=SimpleCookie(self.headers.get('Cookie',''))
            token=p['token'] if login else cookies['tmc_session'].value if 'tmc_session' in cookies else ''
            cookie=None
            with db:
                if login:
                    db.execute('BEGIN IMMEDIATE')
                kind='desktop' if p['action']=='login-code' else 'invite' if login else 'session'
                row=db.execute('SELECT uid FROM mobile_keys WHERE hash=? AND kind=? AND expires>?',(digest(token),kind,time.time())).fetchone()
                if not row:
                    raise PermissionError()
                if login:
                    db.execute('DELETE FROM mobile_keys WHERE hash=?',(digest(token),))
                    lifetime=30*86400 if p.get('remember') is True else 8*3600
                    value=issue(db,row[0],'session',lifetime)
                    cookie=f'tmc_session={value}; Path=/tmc/; Secure; HttpOnly; SameSite=Lax; Max-Age={lifetime}'
                action=('clean-read' if p.get('screen')=='cleaner' else 'sites') if login else p['action']
                if action=='remember-device':
                    operate(db,row[0],'sites',p)
                    lifetime=30*86400
                    db.execute('UPDATE mobile_keys SET expires=? WHERE hash=? AND kind=?',(time.time()+lifetime,digest(token),'session'))
                    cookie=f'tmc_session={token}; Path=/tmc/; Secure; HttpOnly; SameSite=Lax; Max-Age={lifetime}'
                    result=True
                else:
                    result=operate(db,row[0],action,p)
            self.reply(200,json.dumps(result).encode(),cookie=cookie)
        except PermissionError:
            self.reply(403,json.dumps('Откройте новую ссылку через главное меню бота MAX.').encode())
        except (ValueError,TypeError,KeyError) as err:
            self.reply(400,json.dumps(str(err)).encode())
        finally:
            db.close()


if __name__=='__main__':
    with sqlite3.connect(ROOT/'inventory.sqlite3') as db:
        init(db)
        workday.init(db)
        receipt.init(db)
        invoices.init(db)
        recognition.init(db)
        transfers.init(db)
        prices.init(db)
        costs.init(db)
        deadlines.init(db)
        staff.init(db)
        warehouse.init(db)
        purchasing.init(db)
        equipment.init(db)
    ThreadingHTTPServer(('127.0.0.1',8186),Handler).serve_forever()
