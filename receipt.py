import json
import equipment
import re
from datetime import date
from decimal import Decimal


def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS supplier_alias(
        supplier TEXT, label TEXT, item INTEGER NOT NULL, PRIMARY KEY(supplier,label))''')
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


def normalize(value):
    return ' '.join(value.casefold().replace('ё','е').split())


def describe(label):
    match=re.fullmatch(r'(.+?)\s+\[([^\]]+)\]',label)
    name,unit=match.groups() if match else (label,'')
    return name,unit,equipment.category('',name)


def save_terms(db,inv,p):
    supplier=p['supplier'].strip()
    if not 1<=len(supplier)<=120:
        raise ValueError('Укажите поставщика документа.')
    day=date.fromisoformat(p['day']).isoformat()
    db.execute('INSERT INTO invoice_terms VALUES(?,?,?) ON CONFLICT(invoice) DO UPDATE SET supplier=excluded.supplier,document_date=excluded.document_date',(inv,supplier,day))


def resolve_item(db,p,line,label,supplier):
    choice=p.get('items',{}).get(str(line))
    if isinstance(choice,dict):
        name,unit,_=describe(label)
        group=choice['group']
        unit=choice['unit'].strip()
        short=choice['short'].strip()
        if group not in equipment.GROUPS[:-1] or not 0<len(unit)<=24 or not 0<len(short)<=160:
            raise ValueError(f'Строка {line}. Проверьте группу, единицу и короткое название.')
        db.execute('INSERT OR IGNORE INTO catalog(official_name,short_name,category,unit) VALUES(?,?,?,?)',(name,short,group,unit))
        existing=db.execute('SELECT id,category,unit FROM catalog WHERE official_name=?',(name,)).fetchone()
        if not existing or existing[1:]!=(group,unit):
            raise ValueError(f'Строка {line}. Выберите существующую карточку и проверьте единицы.')
        choice=existing[0]
        if supplier:
            db.execute('INSERT OR IGNORE INTO item_supplier VALUES(?,?)',(choice,supplier))
    item=db.execute('SELECT official_name FROM catalog WHERE id=?',(choice,)).fetchone()
    if not item:
        raise ValueError(f'Строка {line}. Выберите позицию справочника.')
    if supplier:
        db.execute('INSERT OR REPLACE INTO supplier_alias VALUES(?,?,?)',(normalize(supplier),normalize(label),choice))
    return item


def handle(db,uid,action,p):
    inv=int(p['invoice'])
    if not db.execute('SELECT 1 FROM invoice_inbox WHERE id=? AND (uploader=? OR EXISTS(SELECT 1 FROM owner WHERE uid=?))',(inv,uid,uid)).fetchone():
        raise PermissionError()
    if action=='receipt-terms':
        save_terms(db,inv,p)
        return {}
    if action=='receipt-notes':
        labels=db.execute('SELECT line,name FROM receipt_draft WHERE invoice=?',(inv,)).fetchall()
        return dict(hints={line:describe(label) for line,label in labels},
                    aliases=db.execute('SELECT supplier,label,item FROM supplier_alias').fetchall(),
                    terms=db.execute('SELECT supplier,document_date FROM invoice_terms WHERE invoice=?',(inv,)).fetchone(),catalog=db.execute('SELECT id,official_name,category,unit FROM catalog ORDER BY official_name').fetchall(),central=next((r[0] for r in db.execute('SELECT name FROM objects JOIN central_store ON objects.id=central_store.site')),None),text=db.execute('SELECT extracted,status FROM recognition WHERE invoice=?',(inv,)).fetchone(),
                    voice=db.execute('SELECT transcript FROM voice_notes WHERE uid=? ORDER BY id DESC LIMIT 5',(uid,)).fetchall())
    if action=='receipt-save':
        with db:
            db.execute('BEGIN IMMEDIATE')
            key=p.get('request','')
            if not re.fullmatch(r'[A-Za-z0-9-]{16,80}',key):raise ValueError('Обновите страницу для приёмки.')
            fields=[inv,p['changes'],p.get('items',{})]
            if 'terms' in p:
                fields.append(p['terms'])
            payload=json.dumps(fields,sort_keys=True,ensure_ascii=False)
            old=db.execute('SELECT payload FROM receipt_operation WHERE actor=? AND request=?',(uid,key)).fetchone()
            if old and old[0]!=payload:raise ValueError('Операция уже выполнена с другими количествами.')
            if not old:db.execute('INSERT INTO receipt_operation VALUES(?,?,?)',(uid,key,payload))
            if not old and 'terms' in p:
                save_terms(db,inv,p['terms'])
            terms=db.execute('SELECT supplier FROM invoice_terms WHERE invoice=?',(inv,)).fetchone()
            if not old and p.get('whole'):
                pending={line:round(q,3) for line,q in db.execute('SELECT line,ordered-coalesce(warehouse,0)-coalesce(car,0) FROM receipt_draft WHERE invoice=?',(inv,)) if q>0.00001}
                if not pending or len(pending)!=len(p['changes']) or any(pending.get(i)!=round(w+c,3) for i,w,c,_ in p['changes']):
                    raise ValueError('Сверьте остаток каждой строки или обновите документ.')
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
                label=db.execute('SELECT name FROM receipt_draft WHERE invoice=? AND line=?',(inv,line)).fetchone()[0]
                item=resolve_item(db,p,line,label,terms[0] if terms else '')
                if wh:
                    central=db.execute('SELECT o.name,o.id FROM central_store s JOIN objects o ON o.id=s.site').fetchone()
                    if not central:raise ValueError('Сначала назначьте центральный склад.')
                    receive_stock(db,central,item[0],wh,uid,f'receipt:{key}:{line}:office')
                if car:receive_stock(db,vehicle(db,uid,holder),item[0],car,uid,f'receipt:{key}:{line}:car')
                display=old_holder or holder
                if old_car and car and old_holder.casefold()!=holder.casefold():display='Несколько машин'
                db.execute('UPDATE receipt_draft SET warehouse=?,car=?,car_holder=? WHERE invoice=? AND line=?',(float(wh_sum),float(car_sum),display,inv,line))
    return db.execute('SELECT line,name,ordered,total_kopecks,warehouse,car,car_holder FROM receipt_draft WHERE invoice=? ORDER BY line',(inv,)).fetchall()
