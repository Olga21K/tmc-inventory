import io
import re
import sqlite3
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from collections import defaultdict
import equipment
from openpyxl.worksheet.hyperlink import Hyperlink


def prepare(sheet, title, note, headers, widths):
    sheet.append([title])
    sheet.append([note])
    for row in (1, 2):
        sheet.merge_cells(start_row=row, start_column=1,end_row=row,end_column=len(headers))
    sheet.append(headers)
    sheet['A1'].font = Font(size=16,bold=True,color='12585A')
    sheet['A2'].font = Font(italic=True,color='506267')
    sheet.row_dimensions[1].height = 29
    for cell,width in zip(sheet[3],widths):
        cell.fill = PatternFill('solid',fgColor='176D70')
        cell.font = Font(color='FFFFFF',bold=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = 'B4'
    sheet.sheet_view.showGridLines = False


def build(db):
    # All sheets describe the same database snapshot, including concurrent receipts.
    db.execute('SAVEPOINT report_snapshot')
    try:
        book = _workbook(db)
    finally:
        db.execute('RELEASE report_snapshot')
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _workbook(db):
    period = equipment.today().isoformat()[:7]
    book = Workbook()
    summary = book.active
    summary.title = 'Сводка'
    labels = ['Материалы','Ремонт','Амортизация']
    money = [label+', ₽' for label in labels]+['Остаточная стоимость, ₽']
    note = f'{period}. Суммы по известным данным. Пусто — нет данных. Остатки на момент выгрузки.'
    prepare(summary,'Учёт ТМЦ · отчёт руководителя',note,
            ['Объект / склад','Позиций с остатком',*money,'Техника без оценки, шт.'],[42,24,20,20,22,28,28])
    costs = defaultdict(dict)
    entries = db.execute('SELECT site,day,kind,kopecks,basis,item,quantity FROM object_expense WHERE substr(day,1,7)=?',(period,)).fetchall()+equipment.entries(db,period)
    for site,day,kind,amount,basis,item,quantity in entries:
        row=costs[site].setdefault(item or 'Без наименования',{})
        row[kind]=row.get(kind,0)+amount
    assets = book.create_sheet('Техника')
    prepare(assets,'Техника по инвентарным номерам',note,['Объект','Оборудование','Инв. №','Начало эксплуатации','Срок, мес.','Стоимость, ₽','Амортизация, ₽','Остаточная стоимость, ₽'],[40,50,22,25,15,22,22,30])
    for site,name in db.execute('SELECT id,name FROM objects ORDER BY name'):
        title=f'{site} '+re.sub(r'[\\/?:*\[\]]',' ',name)
        tab=book.create_sheet(title[:31])
        prepare(tab,name,note,['Наименование по учёту','Ед. изм.','Остаток',*money,'Техника без оценки, шт.'],[52,16,16,20,20,22,30,28])
        stock={n:(u,q,category) for n,u,q,category in db.execute('SELECT s.item,c.unit,s.quantity,c.category FROM current_stock s LEFT JOIN catalog c ON c.official_name=s.item WHERE s.site=?',(name,))}
        amounts=costs[site]
        missing=defaultdict(int)
        registered=defaultdict(int)
        for (item,official) in db.execute('SELECT DISTINCT c.id,c.official_name FROM equipment e JOIN catalog c ON c.id=e.item WHERE e.site=?',(site,)):
            for asset in equipment.cards(db,site,item):
                _,number,start,months,price,monthly,residual,*_=asset
                assets.append([name,official,number,start,months,*[v/100 if v is not None else None for v in (price,monthly,residual)]])
                row=amounts.setdefault(official,{})
                registered[official]+=1
                if residual is None:missing[official]+=1
                else:row['Остаток']=row.get('Остаток',0)+residual
                if monthly==0:row.setdefault('Амортизация',0)
        totals={}
        for item in sorted(set(stock)|set(amounts)):
            unit,q,category=stock.get(item,(None,None,None))
            if category=='Оборудование':missing[item]+=max(0,(q or 0)-registered[item])
            numbers=amounts.get(item,{})
            values=[]
            for key in [*labels,'Остаток']:
                amount=numbers.get(key)
                values.append(None if amount is None else amount/100)
                if amount is not None:totals[key]=totals.get(key,0)+amount
            tab.append([item,unit,q,*values,missing[item] or None])
        tab.auto_filter.ref=f'A3:H{tab.max_row}'
        summary.append([name,sum(bool(q) for _,q,_ in stock.values()),*[totals[k]/100 if k in totals else None for k in [*labels,'Остаток']],sum(missing.values())])
        link=summary.cell(summary.max_row,1)
        link.hyperlink=Hyperlink(ref=link.coordinate,location="'"+tab.title.replace("'","''")+"'!A1")
        link.style='Hyperlink'
    for sheet in book:
        sheet.auto_filter.ref=f'A3:{sheet.cell(3,sheet.max_column).column_letter}{sheet.max_row}'
        for row in sheet.iter_rows(min_row=4):
            for cell in row:
                if isinstance(cell.value,str):
                    cell.data_type='s'
                elif '₽' in str(sheet.cell(3,cell.column).value):
                    cell.number_format='#,##0.00'
    return book


if __name__ == '__main__':
    Path('Отчёт руководителя.xlsx').write_bytes(build(sqlite3.connect('inventory.sqlite3')))
