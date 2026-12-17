import receipt
def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS central_store(singleton INTEGER PRIMARY KEY CHECK(singleton=1),site INTEGER UNIQUE NOT NULL)')


def overview(db,uid,sites,action,p):
    sites=receipt.accessible_vehicles(db,uid,sites)
    owner=bool(db.execute('SELECT 1 FROM owner WHERE uid=?',(uid,)).fetchone())
    if action=='store-assign':
        if not owner: raise PermissionError()
        site=int(p['site'])
        if site not in dict(sites): raise ValueError('Выберите место хранения')
        db.execute('INSERT INTO central_store VALUES(1,?) ON CONFLICT(singleton) DO UPDATE SET site=excluded.site',(site,))
    central=db.execute('SELECT site FROM central_store').fetchone()
    ids=[i for i,_ in sites]
    marks=','.join('?' for _ in ids)
    rows=db.execute(f'''SELECT c.short_name,c.official_name,c.category,c.unit,o.id,s.site,s.quantity
        FROM current_stock s JOIN objects o ON o.name=s.site JOIN catalog c ON c.official_name=s.item
        WHERE o.id IN ({marks}) ORDER BY c.short_name,o.name''',ids).fetchall()
    return dict(owner=owner,central=central[0] if central else None,sites=sites,rows=rows)
