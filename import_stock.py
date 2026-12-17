"""Загрузка начальной ведомости после сверки строк и колонок."""
import hashlib
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook


def quantities(cells):
    return tuple(Decimal(str(v if v is not None else 0)) for v in cells)


def run(path):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(book.active.values)
    finally:
        book.close()
    cols = list(range(4, len(rows[0]), 3))
    if rows[-1][0] != 'Итого' or rows[0][1] != 'Итого по всем складам':
        raise ValueError('Неизвестный формат')
    sites = [rows[0][c] for c in cols]
    if not all(sites) or len(set(sites)) != len(cols):
        raise ValueError('Проверить названия объектов')
    for c in [1, *cols]:
        if rows[1][c:c+3] != ('Остаток', 'Резерв', 'Свободно'):
            raise ValueError('Проверить колонки')
    for c in range(1, len(rows[0])):
        total = sum(quantities(r[c:c+1])[0] for r in rows[3:-1])
        if not total == quantities(rows[-1][c:c+1])[0] == quantities(rows[2][c:c+1])[0]:
            raise ValueError(f'Расхождение колонки {c+1}')
    db = sqlite3.connect(Path(__file__).with_name('inventory.sqlite3'))
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS objects(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS catalog(id INTEGER PRIMARY KEY,short_name TEXT NOT NULL,official_name TEXT UNIQUE NOT NULL,category TEXT NOT NULL,unit TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS opening_source(digest TEXT PRIMARY KEY, filename TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS opening_stock(site TEXT,item TEXT,quantity NUMERIC,reserved NUMERIC,available NUMERIC,source_row INTEGER,PRIMARY KEY(site,item))')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if db.execute('SELECT 1 FROM opening_source WHERE digest=?',(digest,)).fetchone():
            return
        if db.execute('SELECT 1 FROM opening_source').fetchone():
            raise ValueError('Начальная ведомость уже загружена')
        db.execute('INSERT INTO opening_source VALUES(?,?)',(digest,path.name))
        db.executemany('INSERT INTO objects(name) VALUES(?) ON CONFLICT(name) DO NOTHING',[(s,) for s in sites])
        for n,r in enumerate(rows[3:-1],4):
            name = r[0]
            blocks = [quantities(r[c:c+3]) for c in cols]
            if not name or tuple(map(sum,zip(*blocks))) != quantities(r[1:4]):
                raise ValueError(f'Проверить строку {n}')
            db.execute("INSERT INTO catalog(short_name,official_name,category,unit) VALUES(?,?,'','') ON CONFLICT(official_name) DO NOTHING",(name,name))
            for site,(q,res,free) in zip(sites,blocks):
                if q-res != free:
                    raise ValueError(f'Проверить резерв в строке {n}')
                if any((q,res,free)):
                    db.execute('INSERT INTO opening_stock VALUES(?,?,?,?,?,?)',(site,name,str(q),str(res),str(free),n))
    print(db.execute('SELECT COUNT(*),SUM(quantity),SUM(reserved),SUM(available) FROM opening_stock').fetchone())
    print(len(sites),len(rows)-4)
    db.close()


if __name__ == '__main__':
    run(Path(sys.argv[1]))
