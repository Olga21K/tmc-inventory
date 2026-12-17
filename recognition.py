import io
import json
import re
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS recognition(invoice INTEGER PRIMARY KEY, extracted TEXT,status TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS voice_notes(id INTEGER PRIMARY KEY,uid INTEGER,transcript TEXT)')


def cmd(args,data=None):
    return subprocess.run(args,input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=100).stdout


def extract(data):
    if data.startswith(b'PK'):
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(data),data_only=True,read_only=True)
        try:
            return '\n'.join('  '.join(str(v) for v in r if v is not None) for sheet in book for r in sheet.values)
        finally:book.close()
    if data.startswith(b'%PDF'):
        text=cmd(['pdftotext','-layout','-','-'],data).decode()
        if len(text.strip())>60:return text
        with tempfile.TemporaryDirectory() as tmp:
            prefix=str(Path(tmp)/'page')
            cmd(['pdftoppm','-scale-to','1800','-png','-',prefix],data)
            return '\n'.join(cmd(['tesseract',str(p),'stdout','-l','rus+eng']).decode() for p in sorted(Path(tmp).glob('*.png')))
    return cmd(['tesseract','stdin','stdout','-l','rus+eng'],data).decode()


MONEY=r'\d+(?:[ \u00a0]\d{3})*[,.]\d{2}'
def cents(s):
    return int(Decimal(re.sub(r'\s','',s).replace(',','.'))*100)


def parse(text):
    rows=[];prefix=[];inside=False
    for line in text.splitlines():
        if 'Количество' in line and ('Артикул' in line or 'Цена' in line):
            inside=True;prefix=[];continue
        if not inside:continue
        if 'Итого' in line:inside=False;continue
        match=re.search(r'\s{2,}(\d+(?:[,.]\d+)?)\s+(шт\.?|л|кг|уп\.?|пач\.?|м)\s+('+MONEY+r')\s+',line,re.I)
        end=re.search('('+MONEY+r')\s*$',line)
        if match and end:
            name=re.sub(r'^\s*\d+\s+','',line[:match.start()]).strip()
            name=' '.join(prefix+[name]).strip();prefix=[]
            rows.append((name,str(Decimal(match[1].replace(',','.'))),cents(end[1]),match[2]))
        elif line.strip() and 'НДС' not in line and 'услуги)' not in line:
            prefix.append(line.strip())
    total=re.search(r'(?:Итого с НДС|Всего к оплате|ИТОГ(?:О)?\s+К\s+ОПЛАТЕ)\s*:?\s*('+MONEY+')',text,re.I)
    if not total:
        totals=re.findall(r'^\s*Итого\s*:?\s+('+MONEY+r')\s*$',text,re.I|re.M)
        target=cents(totals[-1]) if totals else None
    else: target=cents(total[1])
    return rows if rows and all(r[0] and Decimal(r[1])>0 for r in rows) and sum(r[2] for r in rows)==target else []


def process(db,number,data):
    old=db.execute('SELECT status FROM recognition WHERE invoice=?',(number,)).fetchone()
    if old:return old[0]
    try:
        text=extract(data);rows=parse(text)
        if not rows:
            simple=[]
            for line in text.splitlines():
                m=re.fullmatch(r'\s*(.+?)\s{2,}(\d+(?:[.,]\d+)?)\s+(шт\.?|л|кг|уп\.?)\s+(\d+(?:[.,]\d{1,2})?)\s+(\d+(?:[.,]\d{1,2})?)\s*',line,re.I)
                if m:simple.append((m[1],m[2].replace(',','.'),cents(m[5]),m[3]))
            total=re.search(r'(?im)^\s*(?:итого|итог|к оплате)\s*:?\s+(\d[\d ]*(?:[.,]\d{1,2})?)\s*$',text)
            if simple and total and sum(r[2] for r in simple)==cents(total[1]):rows=simple
    except Exception:
        text='';rows=[]
    status=f'Разобрано строк: {len(rows)}. Итог сверен. Проверьте приёмку в кабинете.' if rows else 'Требуется проверка строк в кабинете.'
    with db:
        if rows and not db.execute('SELECT 1 FROM receipt_draft WHERE invoice=?',(number,)).fetchone():
            db.executemany('INSERT INTO receipt_draft(invoice,line,name,ordered,total_kopecks) VALUES(?,?,?,?,?)',[(number,i,f'{name} [{unit}]',qty,k) for i,(name,qty,k,unit) in enumerate(rows,1)])
        db.execute('INSERT OR IGNORE INTO recognition VALUES(?,?,?)',(number,text[:200000],status))
    return status


def voice(data):
    from vosk import Model,KaldiRecognizer
    pcm=cmd(['ffmpeg','-loglevel','error','-i','pipe:0','-t','120','-ar','16000','-ac','1','-f','s16le','pipe:1'],data)
    rec=KaldiRecognizer(Model(str(Path.home()/'tmc-inventory/vosk-model-small-ru-0.22')),16000)
    words=[]
    for off in range(0,len(pcm),8000):
        if rec.AcceptWaveform(pcm[off:off+8000]):words.append(json.loads(rec.Result())['text'])
    words.append(json.loads(rec.FinalResult())['text'])
    return ' '.join(filter(None,words))
