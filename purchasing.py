import equipment
import hashlib
import json
import re
from decimal import Decimal


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS item_supplier(item INTEGER PRIMARY KEY,name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS purchase_extra(period TEXT,site INTEGER,item INTEGER,qty TEXT,PRIMARY KEY(period,site,item));
    CREATE TABLE IF NOT EXISTS purchase_batches(id INTEGER PRIMARY KEY,period TEXT,author INTEGER);
    CREATE TABLE IF NOT EXISTS purchase_rows(batch INTEGER,period TEXT,site INTEGER,item INTEGER,
      site_name TEXT,name TEXT,qty TEXT,unit TEXT,supplier TEXT,UNIQUE(period,site,item));
    ''')


def handle(db,uid,sites,action,p):
    period=p['period']
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',period):
        raise ValueError('Выберите месяц')
    marks=','.join('?' for _ in sites)
    ids=[i for i,_ in sites]
    owner=db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone()
    if action in ('supplier-set','purchase-approve','purchase-extra'):
        db.execute('BEGIN IMMEDIATE')
    if action=='purchase-extra':
        site=int(p['target'])
        if site not in ids:raise PermissionError()
        name=p['name'].strip();qty=p['qty'].strip().replace(',','.')
        if not name or len(name)>240 or not re.fullmatch(r'\d{1,8}(?:\.\d{1,3})?',qty) or Decimal(qty)<=0:raise ValueError('Укажите позицию и положительное количество.')
        item=db.execute('SELECT id FROM catalog WHERE official_name=?',(name,)).fetchone()
        if not item:
            group=p['group'];unit=p['unit'].strip()
            if group not in equipment.GROUPS or not 1<=len(unit)<=24:raise ValueError('Выберите группу и укажите единицу новой позиции.')
            item=(db.execute('INSERT INTO catalog(official_name,short_name,category,unit) VALUES(?,?,?,?)',(name,name,group,unit)).lastrowid,)
        item=item[0]
        if db.execute('SELECT 1 FROM purchase_rows WHERE period=? AND site=? AND item=?',(period,site,item)).fetchone():raise ValueError('Эта позиция объекта уже вошла в утверждённый заказ за месяц.')
        supplier=p['supplier'].strip()
        if len(supplier)>120:raise ValueError('Проверьте поставщика.')
        if supplier:db.execute('INSERT OR REPLACE INTO item_supplier VALUES(?,?)',(item,supplier))
        db.execute('INSERT OR REPLACE INTO purchase_extra VALUES(?,?,?,?)',(period,site,item,qty))
    items=db.execute("SELECT id,official_name,coalesce(name,''),category FROM catalog c LEFT JOIN item_supplier s ON s.item=c.id ORDER BY official_name").fetchall()
    if action=='supplier-set':
        i=int(p['item']); name=p['name'].strip()
        if i not in {r[0] for r in items}: raise PermissionError()
        if len(name)>120 or any(ord(ch)<32 for ch in name): raise ValueError('Проверьте название поставщика')
        db.execute('INSERT OR REPLACE INTO item_supplier VALUES(?,?)',(i,name))
    rows=db.execute(f"""SELECT l.site,l.item,o.name,c.official_name,l.qty,l.unit,coalesce(s.name,'')
        FROM request_lines l JOIN submitted_requests a ON a.site=l.site AND a.month=l.month
        JOIN catalog c ON c.id=l.item JOIN objects o ON o.id=l.site LEFT JOIN item_supplier s ON s.item=l.item
        WHERE l.month=? AND l.site IN ({marks}) AND NOT EXISTS(SELECT 1 FROM purchase_rows b WHERE b.period=l.month AND b.site=l.site AND b.item=l.item)
        ORDER BY l.site,l.item""",[period,*ids]).fetchall()
    combined={(r[0],r[1]):list(r) for r in rows}
    for site,item,obj,name,q,unit,supplier in db.execute(f"""SELECT x.site,x.item,o.name,c.official_name,x.qty,c.unit,coalesce(s.name,'')
        FROM purchase_extra x JOIN objects o ON o.id=x.site JOIN catalog c ON c.id=x.item LEFT JOIN item_supplier s ON s.item=x.item
        WHERE x.period=? AND x.site IN ({marks})""",[period,*ids]):
        key=(site,item)
        if key in combined:
            if combined[key][5]!=unit:raise ValueError('Единицы заявки и дополнительной позиции различаются.')
            combined[key][4]=str(Decimal(combined[key][4].replace(',','.'))+Decimal(q))
        else:combined[key]=[site,item,obj,name,q,unit,supplier]
    rows=[combined[k] for k in sorted(combined)]
    version=hashlib.sha256(json.dumps(rows).encode()).hexdigest()
    if action=='purchase-approve':
        if not rows or p['version']!=version: raise ValueError('Сводная изменилась. Обновите список.')
        if any(not r[-1] for r in rows): raise ValueError('Назначьте поставщиков всем позициям.')
        batch=db.execute('INSERT INTO purchase_batches(period,author) VALUES(?,?)',(period,uid)).lastrowid
        db.executemany('INSERT INTO purchase_rows VALUES(?,?,?,?,?,?,?,?,?)',[(batch,period,*r) for r in rows])
        db.execute(f"DELETE FROM purchase_extra WHERE period=? AND site IN ({marks})",[period,*ids])
        rows=[]
    orders={}
    for batch,supplier,name,unit,q in db.execute(f"""SELECT batch,supplier,name,unit,qty FROM purchase_rows
            WHERE period=? AND site IN ({marks}) ORDER BY batch DESC,supplier,name,unit""",[period,*ids]):
        group=orders.setdefault((batch,supplier),{})
        group[name,unit]=group.get((name,unit),Decimal(0))+Decimal(q.replace(',','.'))
    categories={n:category for _,n,_,category in items}
    def order_text(group):
        lines=['Добрый день! Просим поставить следующие позиции:']
        for category in equipment.GROUPS:
            part=[f'{n} — {q:f} {u}' for (n,u),q in group.items() if equipment.category(categories.get(n,''),n)==category]
            if part:lines.extend([category,*part])
        return '\n'.join(lines)
    return dict(items=items,rows=rows,version=version,orders=[
        [b,s,order_text(group)]
        for (b,s),group in orders.items()])
