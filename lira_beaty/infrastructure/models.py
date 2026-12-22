"""ORM-модели PostgreSQL для услуг, товаров, записей и заказов."""

from sqlalchemy import BigInteger, Double, Index, Integer, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (
        Index("idx_services_category", "category"),
        Index("idx_services_active_category", "active", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    duration: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default=text("60")
    )
    price: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    category: Mapped[str] = mapped_column(
        Text, nullable=False, default="другое", server_default=text("'другое'")
    )
    active: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    first_name: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    last_name: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    username: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    photo_url: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    created: Mapped[float] = mapped_column(Double, nullable=False)
    updated: Mapped[float] = mapped_column(Double, nullable=False)


class Promo(Base):
    __tablename__ = "promos"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    value: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_uses: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=0, server_default=text("0")
    )
    used: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=0, server_default=text("0")
    )
    expires: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=1, server_default=text("1")
    )


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        Index("idx_bookings_day", "day", "status"),
        Index("idx_bookings_user_day", "user_id", "day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    user_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    service_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day: Mapped[str | None] = mapped_column(Text, nullable=True)
    time: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    promo: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created: Mapped[float | None] = mapped_column(Double, nullable=True)
    charge_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        Index("idx_products_category", "category"),
        Index("idx_products_active_category", "active", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    old_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    emoji: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sale: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class ProductCategory(Base):
    __tablename__ = "product_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)


class ProductOrder(Base):
    __tablename__ = "product_orders"
    __table_args__ = (
        Index("product_orders_user_created", "user_id", "created"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    created: Mapped[float] = mapped_column(Double, nullable=False)


class ProductOrderItem(Base):
    __tablename__ = "product_order_items"
    __table_args__ = (
        Index("product_order_items_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
