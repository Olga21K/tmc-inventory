"""Сверка пар строк сумма/количество с базовой ведомостью."""
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path
from openpyxl import load_workbook


def load(db,path):
    book=load_workbook(path,data_only=True,read_only=True)
    try:
        rows=list(book.active.values)
    finally:
        book.close()
    sites=dict(db.execute('SELECT name,id FROM objects'))
    stock={(s,n):Decimal(str(q)) for s,n,q in db.execute('SELECT site,item,quantity FROM opening_stock')}
    values=[]; totals={}; seen=set()
    def cents(v):
        x=Decimal(str(v or 0))*100
        if x!=x.to_integral_value(): raise ValueError('Дробные копейки')
        return int(x)
    if rows[-2][0]!='Итого' or rows[0][1:]!=('Начальный остаток','Приход','Расход','Конечный остаток'):
        raise ValueError('Неизвестный формат')
    for i in range(3,len(rows)-2,2):
        name,opening,inc,out,closing=rows[i]
        qty=rows[i+1][-1]
        if inc or out or opening!=closing: raise ValueError('В ведомости есть движения')
        if name in sites:
            site=name;totals[site]=cents(closing);continue
        key=(site,name)
        if key in seen or Decimal(str(qty or 0))!=stock.get(key,0): raise ValueError(key)
        seen.add(key)
        values.append((sites[site],name,qty,cents(closing),i+1))
    if not stock.keys()<=seen or set(totals)!=set(sites): raise ValueError('Неполное покрытие')
    for s,k in totals.items():
        if sum(v[3] for v in values if v[0]==sites[s])!=k: raise ValueError(s)
    if sum(totals.values())!=cents(rows[-2][-1]): raise ValueError('Расхождение итога')
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS opening_values(site INTEGER,item TEXT,qty NUMERIC,kopecks INTEGER,source_row INTEGER,PRIMARY KEY(site,item))')
        for row in values:
            old=db.execute('SELECT qty,kopecks FROM opening_values WHERE site=? AND item=?',row[:2]).fetchone()
            if old and old!=row[2:4]: raise ValueError('Оценка уже отличается')
            db.execute('INSERT OR IGNORE INTO opening_values VALUES(?,?,?,?,?)',row)
    print(len(values),sum(totals.values()),[(s,n) for s,n in seen-stock.keys()])


if __name__=='__main__':
    load(sqlite3.connect(Path(__file__).with_name('inventory.sqlite3')),sys.argv[1])
