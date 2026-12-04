"""Gráficos de informes con matplotlib (SVG para PDF, PNG para Word)."""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from .spec import Chart  # noqa: E402


def _palette(primary: str, accent: str) -> list[str]:
    return [primary, accent, "#5B8DB8", "#8FB996", "#C9A227", "#9C6ADE", "#D1495B", "#6C757D"]


def _num(v: float, _pos=None) -> str:
    if v is None:
        return ""
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:,.1f} M".replace(",", "X").replace(".", ",").replace("X", ".")
    if abs(v) >= 10_000:
        return f"{v / 1_000:,.0f} k".replace(",", ".")
    if float(v).is_integer():
        return f"{int(v):,}".replace(",", ".")
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def render_chart(chart: Chart, *, primary: str, accent: str, fmt: str = "svg", width: float = 7.2) -> bytes:
    colors = _palette(primary, accent)
    height = 3.4 if chart.type != "hbar" else max(2.6, 0.32 * len(chart.labels) + 1.0)
    fig, ax = plt.subplots(figsize=(width, height), dpi=110)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9})
    labels = [lbl if len(lbl) <= 28 else lbl[:26] + "…" for lbl in chart.labels]
    series = [[v or 0 for v in s.values] for s in chart.series]

    if chart.type == "pie":
        values = series[0]
        wedges, _, autotexts = ax.pie(
            values, labels=None, autopct=lambda p: f"{p:.0f}%" if p >= 4 else "", startangle=90,
            colors=(colors * 10)[: len(values)], wedgeprops={"linewidth": 1, "edgecolor": "white"},
            pctdistance=0.78,
        )  # fmt: skip
        for t in autotexts:
            t.set_color("white")
            t.set_fontsize(8)
        ax.add_artist(plt.Circle((0, 0), 0.55, fc="white"))
        ax.legend(wedges, labels, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False, fontsize=8)
        ax.axis("equal")
    else:
        n = len(series)
        x = list(range(len(labels)))
        if chart.type in ("bar", "stacked_bar"):
            width_bar = 0.8 / (1 if chart.type == "stacked_bar" else n)
            bottoms = [0.0] * len(labels)
            for i, (s, vals) in enumerate(zip(chart.series, series, strict=True)):
                if chart.type == "stacked_bar":
                    ax.bar(x, vals, 0.6, bottom=bottoms, label=s.name, color=colors[i % len(colors)])
                    bottoms = [b + v for b, v in zip(bottoms, vals, strict=True)]
                else:
                    offs = [xi - 0.4 + width_bar * (i + 0.5) for xi in x]
                    ax.bar(offs, vals, width_bar * 0.92, label=s.name, color=colors[i % len(colors)])
            ax.set_xticks(x)
            ax.set_xticklabels(
                labels, rotation=30 if len(labels) > 6 else 0, ha="right" if len(labels) > 6 else "center"
            )
            ax.yaxis.set_major_formatter(FuncFormatter(_num))
        elif chart.type == "hbar":
            height_bar = 0.8 / n
            for i, (s, vals) in enumerate(zip(chart.series, series, strict=True)):
                offs = [xi - 0.4 + height_bar * (i + 0.5) for xi in x]
                ax.barh(offs, vals, height_bar * 0.9, label=s.name, color=colors[i % len(colors)])
            ax.set_yticks(x)
            ax.set_yticklabels(labels)
            ax.invert_yaxis()
            ax.xaxis.set_major_formatter(FuncFormatter(_num))
        else:  # line
            for i, (s, vals) in enumerate(zip(chart.series, series, strict=True)):
                ax.plot(
                    x,
                    vals,
                    marker="o",
                    markersize=3.5,
                    linewidth=2,
                    label=s.name,
                    color=colors[i % len(colors)],
                )
            ax.set_xticks(x)
            ax.set_xticklabels(
                labels, rotation=30 if len(labels) > 8 else 0, ha="right" if len(labels) > 8 else "center"
            )
            ax.yaxis.set_major_formatter(FuncFormatter(_num))
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.spines["left"].set_color("#B0B7C3")
        ax.spines["bottom"].set_color("#B0B7C3")
        ax.tick_params(colors="#3A4250")
        ax.grid(axis="x" if chart.type == "hbar" else "y", color="#E6E9EF", linewidth=0.8)
        ax.set_axisbelow(True)
        if chart.y_label:
            ax.set_ylabel(chart.y_label, color="#3A4250")
        if n > 1 or (chart.series[0].name and chart.type != "hbar"):
            ax.legend(frameon=False, fontsize=8, loc="upper right")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=200 if fmt == "png" else 110, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()
