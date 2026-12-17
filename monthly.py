import re
from datetime import datetime, timedelta, timezone


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS request_lines(site INTEGER,month TEXT,item INTEGER,qty TEXT,unit TEXT,author INTEGER,PRIMARY KEY(site,month,item));
    CREATE TABLE IF NOT EXISTS submitted_requests(site INTEGER,month TEXT,author INTEGER,submitted_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(site,month));
    CREATE TABLE IF NOT EXISTS quantity_prompt(uid INTEGER PRIMARY KEY,site INTEGER,month TEXT,item INTEGER);
    CREATE TABLE IF NOT EXISTS cleaner_lines(site INTEGER,month TEXT,item INTEGER,qty TEXT,unit TEXT,author INTEGER,PRIMARY KEY(site,month,item));
    CREATE TABLE IF NOT EXISTS cleaner_sent(site INTEGER,month TEXT,author INTEGER,PRIMARY KEY(site,month));
    CREATE TABLE IF NOT EXISTS cleaner_taken(site INTEGER,month TEXT,PRIMARY KEY(site,month));
    CREATE TABLE IF NOT EXISTS request_notices(site INTEGER,month TEXT,uid INTEGER,retry INTEGER DEFAULT 0,PRIMARY KEY(site,month,uid));
    CREATE TRIGGER IF NOT EXISTS notify_request AFTER INSERT ON cleaner_sent BEGIN
      INSERT OR IGNORE INTO request_notices(site,month,uid)
      SELECT NEW.site,NEW.month,uid FROM grants WHERE site=NEW.site AND role='Менеджер';
    END;
    ''')


def month():
    today = datetime.now(timezone(timedelta(hours=3))).date()
    return (today.replace(day=28)+timedelta(days=4)).strftime('%Y-%m')


def quantity(db,uid,text,rights):
    pending = db.execute('SELECT p.site,p.month,p.item,o.name FROM quantity_prompt p JOIN objects o ON o.id=p.site WHERE uid=?',(uid,)).fetchone()
    if not pending:
        return None
    site,period,item,name = pending
    cleaner=('Клинер',name) in rights
    lines='cleaner_lines' if cleaner else 'request_lines'
    closed='cleaner_sent' if cleaner else 'submitted_requests'
    if (not any(n==name for role,n in rights)
        or period!=month() or db.execute(f'SELECT 1 FROM {closed} WHERE site=? AND month=?',(site,period)).fetchone()):
        return 'home'
    if re.fullmatch(r'\d{1,7}(?:[.,]\d{1,3})?',text):
        unit=db.execute('SELECT unit FROM catalog WHERE id=?',(item,)).fetchone()[0]
        if unit: text+=' '+unit
    match = re.fullmatch(r'(\d{1,7}(?:[.,]\d{1,3})?)\s+([^\d\n]{1,24})',text)
    if not match:
        return f'ask:{site}:{item}'
    q,unit = match.groups()
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute(f'SELECT 1 FROM {closed} WHERE site=? AND month=?',(site,period)).fetchone():
            db.execute('DELETE FROM quantity_prompt WHERE uid=?',(uid,))
            return f'draft:{site}:0'
        if float(q.replace(',','.'))==0:
            db.execute(f'DELETE FROM {lines} WHERE site=? AND month=? AND item=?',(site,period,item))
        else:
            db.execute(f'INSERT OR REPLACE INTO {lines} VALUES(?,?,?,?,?,?)',(site,period,item,q.replace(',','.'),unit.strip(),uid))
        db.execute('DELETE FROM quantity_prompt WHERE uid=?',(uid,))
    return f'draft:{site}:0'


def view(db,uid,sites,route,cleaner=False):
    action,site,value = route.split(':')
    site,value = int(site),int(value)
    name = dict(sites)[site]
    period = month()
    key = (site,period)
    choices = []
    title = f'{name} · заявка на {period}'
    closed='cleaner_sent' if cleaner else 'submitted_requests'
    lines='cleaner_lines' if cleaner else 'request_lines'
    sent = db.execute(f'SELECT 1 FROM {closed} WHERE site=? AND month=?',key).fetchone()
    incoming=not cleaner and db.execute('SELECT 1 FROM cleaner_sent WHERE site=? AND month=?',key).fetchone()
    taken=db.execute('SELECT 1 FROM cleaner_taken WHERE site=? AND month=?',key).fetchone()
    if incoming and action=='take' and not sent and not taken:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM submitted_requests WHERE site=? AND month=?',key).fetchone():
                return view(db,uid,sites,f'draft:{site}:0',cleaner)
            db.execute('INSERT OR IGNORE INTO request_lines SELECT * FROM cleaner_lines WHERE site=? AND month=?',key)
            db.execute('INSERT OR IGNORE INTO cleaner_taken VALUES(?,?)',key)
        taken=True
    if incoming and action=='incoming':
        source=db.execute('SELECT c.short_name,l.qty,l.unit FROM cleaner_lines l JOIN catalog c ON c.id=l.item WHERE site=? AND month=? ORDER BY c.short_name',key).fetchall()
        start=value*10
        choices=[('К заявке менеджера',f'draft:{site}:0')]
        if not sent and not taken: choices.insert(0,('Добавить отсутствующие позиции',f'take:{site}:0'))
        if start: choices.append(('Назад',f'incoming:{site}:{value-1}'))
        if start+10<len(source): choices.append(('Дальше',f'incoming:{site}:{value+1}'))
        return title+'\nЗаявка клинера\n'+'\n'.join(f'{n} — {q} {u}' for n,q,u in source[start:start+10]),choices
    if action=='pick' and not sent:
        rows = db.execute("SELECT c.id,coalesce(nullif(c.category,''),'Уточнить') || ' · ' || c.short_name FROM catalog c JOIN opening_stock s ON s.item=c.official_name WHERE s.site=? ORDER BY c.category,c.short_name",(name,)).fetchall()
        start = value*8
        choices.extend((n,f'ask:{site}:{i}') for i,n in rows[start:start+8])
        if start:
            choices.append(('← Назад',f'pick:{site}:{value-1}'))
        if start+8<len(rows):
            choices.append(('Дальше →',f'pick:{site}:{value+1}'))
        choices.append(('К заявке',f'draft:{site}:0'))
        return title+'\nВыберите позицию',choices
    if action=='ask' and not sent:
        item = db.execute('SELECT c.short_name FROM catalog c JOIN opening_stock s ON s.item=c.official_name WHERE s.site=? AND c.id=?',(name,value)).fetchone()
        if item:
            with db:
                db.execute('INSERT OR REPLACE INTO quantity_prompt VALUES(?,?,?,?)',(uid,site,period,value))
            return title+'\n'+item[0]+'\nВведите количество и единицу, например «2 пачки». Для удаления строки введите «0 пачек».', [('К заявке',f'draft:{site}:0')]
    rows = db.execute(f'SELECT short_name,qty,l.unit FROM {lines} l JOIN catalog c ON c.id=l.item WHERE site=? AND month=? ORDER BY short_name',key).fetchall()
    if action=='submit' and rows and not sent:
        with db:
            db.execute(f'INSERT OR IGNORE INTO {closed}(site,month,author) VALUES(?,?,?)',(*key,uid))
        sent = True
    title += '\n'+(('Передана менеджеру' if cleaner else 'Оформлена') if sent else 'Черновик')+'\n'
    if incoming: choices.append(('Посмотреть заявку клинера',f'incoming:{site}:0'))
    page = min(value if action=='draft' else 0,max(0,(len(rows)-1)//12))
    title += '\n'.join(f'{n} — {q} {u}' for n,q,u in rows[page*12:page*12+12]) or 'Пока нет позиций.'
    if page:
        choices.append(('← Строки',f'draft:{site}:{page-1}'))
    if (page+1)*12<len(rows):
        choices.append(('Ещё строки →',f'draft:{site}:{page+1}'))
    if not sent:
        choices.append(('Добавить или изменить позицию',f'pick:{site}:0'))
        if rows:
            choices.append(('Передать менеджеру' if cleaner else 'Подтвердить заявку',f'submit:{site}:0'))
    choices.append(('К объекту',f'stock:{site}:0'))
    return title,choices
