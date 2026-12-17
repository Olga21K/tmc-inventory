import json
import re
import time
from pathlib import Path

TOPICS = json.loads(Path(__file__).with_name('manager_guide.json').read_text('utf8'))


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS guide_prompt(uid INTEGER PRIMARY KEY, expires INTEGER)')


def waiting(db, uid):
    return bool(db.execute('SELECT 1 FROM guide_prompt WHERE uid=? AND expires>?',(uid,time.time())).fetchone())


def question(text):
    return '?' in text or bool(re.search(r'\b(как|куда|где|зачем|почему|подскажи\w*|объясни\w*|помогите|какую кнопку|что нажать|что делать|что такое|можно ли)\b',text.lower()))


def button(label, payload):
    return [{'type':'callback','text':label,'payload':payload}]


def message(text, buttons):
    return {'text':text,'attachments':[{'type':'inline_keyboard','payload':{'buttons':buttons}}]}


def screen(db,uid,route):
    if route.startswith('guide-topic:'):
        index=int(route.split(':')[1])
        if 0<=index<len(TOPICS):
            t=TOPICS[index]
            return message(t['title']+'\n\n'+'\n\n'.join(t['lines']),[button('Другой вопрос','guide'),button('Все темы','guide-list:0'),button('Главное меню','home')])
    if route.startswith('guide-list:'):
        start=max(0,min(int(route.split(':')[1]),len(TOPICS)-1))
        buttons=[button(t['title'],f'guide-topic:{i}') for i,t in enumerate(TOPICS[start:start+6],start)]
        if start:buttons.append(button('Назад',f'guide-list:{max(0,start-6)}'))
        if start+6<len(TOPICS):buttons.append(button('Дальше',f'guide-list:{start+6}'))
        return message('Выберите задачу менеджера.',buttons+[button('Главное меню','home')])
    with db:db.execute('INSERT OR REPLACE INTO guide_prompt VALUES(?,?)',(uid,time.time()+900))
    return message('Задайте вопрос текстом или голосом. Например: «Куда внести поломку?» Следующее сообщение в течение 15 минут будет вопросом по программе.',[button('Выбрать тему','guide-list:0'),button('Главное меню','home')])


def answer(db,uid,text):
    with db:db.execute('DELETE FROM guide_prompt WHERE uid=?',(uid,))
    def words(value):
        return re.findall(r'[а-яa-z0-9]+',value.lower().replace('ё','е'))
    tokens=words(text)
    scores=[]
    for i,topic in enumerate(TOPICS):
        best=0
        for alias in topic['aliases']+[topic['title']]:
            keys=[w for w in words(alias) if len(w)>=3]
            matches=sum(any(t.startswith(w[:max(4,len(w)-3)]) for t in tokens) for w in keys)
            if matches and matches==len(keys):best=max(best,3*matches+1)
        if best:scores.append((best,i))
    if scores:
        top=max(s for s,_ in scores)
        ids=[i for s,i in scores if s==top]
        if len(ids)==1:return screen(db,uid,f'guide-topic:{ids[0]}')
        return message('Уточните, что вы хотите сделать.',[button(TOPICS[i]['title'],f'guide-topic:{i}') for i in ids[:5]]+[button('Все темы','guide-list:0')])
    return message('Уточните задачу: например, «Как подключить клинера?» или «Как переместить материалы с офиса?». Можно выбрать раздел инструкции.',[button('Задать вопрос','guide'),button('Выбрать тему','guide-list:0')])
