from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from app.alpaca import (
    AlpacaBarRecord,
    AlpacaRequestMetadata,
    default_alpaca_historical_bars_gateway,
    normalize_alpaca_symbol,
)
from app.lean.runtime import LeanRuntime

SUPPORTED_TIMEFRAMES = {
    "1Day": "daily",
    "1Hour": "hour",
}


class HistoricalBarsGateway(Protocol):
    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        timeframe: str = "1Day",
        adjustment: str = "all",
        mode: Literal["paper", "real"] = "paper",
    ) -> tuple[list[AlpacaBarRecord], AlpacaRequestMetadata]: ...


@dataclass(frozen=True, slots=True)
class MaterializedLeanDataFile:
    symbol: str
    timeframe: str
    provider: str
    source: Literal["provider", "static_fixture"]
    feed: str | None
    relative_path: str
    zip_entry_name: str
    row_count: int
    sha256: str
    request_id: str


@dataclass(frozen=True, slots=True)
class MaterializedLeanDataSet:
    symbols: tuple[str, ...]
    timeframe: str
    start_date: str
    end_date: str
    adjustment: str
    data_hash: str
    files: tuple[MaterializedLeanDataFile, ...]


def materialize_historical_data(
    *,
    runtime: LeanRuntime,
    symbols: Sequence[str],
    start_date: str,
    end_date: str,
    timeframe: str = "1Day",
    adjustment: str = "all",
    mode: Literal["paper", "real"] = "paper",
    gateway: HistoricalBarsGateway | None = None,
) -> MaterializedLeanDataSet:
    resolution = _lean_resolution(timeframe)
    bars_gateway = gateway or default_alpaca_historical_bars_gateway()
    files: list[MaterializedLeanDataFile] = []

    for symbol in _normalized_symbols(symbols):
        bars, metadata = bars_gateway.fetch_bars(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            adjustment=adjustment,
            mode=mode,
        )
        if not bars:
            raise ValueError(f"No historical bars available for {symbol}")
        files.append(
            _write_symbol_data(
                runtime=runtime,
                symbol=symbol,
                bars=bars,
                resolution=resolution,
                timeframe=timeframe,
                metadata=metadata,
            )
        )

    data_hash = _dataset_hash(
        files,
        start_date=start_date,
        end_date=end_date,
        timeframe=timeframe,
        adjustment=adjustment,
    )
    return MaterializedLeanDataSet(
        symbols=tuple(file.symbol for file in files),
        timeframe=timeframe,
        start_date=start_date,
        end_date=end_date,
        adjustment=adjustment,
        data_hash=data_hash,
        files=tuple(files),
    )


def _write_symbol_data(
    *,
    runtime: LeanRuntime,
    symbol: str,
    bars: Sequence[AlpacaBarRecord],
    resolution: str,
    timeframe: str,
    metadata: AlpacaRequestMetadata,
) -> MaterializedLeanDataFile:
    ticker = symbol.lower()
    relative_path = Path("equity") / "usa" / resolution / f"{ticker}.zip"
    zip_path = runtime.data_dir / relative_path
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    csv_content = _lean_tradebar_csv(bars)
    zip_entry_name = f"{ticker}.csv"
    _write_deterministic_zip(
        zip_path,
        entry_name=zip_entry_name,
        content=csv_content,
    )
    return MaterializedLeanDataFile(
        symbol=symbol,
        timeframe=timeframe,
        provider=metadata.provider,
        source=metadata.source,
        feed=metadata.feed,
        relative_path=relative_path.as_posix(),
        zip_entry_name=zip_entry_name,
        row_count=len(bars),
        sha256=_file_hash(zip_path),
        request_id=metadata.request_id,
    )


def _lean_tradebar_csv(bars: Sequence[AlpacaBarRecord]) -> str:
    rows = [
        _lean_tradebar_row(bar)
        for bar in sorted(bars, key=lambda item: item.timestamp)
    ]
    return "\n".join(rows) + "\n"


def _lean_tradebar_row(bar: AlpacaBarRecord) -> str:
    return ",".join(
        [
            _lean_datetime(bar.timestamp),
            _lean_price(bar.open_price),
            _lean_price(bar.high_price),
            _lean_price(bar.low_price),
            _lean_price(bar.close),
            str(int(bar.volume)),
        ]
    )


def _write_deterministic_zip(
    zip_path: Path,
    *,
    entry_name: str,
    content: str,
) -> None:
    zip_info = zipfile.ZipInfo(entry_name, date_time=(1980, 1, 1, 0, 0, 0))
    zip_info.compress_type = zipfile.ZIP_DEFLATED
    zip_info.external_attr = 0o644 << 16
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(zip_info, content.encode("utf-8"))


def _lean_resolution(timeframe: str) -> str:
    try:
        return SUPPORTED_TIMEFRAMES[timeframe]
    except KeyError as error:
        message = f"Unsupported LEAN historical timeframe: {timeframe}"
        raise ValueError(message) from error


def _normalized_symbols(symbols: Sequence[str]) -> list[str]:
    normalized = sorted({normalize_alpaca_symbol(symbol) for symbol in symbols})
    if not normalized:
        raise ValueError("At least one symbol is required")
    return normalized


def _lean_datetime(timestamp: str) -> str:
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return parsed.strftime("%Y%m%d %H:%M")


def _lean_price(value: float) -> str:
    return str(int(round(value * 10000)))


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dataset_hash(
    files: Sequence[MaterializedLeanDataFile],
    *,
    start_date: str,
    end_date: str,
    timeframe: str,
    adjustment: str,
) -> str:
    payload = {
        "adjustment": adjustment,
        "end_date": end_date,
        "files": [
            {
                "relative_path": file.relative_path,
                "provider": file.provider,
                "request_id": file.request_id,
                "row_count": file.row_count,
                "sha256": file.sha256,
                "symbol": file.symbol,
                "source": file.source,
                "feed": file.feed,
            }
            for file in files
        ],
        "start_date": start_date,
        "timeframe": timeframe,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
