import workday
import hashlib
import secrets
import time


def hours(role):
    return 72 if role=='Клинер' else 24


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS invite_sites(invite INTEGER,site INTEGER,PRIMARY KEY(invite,site))')
    db.execute('CREATE TABLE IF NOT EXISTS staff_invites(id INTEGER PRIMARY KEY,digest TEXT UNIQUE,role TEXT,site INTEGER,expires REAL,claim INTEGER,name TEXT,approved INTEGER DEFAULT 0)')


def redeem(db,uid,name,code):
    digest=hashlib.sha256(code.lower().encode()).hexdigest()
    with db:
        db.execute('BEGIN IMMEDIATE')
        invite=db.execute('SELECT id,role,site FROM staff_invites WHERE digest=? AND expires>? AND approved=0 AND (claim IS NULL OR claim=?)',(digest,time.time(),uid)).fetchone()
        if not invite:
            return 'Код использован или истёк.'
        return grant_invite(db,invite,uid,name)


def grant_invite(db,invite,uid,name):
    number,role,site=invite
    old=db.execute('SELECT role,site FROM grants WHERE uid=?',(uid,)).fetchall()
    if any(r!=role or (role=='Клинер' and obj!=site) for r,obj in old) or db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
        return 'У аккаунта уже есть другое назначение. Обратитесь к руководителю.'
    if role=='Клинер':
        db.execute("DELETE FROM grants WHERE role='Клинер' AND site=? AND uid<>?",(site,uid))
        db.execute("UPDATE staff_invites SET expires=0 WHERE role='Клинер' AND site=? AND approved=0 AND id<>?",(site,number))
    db.execute('INSERT OR IGNORE INTO access_requests VALUES(?,?)',(uid,name))
    db.execute('INSERT OR IGNORE INTO grants VALUES(?,?,?)',(uid,site,role))
    if role in ('Менеджер',workday.ROLE):
        db.execute('INSERT OR IGNORE INTO grants SELECT ?,site,? FROM invite_sites WHERE invite=?',(uid,role,number))
    db.execute('UPDATE staff_invites SET approved=1,claim=?,name=? WHERE id=?',(uid,name,number))
    return 'Доступ открыт. Напишите «Меню», чтобы начать работу.'


def finish_pending(db):
    with db:
        db.execute('BEGIN IMMEDIATE')
        for number,role,site,uid,name in db.execute('SELECT id,role,site,claim,name FROM staff_invites WHERE approved=0 AND claim IS NOT NULL AND expires>?',(time.time(),)).fetchall():
            grant_invite(db,(number,role,site),uid,name)


