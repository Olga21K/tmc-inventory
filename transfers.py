import receipt
import re
from decimal import Decimal


def init(db):
    db.executescript('''
    BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS transfers(id INTEGER PRIMARY KEY,src TEXT NOT NULL,dst TEXT NOT NULL,
      item TEXT NOT NULL,qty NUMERIC NOT NULL,actor INTEGER NOT NULL,request TEXT NOT NULL,
      created TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(actor,request));
    CREATE TABLE IF NOT EXISTS count_cutoff(session INTEGER PRIMARY KEY,last_move INTEGER NOT NULL);
    CREATE TRIGGER IF NOT EXISTS record_transfer_cutoff AFTER UPDATE OF closed_at ON counts
      WHEN OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL BEGIN
        INSERT INTO count_cutoff VALUES(NEW.id,(SELECT coalesce(max(id),0) FROM transfers));
      END;
    DROP VIEW IF EXISTS current_stock;
    CREATE VIEW current_stock AS
      WITH movements AS (
        SELECT id,src site,item,-qty delta FROM transfers WHERE src<>'' UNION ALL SELECT id,dst,item,qty FROM transfers
      ), positions AS (
        SELECT site,item FROM opening_stock UNION SELECT site,item FROM movements
      ), latest AS (
        SELECT o.name site,l.item,l.actual,coalesce(k.last_move,0) cutoff,
        row_number() OVER(PARTITION BY o.name,l.item ORDER BY c.id DESC) priority
        FROM counted l JOIN counts c ON c.id=l.session JOIN objects o ON o.id=c.site
        LEFT JOIN count_cutoff k ON k.session=c.id WHERE c.closed_at IS NOT NULL AND l.actual IS NOT NULL
      )
      SELECT p.site,p.item,round(coalesce(v.actual,s.quantity,0)+coalesce(sum(m.delta),0),3) quantity
      FROM positions p LEFT JOIN opening_stock s USING(site,item)
      LEFT JOIN latest v ON v.site=p.site AND v.item=p.item AND v.priority=1
      LEFT JOIN movements m ON m.site=p.site AND m.item=p.item AND m.id>coalesce(v.cutoff,0)
      GROUP BY p.site,p.item;
    COMMIT;
    ''')


def handle(db,uid,sites,action,p):
    sites=receipt.accessible_vehicles(db,uid,sites)
    allowed=dict(sites)
    if action=='move-sites': return sites
    src=allowed.get(int(p['source']))
    if not src: raise PermissionError()
    if action=='move-info':
        return dict(assets=db.execute("SELECT c.official_name,e.number FROM equipment e JOIN catalog c ON c.id=e.item WHERE e.site=? ORDER BY e.number",(int(p['source']),)).fetchall(),items=db.execute('SELECT item,quantity FROM current_stock WHERE site=? AND quantity>0 ORDER BY item',(src,)).fetchall(),
                    history=db.execute("SELECT datetime(created,'+3 hours'),src,dst,item,qty FROM transfers WHERE src=? OR dst=? ORDER BY id DESC LIMIT 30",(src,src)).fetchall())
    dst=allowed.get(int(p['target']))
    if not dst: raise PermissionError()
    if src==dst: raise ValueError('Выберите другой объект назначения.')
    item=p['item']; raw=str(p['qty']).replace(',','.')
    if not re.fullmatch(r'\d{1,8}(?:\.\d{1,3})?',raw) or Decimal(raw)<=0:
        raise ValueError('Введите положительное количество.')
    key=p['request']
    if not re.fullmatch('[a-zA-Z0-9-]{16,80}',key): raise ValueError('Обновите страницу.')
    db.execute('BEGIN IMMEDIATE')
    old=db.execute('SELECT id,src,dst,item,qty FROM transfers WHERE actor=? AND request=?',(uid,key)).fetchone()
    if old:
        if old[1:4]!=(src,dst,item) or Decimal(str(old[4]))!=Decimal(raw): raise ValueError('Операция уже проведена.')
        return old[0]
    stock=db.execute('SELECT quantity FROM current_stock WHERE site=? AND item=?',(src,item)).fetchone()
    if not stock or Decimal(str(stock[0]))<Decimal(raw): raise ValueError('На объекте недостаточно остатка.')
    move=db.execute('INSERT INTO transfers(src,dst,item,qty,actor,request) VALUES(?,?,?,?,?,?)',(src,dst,item,raw,uid,key)).lastrowid
    registered=dict(db.execute('SELECT e.number,e.id FROM equipment e JOIN catalog c ON c.id=e.item WHERE e.site=? AND c.official_name=?',(int(p['source']),item)))
    if registered and Decimal(raw)!=Decimal(raw).to_integral_value():
        raise ValueError('Технику с инвентарными номерами перемещают целыми единицами.')
    numbers=set(p.get('numbers',[]))
    if numbers-set(registered) or len(numbers)>Decimal(raw) or (registered and Decimal(str(stock[0]))-Decimal(raw)<len(registered)-len(numbers)):
        raise ValueError('Отметьте инвентарные номера перемещаемых машин.')
    for number in numbers:
        asset=registered[number]
        db.execute('UPDATE equipment SET site=? WHERE id=?',(int(p['target']),asset))
        db.execute("INSERT INTO equipment_moves VALUES(?,?,?,date('now','+3 hours'))",(asset,move,int(p['target'])))
    db.execute('INSERT OR IGNORE INTO opening_stock(site,item,quantity,reserved,available) VALUES(?,?,0,0,0)',(dst,item))
    for site in (src,dst):
        db.execute("""INSERT INTO counted(session,item,expected)
            SELECT c.id,s.item,s.quantity FROM current_stock s JOIN objects o ON o.name=s.site
            JOIN counts c ON c.site=o.id AND c.closed_at IS NULL WHERE s.site=? AND s.item=?
            ON CONFLICT(session,item) DO UPDATE SET expected=excluded.expected,actual=NULL,actor=NULL""",(site,item))
    return move
