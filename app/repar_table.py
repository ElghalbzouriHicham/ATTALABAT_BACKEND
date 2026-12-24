from sqlalchemy import inspect

from app.db import JournalX3, engine

JournalX3.__table__.create(engine, checkfirst=True)
print("journal_x3 :", ", ".join(c["name"] for c in inspect(engine).get_columns("journal_x3")))