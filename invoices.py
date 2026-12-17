import hashlib
import recognition
import http.client
from contextlib import closing
from urllib.parse import urlsplit


def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS invoice_inbox(
        id INTEGER PRIMARY KEY, uploader INTEGER NOT NULL, digest TEXT NOT NULL,
        filename TEXT NOT NULL, note TEXT NOT NULL, original BLOB NOT NULL,
        received TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(uploader,digest))''')


def fetch(url):
    u=urlsplit(url)
    host=u.hostname or ''
    if u.scheme!='https' or u.username or u.password or u.port not in (443,None) or not any(
        host==domain or host.endswith('.'+domain) for domain in ('max.ru','oneme.ru','mycdn.me','okcdn.ru','vkuserphoto.ru')):
        raise ValueError('Адрес вложения требует проверки.')
    with closing(http.client.HTTPSConnection(host,timeout=25)) as conn:
        conn.request('GET',u.path+('?' + u.query if u.query else ''))
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError('Не удалось получить оригинал из MAX.')
        data=response.read(12*1024*1024+1)
    if not data or len(data)>12*1024*1024:
        raise ValueError('Пришлите непустой файл размером до 12 МБ.')
    return data


def store(db,uid,name,note,data):
    digest=hashlib.sha256(data).hexdigest()
    with db:
        db.execute('INSERT OR IGNORE INTO invoice_inbox(uploader,digest,filename,note,original) VALUES(?,?,?,?,?)',
                   (uid,digest,name,note,data))
    return db.execute('SELECT id FROM invoice_inbox WHERE uploader=? AND digest=?',(uid,digest)).fetchone()[0]


def receive(db,uid,attachments,note):
    lines=[]
    for a in attachments:
        name=a.get('filename') or ('Фото документа' if a['type']=='image' else 'Документ')
        try:
            data=fetch(a.get('payload',{}).get('url') or '')
            number=store(db,uid,name,note,data)
            lines.append(f'№ {number} · {name}. '+recognition.process(db,number,data))
        except (ValueError,OSError,http.client.HTTPException):
            lines.append(f'{name}: оригинал не сохранён. Попробуйте отправить отдельным файлом до 12 МБ.')
    return '\n'.join(lines)
