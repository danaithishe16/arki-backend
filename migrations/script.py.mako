#      _      ____    _  __  ___
#     / \    |  _ \  | |/ / |_ _|
#    / _ \   | |_) | | ' /   | |
#   / ___ \  |  _ <  | . \   | |
#  /_/   \_\ |_| \_\ |_|\_\ |___|
#
#  Arki Environmental Services PLC - database migration
#
#  Before you commit this file:
#    1. Read every line below; autogenerate is a draft, not the final word.
#    2. make migrate            apply it to your local database
#    3. make migrate-check      must say "No new upgrade operations detected"
#    4. make migrate-redo       downgrade one step and upgrade again (proves downgrade() works)
#    5. Update docs/database.md (mark the new tables **Live**)
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""
from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
