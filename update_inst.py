import sqlite3

conn = sqlite3.connect('c:/Users/anand/Desktop/stock/stocklab/stocklab.db')
c = conn.cursor()
c.execute("UPDATE sl_instruments SET instrument_type='INDEX' WHERE instrument_type='index'")
c.execute("UPDATE sl_instruments SET instrument_type='EQUITY' WHERE instrument_type='equity'")
conn.commit()
print("Updated instrument_type values to UPPERCASE enum names!")

