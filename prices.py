import re


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS invoice_terms(invoice INTEGER PRIMARY KEY,supplier TEXT,document_date TEXT);
    CREATE TABLE IF NOT EXISTS market_quotes(supplier TEXT,item TEXT,seller TEXT,day TEXT,unit_kopecks INTEGER,url TEXT,
      PRIMARY KEY(supplier,item,seller,day,url));
    ''')


def report(db,uid,period):
    if not db.execute("SELECT 1 FROM owner WHERE uid=? UNION ALL SELECT 1 FROM grants WHERE uid=? AND role='Менеджер'",(uid,uid)).fetchone(): raise PermissionError()
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',period): raise ValueError('Выберите месяц')
    rows=db.execute('''WITH grouped AS (
      SELECT substr(t.document_date,1,7) period,t.supplier,r.name,sum(r.ordered) qty,sum(r.total_kopecks) total,
        1.0*sum(r.total_kopecks)/sum(r.ordered) price FROM receipt_draft r JOIN invoice_terms t ON t.invoice=r.invoice
        GROUP BY 1,2,3), history AS (
      SELECT *,lag(price) OVER w previous,lag(period) OVER w previous_month FROM grouped
      WINDOW w AS (PARTITION BY supplier,name ORDER BY period))
      SELECT supplier,name,qty,total,price,previous,previous_month FROM history WHERE period=? ORDER BY supplier,name''',(period,)).fetchall()
    result=[]
    for supplier,name,qty,total,price,previous,old_month in rows:
        quotes=db.execute('''SELECT seller,day,unit_kopecks,url FROM market_quotes q WHERE supplier=? AND item=?
            AND day=(SELECT max(day) FROM market_quotes x WHERE x.supplier=q.supplier AND x.item=q.item AND x.seller=q.seller AND x.url=q.url AND x.day<date(?,'+1 month'))
            ORDER BY unit_kopecks''',(supplier,name,period+'-01')).fetchall()
        result.append(dict(supplier=supplier,name=name,qty=qty,total=total,price=price,previous=previous,old_month=old_month,quotes=quotes))
    return result
