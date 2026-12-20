"""Начальная схема PostgreSQL: услуги, товары, записи, клиенты и промокоды.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-20

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "services",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("duration", sa.Integer(), server_default=sa.text("60"), nullable=False),
        sa.Column("price", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "category",
            sa.Text(),
            server_default=sa.text("'другое'"),
            nullable=False,
        ),
        sa.Column("active", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_services_category", "services", ["category"])
    op.create_index("idx_services_active_category", "services", ["active", "category"])

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "first_name", sa.Text(), server_default=sa.text("''"), nullable=False
        ),
        sa.Column(
            "last_name", sa.Text(), server_default=sa.text("''"), nullable=False
        ),
        sa.Column(
            "username", sa.Text(), server_default=sa.text("''"), nullable=False
        ),
        sa.Column(
            "photo_url", sa.Text(), server_default=sa.text("''"), nullable=False
        ),
        sa.Column("created", sa.Double(), nullable=False),
        sa.Column("updated", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "promos",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=True),
        sa.Column("value", sa.Integer(), nullable=True),
        sa.Column("max_uses", sa.Integer(), server_default=sa.text("0"), nullable=True),
        sa.Column("used", sa.Integer(), server_default=sa.text("0"), nullable=True),
        sa.Column("expires", sa.Text(), nullable=True),
        sa.Column("active", sa.Integer(), server_default=sa.text("1"), nullable=True),
        sa.PrimaryKeyConstraint("code"),
    )

    op.create_table(
        "bookings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("user_name", sa.Text(), nullable=True),
        sa.Column("service_id", sa.Integer(), nullable=True),
        sa.Column("day", sa.Text(), nullable=True),
        sa.Column("time", sa.Text(), nullable=True),
        sa.Column("price", sa.Integer(), nullable=True),
        sa.Column("promo", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("created", sa.Double(), nullable=True),
        sa.Column("charge_id", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_bookings_day", "bookings", ["day", "status"])
    op.create_index("idx_bookings_user_day", "bookings", ["user_id", "day"])

    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("old_price", sa.Integer(), nullable=True),
        sa.Column("emoji", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("sale", sa.Text(), nullable=True),
        sa.Column("active", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_products_category", "products", ["category"])
    op.create_index("idx_products_active_category", "products", ["active", "category"])

    op.create_table(
        "product_orders",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("created", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "product_orders_user_created", "product_orders", ["user_id", "created"]
    )

    op.create_table(
        "product_order_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "product_order_items_order", "product_order_items", ["order_id"]
    )


def downgrade() -> None:
    op.drop_index("product_order_items_order", table_name="product_order_items")
    op.drop_table("product_order_items")
    op.drop_index("product_orders_user_created", table_name="product_orders")
    op.drop_table("product_orders")
    op.drop_index("idx_products_active_category", table_name="products")
    op.drop_index("idx_products_category", table_name="products")
    op.drop_table("products")
    op.drop_index("idx_bookings_user_day", table_name="bookings")
    op.drop_index("idx_bookings_day", table_name="bookings")
    op.drop_table("bookings")
    op.drop_table("promos")
    op.drop_table("users")
    op.drop_index("idx_services_active_category", table_name="services")
    op.drop_index("idx_services_category", table_name="services")
    op.drop_table("services")
