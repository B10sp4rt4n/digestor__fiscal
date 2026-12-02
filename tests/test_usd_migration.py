import importlib.util
from pathlib import Path
from alembic.operations import Operations
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

def test_exchange_rate_migration_is_additive_and_repeatable():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE billing_draft (id TEXT PRIMARY KEY, currency TEXT, stamped_xml_base64 TEXT)'))
        conn.execute(text("INSERT INTO billing_draft VALUES ('historical', 'MXN', 'original-xml')"))
        path = Path(__file__).resolve().parents[1]/'migrations/versions/20261201_01_usd_exchange_rate.py'
        spec = importlib.util.spec_from_file_location('usd_migration', path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        module.op = Operations(MigrationContext.configure(conn)); module.upgrade(); module.upgrade()
        assert 'exchange_rate' in {column['name'] for column in inspect(conn).get_columns('billing_draft')}
        assert conn.execute(text('SELECT id,currency,stamped_xml_base64,exchange_rate FROM billing_draft')).one() == ('historical','MXN','original-xml',None)
