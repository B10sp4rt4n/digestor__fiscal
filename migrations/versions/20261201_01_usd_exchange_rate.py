"""Explicit exchange rate for USD invoices; historical documents remain untouched."""
from alembic import op
import sqlalchemy as sa

revision = '20261201_01'
down_revision = '20261110_01'
branch_labels = None
depends_on = None

def upgrade():
    if 'exchange_rate' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('billing_draft')}:
        op.add_column('billing_draft', sa.Column('exchange_rate', sa.Numeric(14, 6), nullable=True))

def downgrade():
    raise RuntimeError('Preserve recorded invoice exchange rates; use a corrective migration')
