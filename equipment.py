import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

GROUPS = ('Расходные материалы', 'Моющие средства', 'Инвентарь', 'Оборудование', 'Уточнить категорию')


def category(old, name):
    if old in GROUPS[:-1]:
        return old
    source = old.lower() if old else ''
    for key, group in [('хими',1),('моющ',1),('расход',0),('инвентар',2),('техник',3),('оборуд',3)]:
        if key in source:
            return GROUPS[group]
    name = name.lower().strip()
    for index, pattern in [(0,r'^(мешки|мусорные мешки|перчатки|листовые|покрытия бумажные|туалетная бумага|т/б|губка|пад |салфетка)'),
                           (1,r'^(жмс|жидкое мыло|мыло|пеногаситель|белизна|стиральный порошок|чистящее средство|glass cleaner|ph multiclean)'),
                           (2,r'^(моп|моб|mop|ведро|веник|держатель|знак|ледоруб|лопата|метла|мусорный бак|набор инструментов|пипидастр|распылитель|савок|сгон|скребок|скрублок|сттакан|сушилка|тележка|удлинитель|флаундер|штанга|шубка|щетка)'),
                           (3,r'^(машинка|поломоечная|стиральная машина|водосос|пылесос|экстрактор|вентилятор|опрыскиватель аккумуляторный)')]:
        if re.search(pattern,name):
            return GROUPS[index]
    return GROUPS[-1]


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS equipment(id INTEGER PRIMARY KEY,item INTEGER,site INTEGER,number TEXT UNIQUE,start TEXT,months INTEGER,price INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS equipment_moves(asset INTEGER,move INTEGER,site INTEGER,day TEXT,PRIMARY KEY(asset,move))')
    db.execute("CREATE TABLE IF NOT EXISTS equipment_intake(asset INTEGER PRIMARY KEY,condition TEXT,paid INTEGER,arrival TEXT)")
    db.execute("""CREATE TABLE IF NOT EXISTS equipment_repair(id INTEGER PRIMARY KEY,asset INTEGER,site INTEGER,
        broken TEXT NOT NULL,problem TEXT NOT NULL,cause TEXT NOT NULL,planned TEXT,fixed TEXT,amount INTEGER,request TEXT UNIQUE)""")
    db.execute("CREATE TABLE IF NOT EXISTS equipment_past(asset INTEGER,site INTEGER,first TEXT,last TEXT,PRIMARY KEY(asset,first))")
    for item,old,name in db.execute('SELECT id,category,official_name FROM catalog').fetchall():
        if old not in GROUPS:
            db.execute('UPDATE catalog SET category=? WHERE id=?',(category(old,name),item))


def today():
    return datetime.now(timezone(timedelta(hours=3))).date()


def values(start,months,price,period):
    if not start or not months or price is None:return None,None
    delta=(int(period[:4])-int(start[:4]))*12+int(period[5:7])-int(start[5:7])
    elapsed=max(0,min(months,delta+1))
    total=(price*elapsed+months//2)//months
    previous=(price*max(0,min(months,delta))+months//2)//months
    return total-previous,price-total


def cards(db,site,item):
    result=[]
    for row in db.execute('SELECT id,number,start,months,price FROM equipment WHERE item=? AND site=? ORDER BY number',(item,site)):
        intake=db.execute('SELECT condition,paid,arrival FROM equipment_intake WHERE asset=?',(row[0],)).fetchone() or ('',0,None)
        current=(0,0) if intake[1] else values(*row[2:],today().isoformat()[:7])
        result.append((*row,*current,*intake))
    return result


def entries(db,period):
    if period>today().isoformat()[:7]:return []
    result=[]
    for asset,number,start,months,price,name,site in db.execute("""SELECT e.id,e.number,e.start,e.months,e.price,c.official_name,
        coalesce((SELECT m.site FROM equipment_moves m WHERE m.asset=e.id AND substr(m.day,1,7)<=? ORDER BY m.move DESC LIMIT 1),
                 (SELECT o.id FROM equipment_moves m JOIN transfers t ON t.id=m.move JOIN objects o ON o.name=t.src WHERE m.asset=e.id ORDER BY m.move LIMIT 1),e.site)
        FROM equipment e JOIN catalog c ON c.id=e.item WHERE NOT EXISTS(SELECT 1 FROM equipment_intake i WHERE i.asset=e.id AND i.paid=1)""",(period,)):
        amount,_=values(start,months,price,period)
        past=db.execute("SELECT site FROM equipment_past WHERE asset=? AND first<=date(?,'start of month','+1 month','-1 day') AND last>=date(?,'start of month','+1 month','-1 day')",(asset,period+'-01',period+'-01')).fetchone()
        if past:site=past[0]
        if amount:result.append((site,period+'-01','Амортизация',amount,'Инв. № '+number,name,'1'))
    result.extend(db.execute("""SELECT r.site,r.fixed,'Ремонт',r.amount,'Инв. № '||e.number||' · '||r.problem,c.official_name,'1'
        FROM equipment_repair r JOIN equipment e ON e.id=r.asset JOIN catalog c ON c.id=e.item
        WHERE substr(r.fixed,1,7)=? AND r.amount>0""",(period,)).fetchall())
    return result


def edit(db,site,item,p,available):
    group=p['group']; supplier=p['supplier'].strip()
    if group not in GROUPS or len(supplier)>120:raise ValueError('Проверьте группу и поставщика.')
    if group!='Оборудование' and db.execute('SELECT 1 FROM equipment WHERE item=?',(item,)).fetchone():
        raise ValueError('У позиции есть карточки оборудования.')
    db.execute('UPDATE catalog SET category=? WHERE id=?',(group,item))
    db.execute('INSERT OR REPLACE INTO item_supplier VALUES(?,?)',(item,supplier))
    if not p.get('number','').strip():return
    if group!='Оборудование':raise ValueError('Выберите группу «Оборудование».')
    number=p['number'].strip().upper()
    if len(number)>80:raise ValueError('Слишком длинный инвентарный номер.')
    start=date.fromisoformat(p['start']).isoformat() if p.get('start') else None
    months=int(p['months']) if p.get('months') else None
    if months is not None and not 1<=months<=1200:raise ValueError('Укажите срок от 1 до 1200 месяцев.')
    raw=p.get('price','').strip().replace(',','.')
    if raw and not re.fullmatch(r'\d{1,10}(?:\.\d{1,2})?',raw):raise ValueError('Проверьте первоначальную стоимость.')
    price=int(Decimal(raw)*100) if raw else None
    asset=p.get('asset')
    used=db.execute('SELECT id FROM equipment WHERE number=?',(number,)).fetchone()
    if used and used[0]!=asset:raise ValueError('Такой инвентарный номер уже присвоен.')
    if asset:
        if not db.execute('UPDATE equipment SET number=?,start=?,months=?,price=? WHERE id=? AND site=? AND item=?',(number,start,months,price,asset,site,item)).rowcount:raise ValueError('Обновите список оборудования.')
    else:
        if db.execute('SELECT count(*) FROM equipment WHERE site=? AND item=?',(site,item)).fetchone()[0]>=available:raise ValueError('Сначала укажите фактическое количество техники.')
        asset=db.execute('INSERT INTO equipment(item,site,number,start,months,price) VALUES(?,?,?,?,?,?)',(item,site,number,start,months,price)).lastrowid
    if 'condition' in p:
        condition=p['condition']
        if condition not in ('','Новое','Б/у'):raise ValueError('Укажите состояние при поступлении.')
        arrival=date.fromisoformat(p['arrival']).isoformat() if p.get('arrival') else None
        first=db.execute('SELECT min(day) FROM equipment_moves WHERE asset=?',(asset,)).fetchone()[0]
        if arrival and (arrival>today().isoformat() or (first and arrival>first)):raise ValueError('Проверьте дату поступления на первый объект.')
        last=db.execute('SELECT max(last) FROM equipment_past WHERE asset=?',(asset,)).fetchone()[0]
        if last and (not arrival or last>=arrival):raise ValueError('Дата на объекте регистрации должна быть позже прошлых периодов.')
        db.execute('INSERT OR REPLACE INTO equipment_intake VALUES(?,?,?,?)',(asset,condition,int(p.get('paid')=='yes'),arrival))


def history(db,site,p):
    asset=int(p['asset'])
    row=db.execute('SELECT o.name,i.arrival FROM equipment e JOIN objects o ON o.id=e.site LEFT JOIN equipment_intake i ON i.asset=e.id WHERE e.id=? AND e.site=?',(asset,site)).fetchone()
    if not row:raise PermissionError()
    place,arrival=row
    moves=db.execute('SELECT t.src,t.dst,m.day FROM equipment_moves m JOIN transfers t ON t.id=m.move WHERE m.asset=? ORDER BY m.move',(asset,)).fetchall()
    periods=[(src,arrival if i==0 else moves[i-1][2],day) for i,(src,dst,day) in enumerate(moves)]
    periods.append((place,moves[-1][2] if moves else arrival,None))
    if p['action']=='equipment-past-save':
        first=date.fromisoformat(p['first']).isoformat();last=date.fromisoformat(p['last']).isoformat()
        if not arrival:raise ValueError('Укажите и сохраните дату поступления на объект регистрации.')
        if last<first or last>=arrival:raise ValueError('Период должен закончиться до даты поступления на объект регистрации.')
        target=int(p['previousSite'])
        conflict=db.execute('SELECT site,first,last FROM equipment_past WHERE asset=? AND first<=? AND last>=?',(asset,last,first)).fetchall()
        if conflict and conflict!=[(target,first,last)]:raise ValueError('Период пересекается с уже сохранённой записью.')
        db.execute('INSERT OR IGNORE INTO equipment_past VALUES(?,?,?,?)',(asset,target,first,last))
    origin=periods[0][0]
    periods=db.execute('SELECT o.name,p.first,p.last FROM equipment_past p JOIN objects o ON o.id=p.site WHERE asset=? ORDER BY first',(asset,)).fetchall()+periods
    if p['action']=='repair-save':
        broken=date.fromisoformat(p['broken']).isoformat()
        planned=date.fromisoformat(p['planned']).isoformat() if p.get('planned') else None
        fixed=date.fromisoformat(p['fixed']).isoformat() if p.get('fixed') else None
        problem=p['problem'].strip();cause=p['cause'].strip()
        if not 1<=len(problem)<=500 or len(cause)>500 or broken>today().isoformat() or (planned and planned<broken) or (fixed and not broken<=fixed<=today().isoformat()):raise ValueError('Проверьте описание поломки и даты ремонта.')
        location=next((n for n,first,last in reversed(periods) if (not first or first<=broken) and (not last or broken<=last)),None)
        if location is None:raise ValueError('Укажите период нахождения техники на объекте на дату поломки.')
        location_id=db.execute('SELECT id FROM objects WHERE name=?',(location,)).fetchone()[0]
        raw=p.get('amount','').strip().replace(',','.')
        if raw and not re.fullmatch(r'\d{1,10}(?:\.\d{1,2})?',raw):raise ValueError('Проверьте стоимость ремонта.')
        amount=int(Decimal(raw)*100) if raw else None
        key=p['request']
        if not re.fullmatch(r'[a-zA-Z0-9-]{16,80}',key):raise ValueError('Обновите карточку.')
        db.execute("""INSERT INTO equipment_repair(asset,site,broken,problem,cause,planned,fixed,amount,request) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(request) DO UPDATE SET site=excluded.site,broken=excluded.broken,problem=excluded.problem,cause=excluded.cause,
            planned=excluded.planned,fixed=excluded.fixed,amount=excluded.amount WHERE equipment_repair.asset=excluded.asset""",
            (asset,location_id,broken,problem,cause,planned,fixed,amount,key))
    repairs=db.execute('SELECT r.request,r.broken,r.problem,r.cause,r.planned,r.fixed,r.amount,o.name FROM equipment_repair r JOIN objects o ON o.id=r.site WHERE r.asset=? ORDER BY r.broken DESC,r.id DESC',(asset,)).fetchall()
    return dict(periods=periods,repairs=repairs,origin=origin)
