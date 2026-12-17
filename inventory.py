import re


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS counts(id INTEGER PRIMARY KEY,site INTEGER NOT NULL,opened_by INTEGER,closed_by INTEGER,closed_at TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS active_count ON counts(site) WHERE closed_at IS NULL;
    CREATE TABLE IF NOT EXISTS counted(id INTEGER PRIMARY KEY,session INTEGER,item TEXT,expected NUMERIC,actual NUMERIC,actor INTEGER,UNIQUE(session,item));
    CREATE TABLE IF NOT EXISTS count_input(uid INTEGER PRIMARY KEY,line INTEGER);
    CREATE TABLE IF NOT EXISTS count_page_input(uid INTEGER PRIMARY KEY,session INTEGER,page INTEGER);
    CREATE VIEW IF NOT EXISTS current_stock AS
      SELECT s.site,s.item,COALESCE((SELECT l.actual FROM counted l JOIN counts c ON c.id=l.session
       JOIN objects o ON o.id=c.site WHERE o.name=s.site AND l.item=s.item AND c.closed_at IS NOT NULL
       AND l.actual IS NOT NULL ORDER BY c.id DESC LIMIT 1),s.quantity) AS quantity FROM opening_stock s;
    ''')


def enter(db,uid,text,rights):
    batch=db.execute('SELECT p.session,p.page,o.name FROM count_page_input p JOIN counts c ON c.id=p.session JOIN objects o ON o.id=c.site WHERE p.uid=? AND c.closed_at IS NULL',(uid,)).fetchone()
    if batch:
        session,page,name=batch
        if not any(n==name and role in ('Менеджер','Руководитель') for role,n in rights):
            return 'home'
        lines=db.execute('SELECT id FROM counted WHERE session=? ORDER BY id LIMIT 6 OFFSET ?',(session,page*6)).fetchall()
        numbers=text.split()
        if len(numbers)!=len(lines) or not all(re.fullmatch(r'\d{1,8}(?:[.,]\d{1,3})?',v) for v in numbers):
            return f'countbatch:{session}:{page}'
        with db:
            db.executemany('UPDATE counted SET actual=?,actor=? WHERE id=? AND EXISTS(SELECT 1 FROM counts WHERE id=? AND closed_at IS NULL)',[(v.replace(",","."),uid,line,session) for v,(line,) in zip(numbers,lines)])
            db.execute('DELETE FROM count_page_input WHERE uid=?',(uid,))
        return f'countlist:{session}:{page}'
    row=db.execute('SELECT l.id,c.id,o.name FROM count_input p JOIN counted l ON l.id=p.line JOIN counts c ON c.id=l.session JOIN objects o ON o.id=c.site WHERE p.uid=? AND c.closed_at IS NULL',(uid,)).fetchone()
    if not row:
        return None
    line,session,name=row
    if not any(n==name and role in ('Менеджер','Руководитель') for role,n in rights):
        return 'home'
    if not re.fullmatch(r'\d{1,8}(?:[.,]\d{1,3})?',text):
        return f'countedit:{session}:{line}'
    with db:
        db.execute('UPDATE counted SET actual=?,actor=? WHERE id=? AND EXISTS(SELECT 1 FROM counts WHERE id=? AND closed_at IS NULL)',(text.replace(',','.'),uid,line,session))
        db.execute('DELETE FROM count_input WHERE uid=?',(uid,))
    offset=db.execute('SELECT COUNT(*) FROM counted WHERE session=? AND id<?',(session,line)).fetchone()[0]
    return f'countlist:{session}:{offset//6}'


def view(db,uid,sites,action,key,value):
    allowed=dict(sites)
    if action=='countstart' and key in allowed:
        with db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT id FROM counts WHERE site=? AND closed_at IS NULL',(key,)).fetchone()
            if existing:
                session=existing[0]
            else:
                session=db.execute('INSERT INTO counts(site,opened_by) VALUES(?,?)',(key,uid)).lastrowid
                db.execute('INSERT INTO counted(session,item,expected) SELECT ?,item,quantity FROM current_stock WHERE site=? ORDER BY item',(session,allowed[key]))
        key=session
    record=db.execute('SELECT site,closed_at FROM counts WHERE id=?',(key,)).fetchone()
    if not record or record[0] not in allowed or (action=='countstart' and value!=0):
        return 'Объект недоступен.', [('Главное меню','home')]
    site,closed=record
    back=('К объекту',f'stock:{site}:0')
    title=allowed[site]+' · Инвентаризация'
    if closed:
        return title+'\nПроведена. Остатки обновлены.',[back]
    rows=db.execute('SELECT id,item,expected,actual FROM counted WHERE session=? ORDER BY id',(key,)).fetchall()
    checked=sum(actual is not None for _,_,_,actual in rows)
    if action=='countbatch':
        page=min(value,max(0,(len(rows)-1)//6))
        subset=rows[page*6:page*6+6]
        with db:
            db.execute('INSERT OR REPLACE INTO count_page_input VALUES(?,?,?)',(uid,key,page))
        labels='\n'.join(f'{i}. {item} — в программе {exp}' for i,(_,item,exp,_) in enumerate(subset,1))
        return title+'\n'+labels+f'\nВ поле сообщения внизу введите {len(subset)} количеств по порядку через пробел. Дроби можно писать через запятую. Если ничего не осталось, укажите 0.',[('К списку',f'countlist:{key}:{page}')]
    if action in ('countedit','countsame'):
        for line,item,expected,actual in rows:
            if line==value:
                page=next(i for i,row in enumerate(rows) if row[0]==line)//6
                if action=='countsame':
                    with db:
                        db.execute('UPDATE counted SET actual=expected,actor=? WHERE id=? AND session=? AND EXISTS(SELECT 1 FROM counts WHERE id=? AND closed_at IS NULL)',(uid,line,key,key))
                    return view(db,uid,sites,'countlist',key,page)
                with db:
                    db.execute('INSERT OR REPLACE INTO count_input VALUES(?,?)',(uid,line))
                return f'{item}\nОстаток в программе: {expected}.\nСколько осталось на объекте? Напишите число в поле сообщения внизу и отправьте. Если ничего не осталось, введите 0.',[(f'✓ Подтвердить {expected}',f'countsame:{key}:{line}'),('К списку',f'countlist:{key}:{page}')]
    if action in ('countreview','countpost') and checked:
        if action=='countpost':
            with db:
                db.execute('UPDATE counts SET closed_at=CURRENT_TIMESTAMP,closed_by=? WHERE id=? AND closed_at IS NULL',(uid,key))
            return title+f'\nПроведена. Обновлено позиций: {checked}.',[back]
        diffs=[f'{item}: {exp} → {fact}' for _,item,exp,fact in rows if fact is not None and fact!=exp]
        page=min(value,max(0,(len(diffs)-1)//10))
        buttons=[('Провести проверенные позиции',f'countpost:{key}:0'),('Продолжить пересчёт',f'countlist:{key}:0')]
        if page: buttons.append(('← Расхождения',f'countreview:{key}:{page-1}'))
        if (page+1)*10<len(diffs): buttons.append(('Ещё расхождения →',f'countreview:{key}:{page+1}'))
        return title+f'\nПроверено {checked} из {len(rows)}. Пропущенные позиции сохранят прежний остаток.\nРасхождений: {len(diffs)}\n'+'\n'.join(diffs[page*10:page*10+10]),buttons
    page=min(value if action=='countlist' else 0,max(0,(len(rows)-1)//6))
    buttons=[(f'✓ {item} · осталось {fact}' if fact is not None else f'{item} · в программе {exp}',f'countedit:{key}:{line}') for line,item,exp,fact in rows[page*6:page*6+6]]
    if rows: buttons.append(('Ввести количества всей страницы',f'countbatch:{key}:{page}'))
    if page: buttons.append(('← Назад',f'countlist:{key}:{page-1}'))
    if (page+1)*6<len(rows): buttons.append(('Дальше →',f'countlist:{key}:{page+1}'))
    if checked: buttons.append(('Сверить и завершить',f'countreview:{key}:0'))
    return title+f'\nПроверено {checked} из {len(rows)}. Страница {page+1} из {max(1,(len(rows)+5)//6)}.\nНажмите на позицию, чтобы указать, сколько осталось.',buttons+[back]
