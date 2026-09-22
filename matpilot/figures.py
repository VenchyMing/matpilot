"""Publication exports generated from persisted analysis snapshots."""

import io
import threading

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

_lock = threading.Lock()


def render(record, fmt="png", width=180, height=110, font_size=10, dpi=300):
    if fmt not in {"png", "svg"}:
        raise ValueError("图形格式须为 PNG 或 SVG")
    if (
        not 80 <= width <= 300
        or not 60 <= height <= 250
        or not 6 <= font_size <= 20
        or not 96 <= dpi <= 600
    ):
        raise ValueError("图形尺寸、字号或分辨率超出范围")
    result = record["result"]
    with _lock:
        figure = Figure(figsize=(width / 25.4, height / 25.4), layout="constrained")
        FigureCanvasAgg(figure)
        ax = figure.subplots()
        if record["kind"] == "XRD":
            profile = result.get("profile")
            if profile:
                ax.plot(
                    profile["x"],
                    profile["y"],
                    color="#087f6a",
                    lw=1.2,
                    label="Simulated",
                )
            else:
                ax.vlines(
                    [p["two_theta"] for p in result["peaks"]],
                    0,
                    [p["intensity"] for p in result["peaks"]],
                    color="#087f6a",
                    label="Simulated",
                )
            experiment = result.get("experiment")
            if experiment:
                label = (
                    "Synthetic comparison (not measured)"
                    if experiment["source"] == "synthetic"
                    else "Measured (normalized)"
                )
                ax.plot(
                    experiment["x"],
                    experiment["normalized"],
                    color="#b35838",
                    lw=0.9,
                    alpha=0.85,
                    label=label,
                )
            for peak in sorted(
                result["peaks"], key=lambda p: p["intensity"], reverse=True
            )[:8]:
                y = (
                    float(np.interp(peak["two_theta"], profile["x"], profile["y"]))
                    if profile
                    else peak["intensity"]
                )
                ax.annotate(
                    peak["hkl"],
                    (peak["two_theta"], y),
                    xytext=(0, 5),
                    textcoords="offset points",
                    ha="center",
                    fontsize=max(6, font_size - 2),
                )
            ax.set(
                xlabel=r"$2\theta$ (degrees)",
                ylabel="Relative intensity",
                xlim=result["range"],
                ylim=(-5, 128),
            )
        elif record["kind"] == "拉伸":
            x = np.asarray(result["x"]) * 100
            ax.plot(x, result["raw"], color="#087f6a", label="Engineering stress")
            offset_line = np.asarray(result["offset_line"])
            mask = (offset_line >= 0) & (offset_line <= result["uts_mpa"] * 1.1)
            ax.plot(
                x[mask],
                offset_line[mask],
                "--",
                color="#b35838",
                label=f"{result['offset'] * 100:g}% offset",
            )
            ax.set(xlabel="Engineering strain (%)", ylabel="Engineering stress (MPa)")
        else:
            ax.plot(result["x"], result["raw"], color="#87939e", label="Raw")
            ax.plot(
                result["x"], result["corrected"], color="#087f6a", label="Corrected"
            )
            ax.set(xlabel="x (input units)", ylabel="Intensity (input units)")
        ax.tick_params(labelsize=font_size)
        ax.xaxis.label.set_size(font_size)
        ax.yaxis.label.set_size(font_size)
        ax.spines[["top", "right"]].set_visible(False)
        ax.legend(fontsize=max(6, font_size - 1), frameon=False, loc="upper right")
        if result.get("source_kind") == "synthetic":
            ax.set_title("Synthetic demonstration - not measured", fontsize=font_size)
        output = io.BytesIO()
        figure.savefig(output, format=fmt, dpi=dpi, facecolor="white")
        return output.getvalue()
