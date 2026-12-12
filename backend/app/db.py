import uuid
from datetime import datetime, timezone
from decimal import Decimal as D

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Integer, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

N = lambda: Numeric(28, 10)


def normalize_url(url: str) -> str:
    # Render gives postgres://; SQLAlchemy async needs postgresql+asyncpg://
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    balance: Mapped[D] = mapped_column(N())
    starting_balance: Mapped[D] = mapped_column(N())
    currency: Mapped[str] = mapped_column(String, default="USD")


class PositionRow(Base):
    """One table for open + closed. 'Trade history' = rows with status='closed'."""
    __tablename__ = "positions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    symbol: Mapped[str] = mapped_column(String)
    side: Mapped[str] = mapped_column(String)
    size: Mapped[D] = mapped_column(N())
    units: Mapped[D] = mapped_column(N())
    leverage: Mapped[int] = mapped_column(Integer)
    entry_price: Mapped[D] = mapped_column(N())
    margin: Mapped[D] = mapped_column(N())
    open_fee: Mapped[D] = mapped_column(N())
    sl: Mapped[D | None] = mapped_column(N(), nullable=True)
    tp: Mapped[D | None] = mapped_column(N(), nullable=True)
    status: Mapped[str] = mapped_column(String, default="open", index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_price: Mapped[D | None] = mapped_column(N(), nullable=True)
    gross_pnl: Mapped[D | None] = mapped_column(N(), nullable=True)
    close_fee: Mapped[D | None] = mapped_column(N(), nullable=True)
    net_pnl: Mapped[D | None] = mapped_column(N(), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String, nullable=True)


def _ts(x: float) -> datetime:
    return datetime.fromtimestamp(x, tz=timezone.utc)


class Repo:
    def __init__(self, url: str):
        self.engine = create_async_engine(normalize_url(url), pool_pre_ping=True)
        self.sm = async_sessionmaker(self.engine, expire_on_commit=False)

    async def init(self):
        async with self.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)

    async def ensure_account(self, username: str, starting_balance: D) -> str:
        async with self.sm() as s, s.begin():
            u = (await s.execute(select(User).where(User.username == username))).scalar_one_or_none()
            if not u:
                u = User(id=str(uuid.uuid4()), username=username)
                s.add(u)
                await s.flush()
            a = (await s.execute(select(Account).where(Account.user_id == u.id))).scalar_one_or_none()
            if not a:
                a = Account(id=str(uuid.uuid4()), user_id=u.id, balance=starting_balance,
                            starting_balance=starting_balance)
                s.add(a)
            return a.id

    async def load_accounts(self) -> dict:
        async with self.sm() as s:
            rows = (await s.execute(select(Account))).scalars().all()
            return {a.id: D(a.balance) for a in rows}

    async def load_open(self) -> list[PositionRow]:
        async with self.sm() as s:
            return list((await s.execute(select(PositionRow).where(PositionRow.status == "open"))).scalars())

    async def insert_position(self, p, balance_after: D):
        async with self.sm() as s, s.begin():
            s.add(PositionRow(id=p.id, account_id=p.account_id, symbol=p.symbol, side=p.side, size=p.size,
                              units=p.units, leverage=p.leverage, entry_price=p.entry, margin=p.margin,
                              open_fee=p.open_fee, sl=p.sl, tp=p.tp, status="open", opened_at=_ts(p.opened_at)))
            await s.execute(update(Account).where(Account.id == p.account_id).values(balance=balance_after))

    async def update_sltp(self, pid: str, sl, tp):
        async with self.sm() as s, s.begin():
            await s.execute(update(PositionRow).where(PositionRow.id == pid).values(sl=sl, tp=tp))

    async def close_position(self, p, exit_px, gross, fee_, net, reason, balance_after: D, closed_at: float):
        async with self.sm() as s, s.begin():   # one transaction: trade + balance stay consistent
            await s.execute(update(PositionRow).where(PositionRow.id == p.id).values(
                status="closed", closed_at=_ts(closed_at), exit_price=exit_px, gross_pnl=gross,
                close_fee=fee_, net_pnl=net, close_reason=reason))
            await s.execute(update(Account).where(Account.id == p.account_id).values(balance=balance_after))

    async def closed_trades(self, account_id: str, limit: int = 500, offset: int = 0) -> list[PositionRow]:
        async with self.sm() as s:
            q = (select(PositionRow).where(PositionRow.account_id == account_id, PositionRow.status == "closed")
                 .order_by(PositionRow.closed_at.desc()).limit(limit).offset(offset))
            return list((await s.execute(q)).scalars())
