"""Process settings: secrets and connection details only.

Everything an operator tunes lives in versioned config (orion.config), not here.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ORION_", env_file=".env", extra="ignore")

    push_subject: str = "https://github.com/fagom/orion"  # VAPID contact (mailto: or https URL)
    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:56322/postgres"

    openalgo_host: str = "https://options.pocketscalper.com"
    openalgo_api_key: SecretStr = SecretStr("")
    openalgo_timeout_s: float = 15.0
    openalgo_ws_url: str = "ws://127.0.0.1:8765"  # OpenAlgo WebSocket proxy, on the same host

    #: The second OpenAlgo instance, connected to a crypto broker (exchange CRYPTO). Empty key: no crypto desk.
    crypto_openalgo_host: str = "https://crypto.pocketscalper.com"
    crypto_openalgo_api_key: SecretStr = SecretStr("")
    crypto_openalgo_ws_url: str = ""  # its WebSocket proxy; empty: crypto stops are checked by REST quotes

    anthropic_api_key: SecretStr = SecretStr("")

    #: Directory for recorded candles as Parquet files. Empty: candles live in the Postgres `candles` table.
    candles_dir: str = ""

    #: Supabase Auth for dashboard sign-in. Empty URL: sign-in is off (tests, local use).
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_key: SecretStr = SecretStr("")
    #: Only for projects still signing sessions with the legacy shared secret (HS256).
    supabase_jwt_secret: SecretStr = SecretStr("")
    #: Self-hosted sign-in when no Supabase URL is set: secret (32+ chars) that signs session tokens.
    auth_secret: SecretStr = SecretStr("")

    #: Run the live firm (scanner, monitor, account guard, recorder) inside the API process.
    run_firm: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
