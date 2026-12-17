from calendar import monthrange
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

STEPS={'clean':'Подать заявку','summary':'Согласовать сводную заявку','buy':'Провести закупку','deliver':'Развезти закупку','count':'Провести инвентаризацию'}


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS deadlines(site INTEGER,period TEXT,step TEXT,day TEXT,PRIMARY KEY(site,period,step));
    CREATE TABLE IF NOT EXISTS schedule_versions(site INTEGER,period TEXT,PRIMARY KEY(site,period));
    INSERT OR IGNORE INTO schedule_versions SELECT DISTINCT site,period FROM deadlines;
    CREATE TABLE IF NOT EXISTS deadline_notices(site INTEGER,period TEXT,step TEXT,day TEXT,uid INTEGER,offset INTEGER,
      PRIMARY KEY(site,period,step,day,uid,offset));
    ''')


def shift(day,months):
    year,month=divmod(day.year*12+day.month-1+months,12)
    return date(year,month+1,min(day.day,monthrange(year,month+1)[1]))


def distance(first,last):
    return (last.year-first.year)*12+last.month-first.month


def schedule(db,site,period):
    source=db.execute('SELECT max(period) FROM schedule_versions WHERE site=? AND period<=?',(site,period)).fetchone()[0]
    if not source:return {}
    months=distance(date.fromisoformat(source+'-01'),date.fromisoformat(period+'-01'))
    return {step:shift(date.fromisoformat(day),months).isoformat() for step,day in db.execute('SELECT step,day FROM deadlines WHERE site=? AND period=?',(site,source))}


def upcoming(db,sites,start,end):
    result=[]
    for site,name in sites:
        for period,step,value in db.execute('SELECT period,step,day FROM deadlines WHERE site=?',(site,)):
            original=date.fromisoformat(value)
            for months in range(max(0,distance(original,start)),distance(original,end)+1):
                day=shift(original,months)
                if start<=day<=end:
                    target=shift(date.fromisoformat(period+'-01'),months).isoformat()[:7]
                    latest=db.execute('SELECT max(period) FROM schedule_versions WHERE site=? AND period<=?',(site,target)).fetchone()[0]
                    if latest==period:result.append((site,target,step,day.isoformat(),name))
    return sorted(result,key=lambda r:(r[3],r[4],r[2]))


def form(db,sites,p):
    site=int(p['site']);period=p['period']
    if site not in dict(sites): raise PermissionError()
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',period): raise ValueError('Выберите месяц')
    if p['action']=='deadlines-save':
        dates=p['dates']
        db.execute('INSERT OR IGNORE INTO schedule_versions VALUES(?,?)',(site,period))
        if set(dates)!=set(STEPS): raise ValueError('Заполните форму заново.')
        for key,value in dates.items():
            if value: date.fromisoformat(value)
            db.execute('DELETE FROM deadlines WHERE site=? AND period=? AND step=?',(site,period,key))
            if value: db.execute('INSERT INTO deadlines VALUES(?,?,?,?)',(site,period,key,value))
    return schedule(db,site,period)


def notify(db,today,send):
    tomorrow=today+timedelta(days=1)
    rows=[(site,period,step,day,uid,name)
          for site,period,step,day,name in upcoming(db,db.execute('SELECT id,name FROM objects').fetchall(),today,tomorrow)
          for uid, in db.execute('SELECT uid FROM grants WHERE site=? AND role=?',(site,'Клинер' if step=='clean' else 'Менеджер'))]
    for site,period,step,day,uid,name in rows:
        offset=int(day==tomorrow.isoformat());key=(site,period,step,day,uid,offset)
        if db.execute('SELECT 1 FROM deadline_notices WHERE site=? AND period=? AND step=? AND day=? AND uid=? AND offset=?',key).fetchone():continue
        when='завтра' if offset else 'сегодня'
        try:send(uid,f'{name} · {period}\nНапоминание на {when}, {date.fromisoformat(day):%d.%m}: {STEPS[step].lower()}.')
        except (RuntimeError,OSError) as exc:
            print('Доставка отложена:',type(exc).__name__);continue
        with db: db.execute('INSERT OR IGNORE INTO deadline_notices VALUES(?,?,?,?,?,?)',key)


if __name__=='__main__':
    from max_pilot import api
    now=datetime.now(ZoneInfo('Europe/Moscow'))
    if 9<=now.hour<21:
        with sqlite3.connect(Path(__file__).with_name('inventory.sqlite3')) as db:
            init(db)
            notify(db,now.date(),lambda uid,text:api('POST',f'/messages?user_id={uid}',{'text':text}))
