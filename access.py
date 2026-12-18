import hashlib
import hmac
import html
import time


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS grants(uid INTEGER,site INTEGER,role TEXT,PRIMARY KEY(uid,site))')
    db.execute('CREATE TABLE IF NOT EXISTS owner(uid INTEGER PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS activation(uid INTEGER PRIMARY KEY,digest TEXT,expires REAL)')


def scopes(db, uid):
    if db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
        return [('Руководитель', name) for name, in db.execute('SELECT name FROM objects ORDER BY name')]
    return db.execute('SELECT role,name FROM grants JOIN objects ON objects.id=grants.site WHERE uid=? ORDER BY name',(uid,)).fetchall()


def activate(db, uid, code):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT digest FROM activation WHERE uid=? AND expires>?',(uid,time.time())).fetchone()
        if not row or not hmac.compare_digest(row[0],hashlib.sha256(code.encode()).hexdigest()):
            return False
        db.execute('INSERT OR IGNORE INTO owner VALUES(?)',(uid,))
        db.execute('DELETE FROM activation WHERE uid=?',(uid,))
    return True


def assign(db, data):
    uid = int(data['uid'][0])
    role = data['role'][0]
    sites = set(map(int,data.get('site',[])))
    if not db.execute('SELECT 1 FROM access_requests WHERE user_id=?',(uid,)).fetchone():
        raise ValueError()
    if role not in ('Менеджер','Менеджер объектов','Клинер','Отозвать') or (role == 'Клинер' and len(sites)!=1) or (role in ('Менеджер','Менеджер объектов') and not sites):
        raise ValueError()
    if not sites.issubset({i for i, in db.execute('SELECT id FROM objects')}):
        raise ValueError()
    with db:
        db.execute('DELETE FROM grants WHERE uid=?',(uid,))
        if role != 'Отозвать':
            db.executemany('INSERT INTO grants VALUES(?,?,?)',[(uid,s,role) for s in sites])


def form(db, uid, token):
    current = scopes(db,uid)
    if current and current[0][0]=='Руководитель':
        return '<p>Руководитель</p>'
    selected = {name for _,name in current}
    options = ''.join(f'<option value="{i}" {"selected" if name in selected else ""}>{html.escape(name)}</option>'
                      for i,name in db.execute('SELECT id,name FROM objects ORDER BY name'))
    roles = ''.join(f'<option value="{r}" {"selected" if current and current[0][0]==r else ""}>{"Старший менеджер" if r=="Менеджер" else r}</option>' for r in ('Клинер','Менеджер','Менеджер объектов','Отозвать'))
    return (f'<form method="post" action="/access"><input type="hidden" name="token" value="{token}">'
            f'<input type="hidden" name="uid" value="{uid}"><label>Роль <select name="role" onchange="this.form.querySelector(&quot;span&quot;).hidden=this.selectedIndex%3===0">{roles}</select></label>'
            f'<span {"hidden" if not current or current[0][0]=="Клинер" else ""}>'
            '<button type="button" onclick="for(const o of this.form.elements.site.options)o.selected=true">Выбрать все объекты</button>'
            '<button type="button" onclick="this.form.elements.site.selectedIndex=-1">Снять выбор</button></span>'
            f'<label> Объекты <select multiple name="site">{options}</select></label><button>Сохранить доступ</button></form>')
