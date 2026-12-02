import sqlite3

conn = sqlite3.connect('c:/Users/anand/Desktop/stock/stocklab/stocklab.db')
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print('Tables in stocklab.db:', tables)
for t in tables:
    cnt = c.execute('SELECT count(*) FROM ' + t).fetchone()[0]
    print(f'  {t}: {cnt} rows')

