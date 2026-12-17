"""Локальный прототип кабинета и предварительной проверки ведомостей."""
import argparse
import html
import json
import sqlite3
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs
import secrets
import access



def preview(path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    groups = []
    try:
        for sheet in book:
            rows = iter(sheet.values)
            first = next(rows, ())
            second = next(rows, ())
            if first[:1] != ('Структурная единица',) or second[6:7] != ('Конечный остаток',):
                raise ValueError(f'{sheet.title}: неизвестная структура шапки')
            group = None
            for number, row in enumerate(rows, 3):
                name = str(row[0] or '').strip()
                if not name or name.casefold() == 'итого':
                    continue
                if not name.startswith(',') and row[1] is None:
                    group = dict(object=name, sheet=sheet.title, declared=row[6], items=[])
                    groups.append(group)
                    continue
                if group is None:
                    raise ValueError(f'{sheet.title}, строка {number}: не определён объект')
                group['items'].append(dict(row=number, name=name.lstrip(', '), quantity=row[6],
                                           unit_cost=row[1], closing_cost=row[14]))
        for group in groups:
            quantities = [item['quantity'] for item in group['items']]
            group['quantity_matches'] = (all(isinstance(q, (float, int)) for q in quantities)
                and sum(Decimal(str(q)) for q in quantities) == Decimal(str(group['declared'])))
        return groups
    finally:
        book.close()


def serve():
    db = sqlite3.connect(Path(__file__).with_name('inventory.sqlite3'))
    db.execute('CREATE TABLE IF NOT EXISTS objects (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS catalog (
        id INTEGER PRIMARY KEY, short_name TEXT NOT NULL, official_name TEXT UNIQUE NOT NULL,
        category TEXT NOT NULL, unit TEXT NOT NULL)''')
    form_token = secrets.token_urlsafe(32)
    access.init(db)
    fields = {'short_name': 'Название для клинера', 'official_name': 'Учётное название',
              'category': 'Категория', 'unit': 'Единица измерения'}

    class Cabinet(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path not in ('/catalog','/access'):
                return self.send_error(404)
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 16384:
                    return self.send_error(413)
                data = parse_qs(self.rfile.read(size).decode())
                if data.get('token') != [form_token]:
                    return self.send_error(403)
                if self.path == '/access':
                    access.assign(db,data)
                    self.send_response(303)
                    self.send_header('Location','/')
                    self.end_headers()
                    return
                values = [data[key][0].strip() for key in fields]
                if not all(0 < len(value) <= 200 for value in values):
                    return self.send_error(400)
                with db:
                    db.execute('INSERT INTO catalog(short_name,official_name,category,unit) VALUES(?,?,?,?)', values)
            except (ValueError, KeyError):
                return self.send_error(400)
            except sqlite3.IntegrityError:
                return self.send_error(409, 'Item already exists')
            self.send_response(303)
            self.send_header('Location', '/')
            self.end_headers()

        def do_GET(self):
            if self.path != '/':
                self.send_error(404)
                return
            names = [html.escape(name) for name, in db.execute('SELECT name FROM objects ORDER BY name')]
            content = ('<ul>' + ''.join('<li>' + n + '</li>' for n in names) + '</ul>'
                       if names else '<p>Объекты появятся после проверки и подтверждения ведомостей.</p>')
            inputs = ''.join(f'<p><label>{label}<br><input required maxlength="200" name="{key}"></label></p>'
                             for key, label in fields.items())
            catalog = ''.join('<tr>' + ''.join('<td>' + html.escape(v) + '</td>' for v in row) + '</tr>'
                              for row in db.execute('SELECT short_name,official_name,category,unit FROM catalog ORDER BY short_name'))
            content += ('</section><section><h2>Справочник ТМЦ</h2><table><tr>' +
                        ''.join(f'<th>{v}</th>' for v in fields.values()) + '</tr>' + catalog +
                        '</table><details><summary>Добавить позицию</summary><form method="post" action="/catalog">' +
                        f'<input type="hidden" name="token" value="{form_token}">' + inputs +
                        '<button>Сохранить</button></form></details>')
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='opening_stock'").fetchone():
                content += '</section><section><h2>Начальные остатки по объектам</h2>'
                for (site,) in db.execute('SELECT name FROM objects ORDER BY name'):
                    content += '<details><summary>' + html.escape(site) + '</summary><table><tr><th>ТМЦ</th><th>Остаток</th><th>Резерв</th><th>Свободно</th></tr>'
                    for row in db.execute('SELECT item,quantity,reserved,available FROM opening_stock WHERE site=? ORDER BY item',(site,)):
                        content += '<tr>' + ''.join('<td>' + html.escape(str(v)) + '</td>' for v in row) + '</tr>'
                    content += '</table></details>'
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='access_requests'").fetchone():
                content += '</section><section><h2>Запросы доступа из MAX</h2>'
                for uid, name in db.execute('SELECT user_id,name FROM access_requests ORDER BY user_id'):
                    content += '<p>' + html.escape(name) + ' · MAX ID ' + str(uid) + '</p>'
                    content += access.form(db,uid,form_token)
            page = ('<!doctype html><html lang="ru"><meta charset="utf-8"><title>Учёт ТМЦ</title>'
                    '<style>body{font:18px system-ui;background:#f4f6f3;color:#193529;'
                    'max-width:900px;margin:64px auto;padding:24px}section{background:white;'
                    'padding:24px;border-radius:12px}</style><main><h1>Учёт ТМЦ</h1>'
                    '<section><h2>Объекты</h2>' + content + '</section></main></html>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    with HTTPServer(('127.0.0.1', 8080), Cabinet) as server:
        server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview', type=Path, help='Проверить ведомость без записи в базу')
    args = parser.parse_args()
    if args.preview:
        print(json.dumps(preview(args.preview), ensure_ascii=False, indent=2))
    else:
        serve()