def view(db,sites,route,uid):
    parts=route.split(':')
    action=parts[1] if len(parts)>1 else ''
    num=int(parts[2]) if len(parts)>2 and parts[2].isdigit() else 0
    names=dict(sites)
    if action in ('visitor','issuev'):
        sites=[r[:2] for r in workday.sites(db,uid)]
        names=dict(sites)
        if not sites:
            return 'Нет объектов для назначения.',[('К сотрудникам','staff')]
    if action in ('clean','manager','demo','visitor'):
        page=min(num,(len(sites)-1)//8)
        dest={'clean':'issuec','manager':'issuem','demo':'preview','visitor':'issuev'}[action]
        buttons=[(n,f'staff:{dest}:{i}') for i,n in sites[8*page:8*page+8]]
        if page: buttons.append(('Назад',f'staff:{action}:{page-1}'))
        if (page+1)*8<len(sites): buttons.append(('Дальше',f'staff:{action}:{page+1}'))
        return 'Выберите объект',buttons
    if action in ('issuec','issuem','issuev') and num in names:
        code=secrets.token_hex(6)
        role={'issuec':'Клинер','issuem':'Менеджер','issuev':workday.ROLE}[action]
        with db:
            if role=='Клинер':
                db.execute("UPDATE staff_invites SET expires=0 WHERE role=? AND site=? AND approved=0",(role,num))
            db.execute('INSERT INTO staff_invites(digest,role,site,expires) VALUES(?,?,?,?)',(hashlib.sha256(code.encode()).hexdigest(),role,num,time.time()+3600*hours(role)))
        return f'{workday.title(role)} · {names[num]}\nПередайте сотруднику эту команду для личного чата с ботом. Код действует {hours(role)} ч.\n\n/код {code}', [('К сотрудникам','staff')]
    if action in ('preview','sample') and num in names:
        if action=='preview':
            return f'Просмотр · Клинер · {names[num]}',[('Заявка на следующий месяц',f'staff:sample:{num}')]
        cats=db.execute("SELECT COALESCE(NULLIF(c.category,''),'Уточнить'),COUNT(*) FROM opening_stock s JOIN catalog c ON c.official_name=s.item WHERE s.site=? GROUP BY 1 ORDER BY 1",(names[num],)).fetchall()
        return 'Ассортимент для заявки · '+names[num]+'\n'+'\n'.join(f'{c}: {n}' for c,n in cats),[('Назад',f'staff:preview:{num}')]
    buttons=[('Код для клинера','staff:clean:0'),('Код для старшего менеджера','staff:manager:0'),('Код для менеджера объектов','staff:visitor:0'),('Посмотреть кабинет клинера','staff:demo:0')]
    return 'Сотрудники · приглашения',buttons



def cabinet(db,uid,sites,p):
    owner=bool(db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone())
    if not owner:
        allowed={s for s, in db.execute("SELECT site FROM grants WHERE uid=? AND role='Менеджер'",(uid,))}
        sites=[(s,n) for s,n in sites if s in allowed]
        if not sites or (p['action']=='staff-create' and p['role']!='Клинер'): raise PermissionError()
    names=dict(sites);result={}
    if p['action']=='staff-create':
        role=p['role']; ids=sorted({int(x) for x in p['sites']})
        if role==workday.ROLE and not set(ids)<={r[0] for r in workday.sites(db,uid)}:
            raise ValueError('Выберите только объекты обслуживания, без офиса и машин.')
        if role not in ('Менеджер','Клинер',workday.ROLE) or not ids or not set(ids)<=names.keys() or (role=='Клинер' and len(ids)!=1):
            raise ValueError('Выберите роль и объекты. Для клинера нужен один объект.')
        code=secrets.token_hex(6)
        if role=='Клинер':
            db.execute("UPDATE staff_invites SET expires=0 WHERE role=? AND site=? AND approved=0",(role,ids[0]))
        i=db.execute('INSERT INTO staff_invites(digest,role,site,expires) VALUES(?,?,?,?)',(hashlib.sha256(code.encode()).hexdigest(),role,ids[0],time.time()+3600*hours(role))).lastrowid
        db.executemany('INSERT INTO invite_sites VALUES(?,?)',[(i,x) for x in ids])
        result['code']='/код '+code
    result['pending']=[]
    for i,name,role,site,claim in db.execute('SELECT id,name,role,site,claim FROM staff_invites WHERE approved=0 AND expires>? ORDER BY id DESC',(time.time(),)):
        ids={site}|{x for x, in db.execute('SELECT site FROM invite_sites WHERE invite=?',(i,))}
        if not ids<=names.keys() or (not owner and role!='Клинер'):continue
        result['pending'].append((i,name,role,[names[x] for x in sorted(ids)],claim))
    result['assigned']=db.execute('SELECT coalesce(a.name,cast(g.uid as text)),g.role,o.name FROM grants g JOIN objects o ON o.id=g.site LEFT JOIN access_requests a ON a.user_id=g.uid ORDER BY 1,3').fetchall()
    if not owner:result['assigned']=[row for row in result['assigned'] if row[1]=='Клинер' and row[2] in names.values()]
    return result
