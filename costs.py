import equipment
import re
from datetime import date
from decimal import Decimal


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS material_plan(site INTEGER,month TEXT,kopecks INTEGER,actor INTEGER,PRIMARY KEY(site,month))')
    db.execute('''CREATE TABLE IF NOT EXISTS object_expense(id INTEGER PRIMARY KEY,
        site INTEGER NOT NULL,day TEXT NOT NULL,kind TEXT NOT NULL,kopecks INTEGER NOT NULL,
        basis TEXT NOT NULL,actor INTEGER NOT NULL,request TEXT NOT NULL UNIQUE)''')
    columns={r[1] for r in db.execute('PRAGMA table_info(object_expense)')}
    for column in ('item','quantity'):
        if column not in columns:
            db.execute(f'ALTER TABLE object_expense ADD COLUMN {column} TEXT')


def report(db,uid,action,p):
    if not db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
        raise PermissionError()
    month=p['period']
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',month): raise ValueError('Выберите месяц')
    if action=='cost-plan':
        site=int(p['site']);raw=str(p['amount']).strip().replace(',','.')
        if not db.execute('SELECT 1 FROM objects WHERE id=?',(site,)).fetchone(): raise ValueError('Выберите объект.')
        if not re.fullmatch(r'\d{1,9}(\.\d{1,2})?',raw): raise ValueError('Введите бюджет в рублях.')
        db.execute('INSERT OR REPLACE INTO material_plan VALUES(?,?,?,?)',(site,month,int(Decimal(raw)*100),uid))
    if action=='cost-add':
        day=date.fromisoformat(p['day']).isoformat()
        raw=str(p['amount']).replace(',','.')
        if not day.startswith(month) or not re.fullmatch(r'\d{1,9}(\.\d{1,2})?',raw) or Decimal(raw)<=0:
            raise ValueError('Проверьте месяц, дату и сумму.')
        site=int(p['site']);kind=p['kind'];basis=p['basis'].strip()
        if kind not in ('Материалы','Ремонт','Амортизация') or not 1<=len(basis)<=300 or not re.fullmatch(r'[a-zA-Z0-9-]{16,80}',p['request']):
            raise ValueError('Укажите вид затрат и основание.')
        if not db.execute('SELECT 1 FROM objects WHERE id=?',(site,)).fetchone(): raise ValueError('Выберите объект.')
        item=str(p.get('item','')).strip()
        quantity=str(p.get('quantity','')).strip().replace(',','.')
        if not 1<=len(item)<=240 or (quantity and (not re.fullmatch(r'\d{1,8}(\.\d{1,3})?',quantity) or Decimal(quantity)<=0)):
            raise ValueError('Укажите позицию и проверьте количество.')
        db.execute('INSERT INTO object_expense(site,day,kind,kopecks,basis,actor,request,item,quantity) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(request) DO NOTHING',
                   (site,day,kind,int(Decimal(raw)*100),basis,uid,p['request'],item,quantity or None))
    return {'sites':db.execute('SELECT id,name FROM objects ORDER BY name').fetchall(),
            'plans':dict(db.execute('SELECT site,kopecks FROM material_plan WHERE month=?',(month,))),
            'valuations':db.execute('SELECT site,item,qty,kopecks FROM opening_values ORDER BY site,item').fetchall() if db.execute("SELECT 1 FROM sqlite_master WHERE name='opening_values'").fetchone() else [],
            'entries':db.execute('SELECT site,day,kind,kopecks,basis,item,quantity FROM object_expense WHERE substr(day,1,7)=? ORDER BY day,id',(month,)).fetchall()+equipment.entries(db,month)}
