"""Рабочее время и посещения. Отметки хранятся по московскому времени."""
import base64
import calendar
import io
import json
from datetime import datetime, timedelta, timezone

ROLE = 'Менеджер объектов'
REASONS = {'ПЛ':'Плановое посещение','З':'Выдача зарплаты','П':'Работа с персоналом',
           'Р':'Ремонт оборудования','Ф':'Форс-мажор','О':'Обеспечение ТМЦ','Д':'Другое'}
ACTIVITIES = ('Офис','Объект','Поставщик','Удалённая работа','Перерыв','Другое','В пути','Завершить день')
MSK = timezone(timedelta(hours=3))


def title(role):
    return 'Старший менеджер' if role=='Менеджер' else role


def now():
    return datetime.now(MSK).replace(tzinfo=None,microsecond=0).isoformat(' ')


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS work_log(
      id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, kind TEXT, site INTEGER, place TEXT,
      started TEXT NOT NULL, ended TEXT, reasons TEXT, note TEXT, destination TEXT, reminded INTEGER DEFAULT 0);
    CREATE UNIQUE INDEX IF NOT EXISTS work_active ON work_log(actor) WHERE ended IS NULL;
    CREATE INDEX IF NOT EXISTS work_period ON work_log(started,actor);
    CREATE TABLE IF NOT EXISTS work_place(site INTEGER PRIMARY KEY,address TEXT,plan INTEGER);
    CREATE TABLE IF NOT EXISTS work_supplier(name TEXT PRIMARY KEY,address TEXT,note TEXT);
    CREATE TABLE IF NOT EXISTS work_edit(id INTEGER PRIMARY KEY,entry INTEGER,actor INTEGER,stamp TEXT,reason TEXT,previous TEXT);
    CREATE TABLE IF NOT EXISTS work_link(entry INTEGER,kind TEXT,ref INTEGER,PRIMARY KEY(entry,kind,ref));
    CREATE TABLE IF NOT EXISTS work_rate(actor INTEGER,month TEXT,rate REAL,PRIMARY KEY(actor,month));
    """)


def allowed(db,uid):
    if db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
        return 'Руководитель'
    row=db.execute('SELECT role FROM grants WHERE uid=? LIMIT 1',(uid,)).fetchone()
    return row[0] if row else ''


def sites(db,uid):
    return db.execute("""SELECT o.id,o.name,coalesce(p.address,''),p.plan FROM objects o
        LEFT JOIN work_place p ON p.site=o.id
        WHERE NOT EXISTS(SELECT 1 FROM receipt_vehicle v WHERE v.site=o.id)
        AND NOT EXISTS(SELECT 1 FROM central_store c WHERE c.site=o.id)
        AND (EXISTS(SELECT 1 FROM owner WHERE uid=?) OR EXISTS(
        SELECT 1 FROM grants g WHERE g.uid=? AND g.site=o.id AND g.role IN ('Менеджер',?)))
        ORDER BY o.name""",(uid,uid,ROLE)).fetchall()


def vendors(db):
    names=db.execute("""SELECT name FROM item_supplier UNION SELECT supplier FROM invoice_terms
                       UNION SELECT name FROM work_supplier ORDER BY 1""")
    known={n.strip().casefold():(n.strip(),'') for n, in names if n and n.strip()}
    for name,address in db.execute('SELECT name,address FROM work_supplier'):
        known[name.casefold()]=(name,address)
    return list(known.values())


def active(db,uid):
    return db.execute('SELECT id,kind,site,place,started,reasons,note,destination FROM work_log WHERE actor=? AND ended IS NULL',(uid,)).fetchone()


def clean(value,limit=500):
    if not isinstance(value,str) or len(value.strip())>limit:
        raise ValueError(f'Допустимо до {limit} символов.')
    return value.strip()


def details(p,kind):
    reasons=p.get('reasons',[]) if kind=='Объект' else []
    note=clean(p.get('note',''))
    if kind=='Объект' and (not reasons or not isinstance(reasons,list) or not set(reasons)<=REASONS.keys()):
        raise ValueError('Выберите причину посещения.')
    if (kind=='Другое' or 'Д' in reasons) and not note:
        raise ValueError('Поясните причину «Другое».')
    return ', '.join(k for k in REASONS if k in reasons),note


def transition(db,uid,p):
    current=active(db,uid)
    last=db.execute('SELECT coalesce(max(id),0) FROM work_log WHERE actor=?',(uid,)).fetchone()[0]
    if p.get('version')!=[last,bool(current)]:
        raise ValueError('Отметка уже изменилась. Обновите рабочий день.')
    stamp=now()
    kind=p['kind']
    if kind not in ACTIVITIES or (not current and kind in ('Завершить день','Перерыв')):
        raise ValueError('Выберите занятие.')
    if current and current[4]>stamp:
        raise ValueError('Проверьте время начала.')
    site=None
    dest=p.get('destination') if kind=='В пути' else kind
    place=dest
    if kind=='В пути' and dest not in ('Объект','Поставщик','Офис','Другое'):
        raise ValueError('Выберите пункт назначения.')
    if dest=='Объект':
        site=int(p['target'])
        row=next((r for r in sites(db,uid) if r[0]==site),None)
        if not row:
            raise PermissionError()
        place=' · '.join(filter(None,row[1:3]))
    elif dest=='Поставщик':
        name=clean(p['vendor'],120)
        address=clean(p.get('address',''),240)
        existing=next((v for v in vendors(db) if v[0].casefold()==name.casefold()),None)
        if not name or (not existing and not address):
            raise ValueError('Для нового поставщика укажите название и адрес.')
        if existing:
            name=existing[0]
            address=existing[1] or address
        if not existing or (not existing[1] and address):
            db.execute('INSERT OR REPLACE INTO work_supplier VALUES(?,?,?)',(name,address,clean(p.get('vendorNote',''))))
        place=' · '.join(filter(None,[name,address]))
    elif dest=='Другое':
        place=clean(p.get('place',''),160) or clean(p.get('note',''))
        if not place:
            raise ValueError('Укажите место или задачу.')
    elif dest=='Офис':
        office=db.execute('SELECT address FROM work_place WHERE site=0').fetchone()
        if office and office[0]:
            place+=' · '+office[0]
    reasons,note=details(p,kind)
    if current:
        db.execute('UPDATE work_log SET ended=? WHERE id=?',(stamp,current[0]))
    if kind!='Завершить день':
        db.execute("""INSERT INTO work_log(actor,kind,site,place,started,reasons,note,destination)
                      VALUES(?,?,?,?,?,?,?,?)""",(uid,kind,site,place,stamp,reasons,note,dest))


def correct(db,uid,p):
    row=db.execute('SELECT id,kind,started,ended,reasons,note FROM work_log WHERE id=? AND actor=?',(p['entry'],uid)).fetchone()
    if not row:
        raise PermissionError()
    reason=clean(p['why'])
    if not reason:
        raise ValueError('Укажите причину исправления.')
    start=datetime.fromisoformat(p['start']).isoformat(' ',timespec='seconds')
    end=datetime.fromisoformat(p['end']).isoformat(' ',timespec='seconds') if row[3] else None
    if start>now() or (end and (end<start or end>now())):
        raise ValueError('Проверьте время отметки.')
    if db.execute("""SELECT 1 FROM work_log WHERE actor=? AND id<>? AND started<coalesce(?,'9999')
                   AND coalesce(ended,'9999')>?""",(uid,row[0],end,start)).fetchone():
        raise ValueError('Пересечение с другой записью. Сначала сократите соседний интервал.')
    reasons,note=details(p,row[1])
    if any(code not in reasons.split(', ') or start[:10]!=row[2][:10] for code, in
           db.execute('SELECT kind FROM work_link WHERE entry=?',(row[0],))):
        raise ValueError('У посещения есть связанные операции. Сохраните дату и соответствующую причину.')
    db.execute('INSERT INTO work_edit(entry,actor,stamp,reason,previous) VALUES(?,?,?,?,?)',
               (row[0],uid,now(),reason,json.dumps(row,ensure_ascii=False)))
    db.execute('UPDATE work_log SET started=?,ended=?,reasons=?,note=? WHERE id=?',(start,end,reasons,note,row[0]))


def report(db,uid,owner,month):
    start=datetime.strptime(month+'-01','%Y-%m-%d')
    finish=(start+timedelta(days=32)).replace(day=1)
    cur=db.execute("""SELECT w.id,w.actor,coalesce(a.name,cast(w.actor as text)) person,w.kind,w.site,w.place,
        w.started,w.ended,w.reasons,w.note FROM work_log w LEFT JOIN access_requests a ON a.user_id=w.actor
        WHERE (w.actor=? OR ?) AND w.started<? AND coalesce(w.ended,?)>=? ORDER BY w.started,w.id""",
        (uid,owner,finish,now(),start))
    rows=[dict(zip([c[0] for c in cur.description],r)) for r in cur]
    for r in rows:
        stop=min(datetime.fromisoformat(r['ended'] or now()),finish)
        begin=max(datetime.fromisoformat(r['started']),start)
        r['seconds']=max(0,int((stop-begin).total_seconds()))
        r['edits']=db.execute('SELECT stamp,reason,previous FROM work_edit WHERE entry=? ORDER BY id',(r['id'],)).fetchall()
        r['links']=db.execute('SELECT kind,ref FROM work_link WHERE entry=?',(r['id'],)).fetchall()
    return rows


def export(rows,objects,month):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill
    book=Workbook()
    sheet=book.active
    sheet.title='Ведомость'
    days=calendar.monthrange(*map(int,month.split('-')))[1]
    sheet.append(['Менеджер','Объект',*range(1,days+1),'Визиты',*REASONS])
    people={r['actor']:r['person'] for r in rows}
    for actor,person in people.items():
        for site,name,*_ in objects:
            visits=[r for r in rows if r['actor']==actor and r['site']==site and r['kind']=='Объект' and r['started'].startswith(month)]
            cells=[[] for _ in range(days)]
            for r in visits:
                cells[int(r['started'][8:10])-1].append(r['reasons'])
            sheet.append([person,name,*[' / '.join(v) for v in cells],len(visits),
                          *[sum(code in r['reasons'].split(', ') for r in visits) for code in REASONS]])
    log=book.create_sheet('Маршруты')
    log.append(['Менеджер','Занятие','Место','Начало','Конец','Минут за месяц','Причины','Комментарий'])
    for r in rows:
        log.append([r['person'],r['kind'],r['place'],r['started'],r['ended'],round(r['seconds']/60,1),r['reasons'],r['note']])
    for page in book:
        page.freeze_panes='C2'
        for col in page.columns:
            page.column_dimensions[col[0].column_letter].width=min(52,max(7,max(len(str(c.value or '')) for c in col)+3))
            for cell in col:
                if cell.data_type=='f':cell.data_type='s'
            col[0].font=Font(color='FFFFFF',bold=True)
            col[0].fill=PatternFill('solid',fgColor='146965')
    stream=io.BytesIO()
    book.save(stream)
    return base64.b64encode(stream.getvalue()).decode()


def handle(db,uid,p):
    action=p['action']
    if action not in ('work-view','work-export'):
        db.execute('BEGIN IMMEDIATE')
    role=allowed(db,uid)
    owner=role=='Руководитель'
    if role not in (ROLE,'Менеджер','Руководитель'):
        raise PermissionError()
    month=p.get('month') or now()[:7]
    objects=sites(db,uid)
    if action=='work-mark':
        transition(db,uid,p)
    elif action=='work-edit':
        correct(db,uid,p)
    elif action=='work-settings' and owner:
        if p['target'] not in [0,*[r[0] for r in objects]]:
            raise PermissionError()
        plan=int(p['plan'])
        if not 0<=plan<=500:
            raise ValueError('Проверьте план посещений.')
        db.execute('INSERT OR REPLACE INTO work_place VALUES(?,?,?)',(p['target'],clean(p['address'],240),plan))
        objects=sites(db,uid)
    elif action=='work-rate' and owner:
        rate=float(p['rate'])
        if not 0<=rate<=1000000:
            raise ValueError('Проверьте стоимость часа.')
        db.execute('INSERT OR REPLACE INTO work_rate VALUES(?,?,?)',(p['person'],month,rate))
    elif action=='work-access' and owner:
        actor=int(p['person'])
        if allowed(db,actor)!=ROLE:
            raise PermissionError()
        chosen=set(p['targets'])
        if not chosen<={r[0] for r in objects}:
            raise PermissionError()
        if active(db,actor) and not chosen:
            raise ValueError('Сначала завершите рабочий день сотрудника.')
        db.execute('DELETE FROM grants WHERE uid=? AND role=?',(actor,ROLE))
        db.executemany('INSERT INTO grants VALUES(?,?,?)',[(actor,i,ROLE) for i in chosen])
        db.execute('DELETE FROM mobile_keys WHERE uid=?',(actor,))
    elif action=='work-link' and (owner or role=='Менеджер'):
        entry=p['entry']
        row=db.execute("SELECT site,reasons,substr(started,1,10) FROM work_log WHERE id=? AND kind='Объект' AND (actor=? OR ?)",(entry,uid,owner)).fetchone()
        if not row or row[0] not in {r[0] for r in objects}:
            raise PermissionError()
        if not row or p['code'] not in row[1].split(', ') or [p['code'],p['ref']] not in [v[:2] for v in related(db,row[0],row[2])]:
            raise ValueError('Уточните объект и операцию.')
        db.execute('INSERT OR IGNORE INTO work_link VALUES(?,?,?)',(entry,p['code'],p['ref']))
    elif action not in ('work-view','work-export'):
        raise PermissionError()
    rows=report(db,uid,owner,month)
    if action=='work-export':
        return export(rows,objects,month)
    current=active(db,uid)
    last=db.execute('SELECT coalesce(max(id),0) FROM work_log WHERE actor=?',(uid,)).fetchone()[0]
    office=db.execute('SELECT address FROM work_place WHERE site=0').fetchone()
    result=dict(rows=rows,objects=objects,reasons=REASONS,month=month,current=current,version=[last,bool(current)],
                role=role,uid=uid,vendors=vendors(db),office=office[0] if office else '',now=now())
    if owner:
        result['rates']=dict(db.execute('SELECT actor,rate FROM work_rate WHERE month=?',(month,)))
        result['team']=db.execute("""SELECT g.uid,coalesce(a.name,cast(g.uid AS TEXT)),g.role,g.site FROM grants g
            LEFT JOIN access_requests a ON a.user_id=g.uid WHERE g.role IN ('Менеджер',?)""",(ROLE,)).fetchall()
    if owner or role=='Менеджер':
        for r in rows:
            if r['site'] in {o[0] for o in objects} and {'Р','О'} & set(r['reasons'].split(', ')):
                r['options']=related(db,r['site'],r['started'][:10])
    return result


def related(db,site,day):
    repairs=db.execute("""SELECT r.id,e.number,r.problem FROM equipment_repair r JOIN equipment e ON e.id=r.asset
      WHERE r.site=? AND r.broken<=? AND (coalesce(r.fixed,'')='' OR r.fixed>=?)""",(site,day,day))
    moves=db.execute("""SELECT t.id,t.item,t.qty FROM transfers t JOIN objects o ON o.name=t.dst
      WHERE o.id=? AND t.src<>'' AND date(t.created,'+3 hours')=?""",(site,day))
    return [['Р',i,f'{n} · {problem}'] for i,n,problem in repairs]+[['О',i,f'{name} · {q}'] for i,name,q in moves]


def remind(db,send):
    stamp=now()
    if not '19:00'<=stamp[11:16]<'20:00':
        return
    for i,uid in db.execute("SELECT id,actor FROM work_log WHERE ended IS NULL AND reminded=0 AND started<?",(stamp[:10]+' 17:00',)).fetchall():
        if allowed(db,uid) in (ROLE,'Менеджер','Руководитель'):
            send(uid,'Рабочий день ещё открыт. Если вы уже закончили, откройте «Мой рабочий день» и завершите его.')
            with db:db.execute('UPDATE work_log SET reminded=1 WHERE id=?',(i,))
