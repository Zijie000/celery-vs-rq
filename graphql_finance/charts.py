"""matplotlib charts for the queried data. Each render_* writes one PNG."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402

SURFACE, INK, INK_2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e3e2de"
SUPPLY, BORROW = "#2a78d6", "#eb6834"  # color follows the side of the loan
UP, DOWN = "#2a78d6", "#e34948"  # diverging pair for candle direction


def _usd(x: float, _=None) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= size:
            return f"${x / size:.1f}{suffix}"
    return f"${x:,.0f}"


def _style(ax, title: str, grid_axis: str = "y"):
    ax.set_facecolor(SURFACE)
    ax.set_title(title, loc="left", fontsize=11, fontweight="bold", color=INK)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK_2, labelsize=9, length=0)
    ax.grid(True, axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _header(fig, title: str, subtitle: str, handles: list):
    """Title block sized in inches so it looks the same on any figure height."""
    height = fig.get_figheight()
    fig.text(0.02, 1 - 0.32 / height, title, fontsize=15, fontweight="bold", color=INK)
    fig.text(0.02, 1 - 0.62 / height, subtitle, fontsize=9, color=INK_2)
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.015, 1 - 0.72 / height),
               ncol=len(handles), frameon=False, fontsize=9, labelcolor=INK_2)


def _save(fig, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150, facecolor=SURFACE)
    plt.close(fig)
    return out


def render_reserves(df: pd.DataFrame, out: Path, as_of: str, top: int = 10) -> Path:
    """Largest assets: USD supplied/borrowed, and the APY on each side."""
    d = df.head(top)
    y = range(len(d))
    fig, (size_ax, apy_ax) = plt.subplots(1, 2, figsize=(12, 6.5), facecolor=SURFACE, sharey=True,
                                          gridspec_kw={"width_ratios": [1.4, 1]})
    fig.subplots_adjust(left=0.09, right=0.97, top=0.78, bottom=0.08, wspace=0.08)

    for offset, column, color in ((-0.2, "supplied_usd", SUPPLY), (0.2, "borrowed_usd", BORROW)):
        size_ax.barh([i + offset for i in y], d[column].fillna(0), height=0.38, color=color,
                     edgecolor=SURFACE, linewidth=1.5)
    for i, v in zip(y, d["supplied_usd"]):
        size_ax.text(v, i - 0.2, " " + _usd(v), va="center", fontsize=8, color=INK_2)
    size_ax.set_yticks(list(y), d["symbol"])
    size_ax.invert_yaxis()
    size_ax.set_xlim(right=d["supplied_usd"].max() * 1.15)
    size_ax.xaxis.set_major_formatter(FuncFormatter(_usd))
    _style(size_ax, "Size (USD)", grid_axis="x")

    # Assets that cannot be borrowed have NaN borrow APY and get no dot.
    for i, (s, b) in enumerate(zip(d["supply_apy"], d["borrow_apy"])):
        if pd.notna(b):
            apy_ax.plot([s, b], [i, i], color=GRID, linewidth=3, zorder=2)
    # Supply is drawn smaller and on top, so both stay visible when the rates coincide.
    apy_ax.scatter(d["borrow_apy"], list(y), s=110, color=BORROW, edgecolor=SURFACE, linewidth=1.5, zorder=3)
    apy_ax.scatter(d["supply_apy"], list(y), s=45, color=SUPPLY, edgecolor=SURFACE, linewidth=1, zorder=4)
    apy_ax.xaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    apy_ax.set_xlim(left=-0.002)
    _style(apy_ax, "Current APY", grid_axis="x")

    _header(fig, f"Aave V3 Ethereum: {len(d)} largest assets by amount supplied",
            f"Queried {as_of} from api.v3.aave.com/graphql",
            [Patch(color=SUPPLY, label="Supply"), Patch(color=BORROW, label="Borrow")])
    return _save(fig, out)


def render_apy_history(history: dict[str, pd.DataFrame], out: Path, as_of: str) -> Path:
    """One panel per asset, all on the same y scale so levels are comparable."""
    fig, axes = plt.subplots(len(history), 1, figsize=(12, 2.4 * len(history) + 1.4), facecolor=SURFACE,
                             sharex=True, sharey=True, squeeze=False)
    height = fig.get_figheight()
    fig.subplots_adjust(left=0.06, right=0.93, top=1 - 1.45 / height, bottom=0.45 / height, hspace=0.3)

    for ax, (symbol, df) in zip(axes[:, 0], history.items()):
        for column, color in (("supply_apy", SUPPLY), ("borrow_apy", BORROW)):
            ax.plot(df["date"], df[column], color=color, linewidth=1.6)
            last = df[column].dropna().iloc[-1]
            ax.annotate(f"{last:.2%}", (df["date"].iloc[-1], last), xytext=(6, 0),
                        textcoords="offset points", va="center", fontsize=8.5, color=INK)
        ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
        _style(ax, symbol)
    axes[0, 0].set_ylim(bottom=0)
    locator = mdates.AutoDateLocator()
    axes[-1, 0].xaxis.set_major_locator(locator)
    axes[-1, 0].xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))

    first = min(df["date"].min() for df in history.values())
    last = max(df["date"].max() for df in history.values())
    _header(fig, "Aave V3 Ethereum: supply vs borrow APY over time",
            f"{first:%Y-%m-%d} to {last:%Y-%m-%d} · queried {as_of} from api.v3.aave.com/graphql",
            [Line2D([], [], color=SUPPLY, label="Supply APY"), Line2D([], [], color=BORROW, label="Borrow APY")])
    return _save(fig, out)


def render_ohlc(df: pd.DataFrame, out: Path, as_of: str) -> Path:
    """Hourly candlesticks with USD volume underneath."""
    fig, (price_ax, vol_ax) = plt.subplots(2, 1, figsize=(12, 7), facecolor=SURFACE, sharex=True,
                                           gridspec_kw={"height_ratios": [3, 1]})
    fig.subplots_adjust(left=0.08, right=0.97, top=0.8, bottom=0.07, hspace=0.2)

    x = mdates.date2num(df["time"])
    colors = [UP if c >= o else DOWN for o, c in zip(df["open"], df["close"])]
    width = 0.7 / 24  # 70% of one hour, in days
    price_ax.vlines(x, df["low"], df["high"], colors=colors, linewidth=0.8)
    bodies = (df["close"] - df["open"]).abs()
    price_ax.bar(x, bodies, width=width, bottom=df[["open", "close"]].min(axis=1), color=colors)
    price_ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:,.0f}" if v >= 100 else f"${v:,.4g}"))
    _style(price_ax, "Price (USD)")

    vol_ax.bar(x, df["volume_usd"], width=width, color=colors)
    vol_ax.yaxis.set_major_formatter(FuncFormatter(_usd))
    _style(vol_ax, "Volume (USD)")
    locator = mdates.AutoDateLocator()
    vol_ax.xaxis.set_major_locator(locator)
    vol_ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))

    _header(fig, f"{df['symbol'].iloc[0]}: hourly OHLC",
            f"{len(df)} candles (UTC) · queried {as_of} from streaming.bitquery.io/graphql",
            [Patch(color=UP, label="Close ≥ open"), Patch(color=DOWN, label="Close < open")])
    return _save(fig, out)
