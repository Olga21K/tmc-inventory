import re
import hashlib
import json
import monthly


def handle(db,uid,action,p):
    if action!='clean-read':
        db.execute('BEGIN IMMEDIATE')
    preview=bool(db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone())
    if preview:
        site=int(p['site'])
    else:
        grant=db.execute("SELECT site FROM grants WHERE uid=? AND role='Клинер'",(uid,)).fetchone()
        if not grant: raise PermissionError()
        site=grant[0]
    name=db.execute('SELECT name FROM objects WHERE id=?',(site,)).fetchone()[0]
    period=monthly.month()
    if action!='clean-read':
        if preview: raise PermissionError()
    items=db.execute("""SELECT c.id,c.short_name,c.category,c.unit,l.qty,l.unit
        FROM catalog c JOIN opening_stock s ON s.item=c.official_name AND s.site=?
        LEFT JOIN cleaner_lines l ON l.item=c.id AND l.site=? AND l.month=?
        ORDER BY c.category,c.short_name""",(name,site,period)).fetchall()
    version=hashlib.sha256(json.dumps([site,period,items]).encode()).hexdigest()
    sent=bool(db.execute('SELECT 1 FROM cleaner_sent WHERE site=? AND month=?',(site,period)).fetchone())
    if action=='clean-read':
        return dict(name=name,period=period,items=items,version=version,sent=sent,preview=preview)
    if action not in ('clean-save','clean-send') or sent or p['version']!=version:
        raise ValueError('Заявка изменилась или уже отправлена. Обновите страницу.')
    selected=p['lines']
    if action=='clean-send' and not selected: raise ValueError('Выберите позиции.')
    allowed={r[0]:r[3] for r in items}
    updates=[]
    seen=set()
    for item,q,unit in selected:
        q=str(q).replace(',','.')
        if item not in allowed or item in seen or not re.fullmatch(r'\d{1,7}(?:\.\d{1,3})?',q) or float(q)<=0:
            raise ValueError('Проверьте количество выбранных позиций.')
        unit=(allowed[item] or unit).strip()
        if not 0<len(unit)<=24: raise ValueError('Укажите единицу измерения.')
        seen.add(item)
        updates.append((site,period,item,q,unit,uid))
    db.execute('DELETE FROM cleaner_lines WHERE site=? AND month=?',(site,period))
    db.executemany('INSERT INTO cleaner_lines VALUES(?,?,?,?,?,?)',updates)
    if action=='clean-send': db.execute('INSERT INTO cleaner_sent VALUES(?,?,?)',(site,period,uid))
    return handle(db,uid,'clean-read',p)
