"""Ключ картинки товара в S3 (ссылка на объект в MinIO).

Revision ID: 0002_product_images
Revises: 0001_initial
Create Date: 2026-12-22

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_product_images"
down_revision: Union[str, Sequence[str], None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("products", sa.Column("image_key", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "image_key")
