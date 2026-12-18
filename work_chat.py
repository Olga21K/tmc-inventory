"""Native MAX workday keyboard. Only the current actor's latest options are valid."""
import json
import secrets
import workday as work


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS work_keyboard(
      actor INTEGER PRIMARY KEY, nonce TEXT, state TEXT, options TEXT)""")


def waiting(db,uid):
    row=db.execute('SELECT state FROM work_keyboard WHERE actor=?',(uid,)).fetchone()
    return bool(row and json.loads(row[0]).get('prompt'))


def screen(db,uid,route='work',text=None):
    with db:
        db.execute('BEGIN IMMEDIATE')
        role=work.allowed(db,uid)
        if role not in ('Руководитель','Менеджер',work.ROLE):
            return {'text':'Доступ к рабочему дню закрыт.'}
        current=work.active(db,uid)
        last=db.execute('SELECT coalesce(max(id),0) FROM work_log WHERE actor=?',(uid,)).fetchone()[0]
        version=[last,bool(current)]
        state={'version':version}
        action='home'
        info=''
        saved=db.execute('SELECT nonce,state,options FROM work_keyboard WHERE actor=?',(uid,)).fetchone()
        if text is not None or route.startswith('wd:'):
            if saved:
                nonce,raw,options=saved
                old=json.loads(raw)
                if old['version']==version:
                    if text is not None and old.get('prompt'):
                        state=old
                        action='input'
                    elif route in json.loads(options):
                        state=old
                        action=json.loads(options)[route]
            if action=='home':
                info='Меню обновлено. Проверьте текущее занятие.'
        try:
            return render(db,uid,role,current,state,action,text,info)
        except (ValueError,PermissionError) as err:
            return render(db,uid,role,current,{'version':version},'home',None,str(err) or 'Проверьте доступ к объекту.')


def render(db,uid,role,current,state,action,text,info):
    nonce=secrets.token_hex(6)
    buttons=[]
    options={}
    def add(label,value):
        key=f'wd:{nonce}:{len(options)}'
        options[key]=value
        buttons.append([dict(type='callback',text=label[:110],payload=key)])

    def send(title,back=True):
        if back:
            add('К рабочему дню','reset')
        if role!=work.ROLE:
            buttons.append([dict(type='callback',text='Главное меню',payload='home')])
        db.execute('INSERT OR REPLACE INTO work_keyboard VALUES(?,?,?,?)',
                   (uid,nonce,json.dumps(state),json.dumps(options)))
        return {'text':title,'attachments':[{'type':'inline_keyboard','payload':{'buttons':buttons}}]}

    def prompt(field):
        state['prompt']=field
        return send({'vendor':'Напишите название поставщика.','address':'Напишите адрес поставщика.',
                     'place':'Напишите, куда направляетесь или чем займётесь.',
                     'note':'Напишите комментарий к посещению.'}[field])

    if isinstance(action,list):
        field,value,label=action
        state['target' if field=='site' else 'vendor']=value
        state['place']=label
        action='reasons' if state['kind']=='Объект' else 'confirm'
    if action=='input':
        field=state.pop('prompt')
        limit={'vendor':120,'address':240,'place':160,'note':500}[field]
        if not text.strip() or len(text.strip())>limit:
            state['prompt']=field
            return send(f'Введите текст до {limit} символов.')
        state[field]=text.strip()
        if field=='vendor':
            return prompt('address')
        if field=='place':
            state['note']=state[field]
        action='reasons' if field=='note' else 'confirm'
    if action=='save':
        work.transition(db,uid,state)
        current=work.active(db,uid)
        info='✓ Отметка сохранена.' if current else '✓ Рабочий день завершён.'
        state={'version':[current[0] if current else state['version'][0],bool(current)]}
        action='home'
    if action in ('home','reset'):
        state={'version':state['version']}
        title=work.title(role)+' · Мой рабочий день'
        if current:
            title+=f'\nСейчас: {current[1]} · {current[3]}\nС {current[4][:16]} МСК'
            if current[5]:
                title+='\n'+current[5]
            if current[1]=='В пути':
                add('Я на месте','arrive')
            add('Завершить посещение и выехать' if current[1]=='Объект' else 'Выехать','travel')
            add('Сменить занятие','start')
            if current[1]!='Перерыв':
                add('Перерыв','kind:Перерыв')
            add('Завершить рабочий день','kind:Завершить день')
        else:
            add('Начать рабочий день','start')
        add('Мой маршрут за сегодня','today')
        import mobile
        token=mobile.issue(db,uid,'invite',900)
        buttons.append([dict(type='link',text='Ведомость и исправления',url=f'{mobile.ORIGIN}/tmc/?work=visits#{token}')])
        return send((info+'\n' if info else '')+title,False)
    if action=='today':
        rows=db.execute("""SELECT started,ended,kind,place,reasons FROM work_log
            WHERE actor=? AND substr(started,1,10)=? ORDER BY started,id""",(uid,work.now()[:10]))
        history=[f"{a[11:16]}–{b[11:16] if b else 'сейчас'} · {k} · {place} {reasons}" for a,b,k,place,reasons in rows]
        return send('Сегодня · МСК\n'+('\n'.join(history)[-3600:] or 'Пока нет отметок.'))
    if action=='start':
        for name in ('Офис','Объект','Поставщик','Удалённая работа','Другое'):
            add(name,'kind:'+name)
        add('Выехать','travel')
        return send('Выберите занятие')
    if action=='travel':
        state['kind']='В пути'
        for name in ('Объект','Офис','Поставщик','Другое'):
            add(name,'kind:'+name)
        return send('Куда направляетесь?')
    if action=='arrive':
        dest=current[7]
        state.update(kind=dest,destination=dest,place=current[3],target=current[2])
        if dest=='Поставщик':
            state['vendor']=next((n for n,a in work.vendors(db) if ' · '.join(filter(None,[n,a]))==current[3]),current[3].split(' · ')[0])
        if dest=='Другое':
            state['note']=current[3]
        action='reasons' if dest=='Объект' else 'confirm'
    if action.startswith('kind:'):
        dest=action.split(':',1)[1]
        state.setdefault('kind',dest)
        state['destination']=dest
        if dest=='Другое':
            return prompt('place')
        action='page:0' if dest in ('Объект','Поставщик') else 'confirm'
    if action.startswith('page:'):
        offset=int(action.split(':')[1])
        site=state['destination']=='Объект'
        rows=work.sites(db,uid) if site else work.vendors(db)
        for row in rows[offset:offset+7]:
            title=' · '.join(filter(None,row[1:3] if site else row))
            add(title,['site',row[0],title] if site else ['vendor',row[0],title])
        if offset:add('← Назад',f'page:{offset-7}')
        if len(rows)>offset+7:add('Дальше →',f'page:{offset+7}')
        if not site:add('Добавить поставщика','new')
        return send('Выберите объект' if site else 'Выберите поставщика')
    if action=='new':
        return prompt('vendor')
    if action=='comment':
        return prompt('note')
    if action.startswith('toggle:'):
        code=action.split(':')[1]
        selected=state.setdefault('reasons',[])
        if code in selected:selected.remove(code)
        else:selected.append(code)
        action='reasons'
    if action=='reasons':
        selected=state.get('reasons',[])
        for code,name in work.REASONS.items():
            add(('✓ ' if code in selected else '○ ')+name,'toggle:'+code)
        add('Комментарий','comment')
        if selected and ('Д' not in selected or state.get('note')):
            add('Подтвердить посещение','save')
        return send(state['place']+'\nВыберите одну или несколько причин. Для «Другое» добавьте комментарий.\n'+state.get('note',''))
    label=state.get('place') or ' · '.join(filter(None,[state.get('vendor'),state.get('address')])) or state['destination']
    add('Подтвердить выезд' if state['kind']=='В пути' else 'Подтвердить','save')
    return send('Подтвердите действие · '+label)
