import deadlines
from datetime import date, datetime
from zoneinfo import ZoneInfo


def overview(db,uid,sites):
    day=datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()
    period=day[:7]; ids=[i for i,_ in sites]; marks=','.join('?' for _ in ids)
    def scoped(sql,*args):
        return db.execute(sql.replace('SITES',marks),[*ids,*args])
    out=dict(period=period,objects=len(ids),
      counts=scoped('SELECT count(*) FROM counts WHERE site IN (SITES) AND closed_at IS NULL').fetchone()[0],
      requests=scoped('SELECT count(*) FROM cleaner_sent c WHERE site IN (SITES) AND month>=? AND NOT EXISTS(SELECT 1 FROM cleaner_taken t WHERE t.site=c.site AND t.month=c.month) AND NOT EXISTS(SELECT 1 FROM submitted_requests t WHERE t.site=c.site AND t.month=c.month)',period).fetchone()[0],
      due=[(name,step,value) for _,_,step,value,name in deadlines.upcoming(db,sites,date.fromisoformat(day),deadlines.shift(date.fromisoformat(day),12))[:3]])
    out['incoming']=scoped("""SELECT o.name,c.month,coalesce(a.name,cast(c.author as text)),k.short_name,l.qty,l.unit
        FROM cleaner_sent c JOIN objects o ON o.id=c.site
        JOIN cleaner_lines l ON l.site=c.site AND l.month=c.month JOIN catalog k ON k.id=l.item
        LEFT JOIN access_requests a ON a.user_id=c.author WHERE c.site IN (SITES) AND c.month>=?
        AND NOT EXISTS(SELECT 1 FROM cleaner_taken t WHERE t.site=c.site AND t.month=c.month)
        AND NOT EXISTS(SELECT 1 FROM submitted_requests t WHERE t.site=c.site AND t.month=c.month)
        ORDER BY o.name,c.month,k.short_name""",period).fetchall()
    if db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone():
        out['balance']=db.execute('SELECT sum(kopecks) FROM opening_values').fetchone()[0]
        out['plan'],out['planned']=db.execute('SELECT sum(kopecks),count(*) FROM material_plan WHERE month=?',(period,)).fetchone()
        out['actual']=db.execute("SELECT sum(kopecks) FROM object_expense WHERE substr(day,1,7)=? AND kind='Материалы'",(period,)).fetchone()[0]
    return out
