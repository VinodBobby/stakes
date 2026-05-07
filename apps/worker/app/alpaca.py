import os
from dataclasses import dataclass
from typing import Literal

AlpacaMode = Literal["paper", "real"]

ALPACA_PAPER_API_URL_DEFAULT = "https://paper-api.alpaca.markets"
ALPACA_REAL_API_URL_DEFAULT = "https://api.alpaca.markets"
ALPACA_MARKET_DATA_API_URL_DEFAULT = "https://data.alpaca.markets"


@dataclass(frozen=True)
class AlpacaCredentials:
    api_key: str
    api_secret: str
    api_url: str

    def auth_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.api_secret,
        }


@dataclass(frozen=True)
class AlpacaSettings:
    paper: AlpacaCredentials
    real: AlpacaCredentials
    market_data_api_url: str

    def credentials_for(self, mode: AlpacaMode) -> AlpacaCredentials:
        if mode == "paper":
            return self.paper
        return self.real


def load_alpaca_settings() -> AlpacaSettings:
    return AlpacaSettings(
        paper=AlpacaCredentials(
            api_key=os.getenv("ALPACA_PAPER_API_KEY", ""),
            api_secret=os.getenv("ALPACA_PAPER_API_SECRET", ""),
            api_url=os.getenv("ALPACA_PAPER_API_URL", ALPACA_PAPER_API_URL_DEFAULT),
        ),
        real=AlpacaCredentials(
            api_key=os.getenv("ALPACA_REAL_API_KEY", ""),
            api_secret=os.getenv("ALPACA_REAL_API_SECRET", ""),
            api_url=os.getenv("ALPACA_REAL_API_URL", ALPACA_REAL_API_URL_DEFAULT),
        ),
        market_data_api_url=os.getenv(
            "ALPACA_MARKET_DATA_API_URL", ALPACA_MARKET_DATA_API_URL_DEFAULT
        ),
    )

