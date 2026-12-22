"""Категории товаров, создаваемые на вкладке «Товары» админ-панели.

Revision ID: 0003_product_categories
Revises: 0002_product_images
Create Date: 2026-12-22

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_product_categories"
down_revision: Union[str, Sequence[str], None] = "0002_product_images"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_categories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_product_categories_name_lower",
        "product_categories",
        [sa.text("lower(name)")],
        unique=True,
    )
    # Переносим существующие категории товаров в отдельную таблицу, чтобы
    # пустые категории тоже сохранялись после переименования/удаления товаров.
    op.execute(
        "insert into product_categories (name) "
        "select distinct on (lower(trim(category))) trim(category) "
        "from products where trim(category) <> '' "
        "order by lower(trim(category)), trim(category)"
    )


def downgrade() -> None:
    op.drop_index(
        "uq_product_categories_name_lower", table_name="product_categories"
    )
    op.drop_table("product_categories")
