"""Привязки личных диалогов ВКонтакте к профилям."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vk_binding",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("peer_id", sa.BigInteger()),
        sa.Column("bound_at", sa.DateTime(timezone=True)),
        sa.Column("code_digest", sa.CHAR(64)),
        sa.Column("code_issued_at", sa.DateTime(timezone=True)),
        sa.Column("code_expires_at", sa.DateTime(timezone=True)),
        sa.Column("delivery_error_code", sa.Integer()),
        sa.Column("delivery_error_reason", sa.Text()),
        sa.Column("delivery_error_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", name="uq_vk_binding_user_id"),
        sa.UniqueConstraint("peer_id", name="uq_vk_binding_peer_id"),
        sa.UniqueConstraint("code_digest", name="uq_vk_binding_code_digest"),
        sa.CheckConstraint("peer_id > 0", name="ck_vk_binding_peer_id_positive"),
    )


def downgrade() -> None:
    op.drop_table("vk_binding")
