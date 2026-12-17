import json
import re
from datetime import date
from decimal import Decimal


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS receipt_operation(actor INTEGER,request TEXT,payload TEXT NOT NULL, PRIMARY KEY(actor,request))')
    db.execute('CREATE TABLE IF NOT EXISTS receipt_vehicle(actor INTEGER,holder TEXT,site INTEGER UNIQUE, PRIMARY KEY(actor,holder))')

    db.execute('''CREATE TABLE IF NOT EXISTS receipt_draft(
      invoice INTEGER,line INTEGER,name TEXT,ordered INTEGER,total_kopecks INTEGER,
      warehouse INTEGER,car INTEGER,car_holder TEXT,PRIMARY KEY(invoice,line))''')


def vehicle(db,uid,holder):
    key=holder.casefold()
    known=db.execute('SELECT o.name,o.id FROM receipt_vehicle v JOIN objects o ON o.id=v.site WHERE v.actor=? AND v.holder=?',(uid,key)).fetchone()
    if known:return known
    base=f'Машина · {holder}'
    name=base
    suffix=1
    while db.execute('SELECT 1 FROM objects WHERE name=?',(name,)).fetchone():
        suffix+=1
        name=f'{base} ({suffix})'
    site=db.execute('INSERT INTO objects(name) VALUES(?)',(name,)).lastrowid
    db.execute('INSERT INTO receipt_vehicle VALUES(?,?,?)',(uid,key,site))
    return name,site


def accessible_vehicles(db,uid,sites):
    return [*sites,*[(i,n) for i,n in db.execute('SELECT o.id,o.name FROM receipt_vehicle v JOIN objects o ON o.id=v.site WHERE v.actor=?',(uid,)) if i not in dict(sites)]]


def receive_stock(db,place,item,quantity,uid,key):
    name,site=place
    db.execute("INSERT INTO transfers(src,dst,item,qty,actor,request) VALUES('',?,?,?,?,?)",(name,item,quantity,uid,key))
    db.execute("""INSERT INTO counted(session,item,expected)
        SELECT c.id,s.item,s.quantity FROM current_stock s JOIN counts c ON c.site=? AND c.closed_at IS NULL
        WHERE s.site=? AND s.item=? ON CONFLICT(session,item) DO UPDATE SET expected=excluded.expected,actual=NULL,actor=NULL""",(site,name,item))


def handle(db,uid,action,p):
    inv=int(p['invoice'])
    if not db.execute('SELECT 1 FROM invoice_inbox WHERE id=? AND (uploader=? OR EXISTS(SELECT 1 FROM owner WHERE uid=?))',(inv,uid,uid)).fetchone():
        raise PermissionError()
    if action=='receipt-terms':
        supplier=p['supplier'].strip()
        if not 1<=len(supplier)<=120:raise ValueError('Укажите поставщика документа.')
        day=date.fromisoformat(p['day']).isoformat()
        db.execute('INSERT INTO invoice_terms VALUES(?,?,?) ON CONFLICT(invoice) DO UPDATE SET supplier=excluded.supplier,document_date=excluded.document_date',(inv,supplier,day))
        return {}
    if action=='receipt-notes':
        return dict(terms=db.execute('SELECT supplier,document_date FROM invoice_terms WHERE invoice=?',(inv,)).fetchone(),catalog=db.execute('SELECT id,official_name FROM catalog ORDER BY official_name').fetchall(),central=next((r[0] for r in db.execute('SELECT name FROM objects JOIN central_store ON objects.id=central_store.site')),None),text=db.execute('SELECT extracted,status FROM recognition WHERE invoice=?',(inv,)).fetchone(),
                    voice=db.execute('SELECT transcript FROM voice_notes WHERE uid=? ORDER BY id DESC LIMIT 5',(uid,)).fetchall())
    if action=='receipt-save':
        with db:
            db.execute('BEGIN IMMEDIATE')
            key=p.get('request','')
            if not re.fullmatch(r'[A-Za-z0-9-]{16,80}',key):raise ValueError('Обновите страницу для приёмки.')
            payload=json.dumps([inv,p['changes'],p.get('items',{})],sort_keys=True,ensure_ascii=False)
            old=db.execute('SELECT payload FROM receipt_operation WHERE actor=? AND request=?',(uid,key)).fetchone()
            if old and old[0]!=payload:raise ValueError('Операция уже выполнена с другими количествами.')
            if not old:db.execute('INSERT INTO receipt_operation VALUES(?,?,?)',(uid,key,payload))
            for line,wh,car,holder in ([] if old else p['changes']):
                if any(type(x) not in (int,float) or not 0<=x<1e10 for x in (wh,car)) or (car and not holder.strip()):
                    raise ValueError('Проверьте количество и имя менеджера.')
                total=Decimal(str(wh))+Decimal(str(car))
                if total<=0 or any(Decimal(str(q))!=Decimal(str(q)).quantize(Decimal('0.001')) for q in (wh,car)):
                    raise ValueError('Укажите принятое количество больше нуля, до трёх знаков после запятой.')
                holder=holder.strip()
                if len(holder)>100:raise ValueError('Сократите имя ответственного.')
                prior=db.execute('SELECT ordered,warehouse,car,car_holder FROM receipt_draft WHERE invoice=? AND line=?',(inv,line)).fetchone()
                if not prior:raise ValueError('Строка не найдена.')
                ordered,old_wh,old_car,old_holder=prior
                wh_sum=Decimal(str(old_wh or 0))+Decimal(str(wh))
                car_sum=Decimal(str(old_car or 0))+Decimal(str(car))
                if wh_sum+car_sum>Decimal(str(ordered)):raise ValueError('Количество превышает непринятый остаток по счёту.')
                item=db.execute('SELECT official_name FROM catalog WHERE id=?',(p.get('items',{}).get(str(line)),)).fetchone()
                if not item:raise ValueError('Выберите позицию складского справочника.')
                if wh:
                    central=db.execute('SELECT o.name,o.id FROM central_store s JOIN objects o ON o.id=s.site').fetchone()
                    if not central:raise ValueError('Сначала назначьте центральный склад.')
                    receive_stock(db,central,item[0],wh,uid,f'receipt:{key}:{line}:office')
                if car:receive_stock(db,vehicle(db,uid,holder),item[0],car,uid,f'receipt:{key}:{line}:car')
                display=old_holder or holder
                if old_car and car and old_holder.casefold()!=holder.casefold():display='Несколько машин'
                db.execute('UPDATE receipt_draft SET warehouse=?,car=?,car_holder=? WHERE invoice=? AND line=?',(float(wh_sum),float(car_sum),display,inv,line))
    return db.execute('SELECT line,name,ordered,total_kopecks,warehouse,car,car_holder FROM receipt_draft WHERE invoice=? ORDER BY line',(inv,)).fetchall()
