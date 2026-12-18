import work_chat
import workday
import manager_help
import re
import access
import monthly
import inventory
import mobile
import staff


def screen(db, uid, route):
    rights = access.scopes(db, uid)
    if not rights:
        return {'text': 'Доступ к объектам пока не выдан.', 'attachments': []}
    role = rights[0][0]
    if role==workday.ROLE or ((route=='work' or route.startswith('wd:')) and role in ('Менеджер','Руководитель')):
        return work_chat.screen(db,uid,route)
    with db:
        db.execute('DELETE FROM work_keyboard WHERE actor=?',(uid,))
    allowed = {name for _, name in rights}
    sites = [(i,n) for i,n in db.execute('SELECT id,name FROM objects ORDER BY name') if n in allowed]
    if role in ('Менеджер','Руководитель') and (route=='guide' or re.fullmatch(r'guide-(?:topic|list):\d{1,3}',route or '')):
        return manager_help.screen(db,uid,route)
    choices = []
    title = workday.title(role) + ' · Управление объектами'
    match = re.fullmatch(r'(sites|stock):(\d{1,8})(?::(\d{1,8}))?',route or '')
    order = re.fullmatch(r'(draft|ask|pick|submit|incoming|take):(\d{1,8}):(\d{1,8})',route or '')
    count = re.fullmatch(r'(countstart|countedit|countsame|countbatch|countlist|countreview|countpost):(\d{1,10}):(\d{1,10})',route or '')
    if role=='Руководитель' and (route=='staff' or route.startswith('staff:')):
        title,choices=staff.view(db,sites,route,uid)
    elif count and role in ('Руководитель','Менеджер') and (count[1]!='countstart' or int(count[2]) in dict(sites)):
        title,choices = inventory.view(db,uid,sites,count[1],int(count[2]),int(count[3]))
    elif order and int(order[2]) in dict(sites):
        title,choices = monthly.view(db,uid,sites,route,role=='Клинер')
    elif route == 'report' and role != 'Клинер':
        names = [name for _,name in sites]
        count, lines = db.execute('SELECT COUNT(DISTINCT item),COUNT(*) FROM opening_stock WHERE site IN ('+
                                  ','.join('?' for _ in names)+')',names).fetchone()
        title = f'Отчёт по начальным остаткам\nОбъектов и складов: {len(sites)}\nНаименований ТМЦ: {count}\nСтрок остатков: {lines}'
        choices.append(('Остатки по объектам','sites:0'))
        if role == 'Руководитель':
            choices.insert(0,('Скачать Excel по всем объектам','excel'))
    elif match and match[1]=='sites':
        page = min(int(match[2]), (len(sites)-1)//8)
        title = f'Выберите объект · {page+1} из {(len(sites)+7)//8}'
        choices.extend((n,f'stock:{i}:0') for i,n in sites[8*page:8*page+8])
        if page:
            choices.append(('← Предыдущие объекты',f'sites:{page-1}'))
        if 8*(page+1)<len(sites):
            choices.append(('Следующие объекты →',f'sites:{page+1}'))
    elif match and match[1]=='stock' and int(match[2]) in dict(sites):
        i = int(match[2])
        name = dict(sites)[i]
        rows = db.execute('SELECT item,quantity FROM current_stock WHERE site=? ORDER BY item',(name,)).fetchall()
        page = min(int(match[3] or 0),max(0,(len(rows)-1)//12))
        title = name+' · Текущие остатки\n'+'\n'.join(f'{item} — {q}' for item,q in rows[page*12:page*12+12])
        if not rows:
            title += 'В ведомости нет ненулевых остатков.'
        if role in ('Менеджер','Руководитель'):
            choices.append(('Провести инвентаризацию',f'countstart:{i}:0'))
            choices.append(('Заявка на следующий месяц',f'draft:{i}:0'))
        if page:
            choices.append(('← Предыдущие позиции',f'stock:{i}:{page-1}'))
        if (page+1)*12<len(rows):
            choices.append(('Следующие позиции →',f'stock:{i}:{page+1}'))
        choices.append(('К списку объектов',f'sites:{sites.index((i,name))//8}'))
    else:
        if role=='Клинер' and sites:
            choices.append(('Заявка на следующий месяц',f'draft:{sites[0][0]}:0'))
        choices.append(('Объекты','sites:0'))
        if role=='Руководитель':
            choices.append(('Сотрудники и коды','staff'))
        if role != 'Клинер':
            choices.append(('Отчёты','report'))
            choices.append(('Помощь по программе','guide'))
    if choices[0][0]!='Объекты':
        choices.append(('Главное меню','home'))
    buttons = [[{'type':'callback','text':label,'payload':value}] for label,value in choices]
    preview=role=='Руководитель' and re.fullmatch(r'staff:preview:\d+',route or '')
    if (role=='Клинер' and route=='home') or preview:
        with db:
            mobile.init(db)
            token=mobile.issue(db,uid,'invite',900)
        query='?site='+route.split(':')[-1] if preview else ''
        buttons.insert(0,[{'type':'link','text':'Открыть кабинет клинера','url':mobile.ORIGIN+'/tmc/cleaner'+query+'#'+token}])
    if choices[0][0]=='Объекты' and role in ('Менеджер','Руководитель'):
        with db:
            mobile.init(db)
            token=mobile.issue(db,uid,'invite',900)
        buttons.insert(0,[{'type':'callback','text':'Мой рабочий день','payload':'work'}])
        buttons.insert(0,[{'type':'link','text':'Кабинет менеджера','url':mobile.ORIGIN+'/tmc/#'+token}])
    return {'text':title,'attachments':[{'type':'inline_keyboard','payload':{'buttons':buttons}}]}
