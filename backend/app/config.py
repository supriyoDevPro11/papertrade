from decimal import Decimal as D
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "sqlite+aiosqlite:///./dev.db"
    jwt_secret: str = "dev-secret"
    admin_username: str = "admin"
    admin_password: str = "admin"
    finnhub_api_key: str = ""
    binance_ws_base: str = "wss://stream.binance.com:9443"
    cors_origins: str = "http://localhost:3000"

    starting_balance: D = D("10000")
    max_leverage: int = 100
    stopout_level: D = D("50")            # MT5-style: close worst position when margin level < 50%
    crypto_fee_rate: D = D("0.0005")      # 0.05% taker, per side, on notional
    forex_commission_per_lot: D = D("3.5")  # USD per lot per side
    max_quote_age: float = 30.0           # seconds; older quotes are rejected for new orders


settings = Settings()
