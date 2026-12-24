# python -m app.migrer_interventions
from app.db import Base, engine, Intervention, Averti

Base.metadata.create_all(
    engine,
    tables=[Intervention.__table__, Averti.__table__],
)
print("Tables interventions et intervention_avertis créées")