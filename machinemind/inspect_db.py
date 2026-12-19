import sqlite3

db = sqlite3.connect("machinemind.db")

print("DATABASE TABLES:")
tables = db.execute(
    "SELECT name FROM sqlite_master WHERE type='table'"
).fetchall()

for table in tables:
    print(table[0])

db.close()