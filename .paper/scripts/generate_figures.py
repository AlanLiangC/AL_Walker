#!/usr/bin/env python3
"""Generate all 6 publication-grade figures for 'Code of Conduct: Code-Only Policies for Embodied Urban Navigation'.

Unified palette strictly aligned with vital_style.tex & report-config.tex:
  - Accent / Ours Primary : #005AFF (reportAccent), #2878B5 (VitalBlue)
  - Secondary / RSI       : #7950B5 (VitalPurple)
  - Contrast / Highlight  : #D47721 (VitalOrange)
  - Ink / Axes / Text     : #243247 (VitalInk)
  - Light Surface Tint    : #F4F6FA (VitalLight)
"""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
from PIL import Image

OUT_DIR = ".paper/6b18d3c4804a8145cecb3b60/figures"
os.makedirs(OUT_DIR, exist_ok=True)

C_ACCENT = "#005AFF"
C_BLUE   = "#2878B5"
C_BLUE_L = "#DCEBF7"
C_PURPLE = "#7950B5"
C_PURP_L = "#EFE8FA"
C_ORANGE = "#D47721"
C_ORNG_L = "#FDF0E2"
C_INK    = "#243247"
C_SLATE  = "#5B6B7C"
C_MUTED  = "#98A7B7"
C_MUTE_L = "#D6DFE8"
C_LIGHT  = "#F4F6FA"
C_WHITE  = "#FFFFFF"
C_RED    = "#C84B4B"
C_RED_L  = "#FCEAEA"
C_TEAL   = "#1E8E7E"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 8.5,
    "axes.titlesize": 9.2,
    "axes.titleweight": "bold",
    "axes.labelsize": 8.5,
    "axes.labelweight": "bold",
    "axes.edgecolor": C_INK,
    "axes.linewidth": 0.85,
    "xtick.color": C_INK,
    "ytick.color": C_INK,
    "text.color": C_INK,
    "legend.fontsize": 7.6,
    "legend.frameon": True,
    "legend.edgecolor": C_MUTE_L,
    "legend.facecolor": C_WHITE,
    "savefig.dpi": 300,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})


def save_fig(fig, stem):
    pdf_path = os.path.join(OUT_DIR, f"{stem}.pdf")
    png_path = os.path.join(OUT_DIR, f"{stem}.png")
    fig.savefig(pdf_path, bbox_inches="tight", pad_inches=0.06)
    fig.savefig(png_path, dpi=300, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    print(f"Saved {pdf_path} & {png_path}")


def draw_box(ax, x, y, w, h, title, subtitle="", fc=C_WHITE, ec=C_BLUE, lw=1.2,
             title_color=C_INK, sub_color=C_SLATE, title_fs=8.0, sub_fs=6.8, r=0.018):
    box = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0.006,rounding_size={r}",
                         facecolor=fc, edgecolor=ec, linewidth=lw, zorder=3)
    ax.add_patch(box)
    if subtitle:
        ax.text(x + w / 2, y + h * 0.68, title, ha="center", va="center",
                fontsize=title_fs, fontweight="bold", color=title_color, zorder=4)
        ax.text(x + w / 2, y + h * 0.28, subtitle, ha="center", va="center",
                fontsize=sub_fs, color=sub_color, zorder=4, linespacing=1.18)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center",
                fontsize=title_fs, fontweight="bold", color=title_color, zorder=4)


def draw_arrow(ax, x0, y0, x1, y1, color=C_INK, lw=1.2, ls="-", rad=0.0, ms=9):
    arr = FancyArrowPatch((x0, y0), (x1, y1),
                          connectionstyle=f"arc3,rad={rad}",
                          arrowstyle="-|>", mutation_scale=ms,
                          color=color, linewidth=lw, linestyle=ls, zorder=5)
    ax.add_patch(arr)


# =============================================================================
# FIG 1: TEASER — Paradigm Contrast + Headline 3DGS Performance
# =============================================================================
def build_fig1_teaser():
    fig = plt.figure(figsize=(8.8, 3.85))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.22, 1.0], wspace=0.28)

    # Panel (a): Paradigm Contrast
    ax = fig.add_subplot(gs[0])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.text(0.5, 0.99, "(a) Decoupled Code of Conduct vs. Coupled Policies",
            fontsize=9.2, fontweight="bold", color=C_INK, ha="center", va="top")

    # Top lane: Prevailing Coupled Paradigm
    top_bg = FancyBboxPatch((0.01, 0.57), 0.98, 0.35, boxstyle="round,pad=0.008,rounding_size=0.022",
                            facecolor=C_LIGHT, edgecolor=C_MUTE_L, linewidth=0.95, zorder=1)
    ax.add_patch(top_bg)
    ax.text(0.035, 0.885, "Prevailing Coupled Paradigm (Neural / Online VLM)",
            fontsize=7.8, fontweight="bold", color=C_SLATE, va="center")
    draw_box(ax, 0.03, 0.61, 0.22, 0.22, "RGB-D + Goal", "Onboard\nsensors",
             fc=C_WHITE, ec=C_SLATE, lw=0.95, title_fs=7.0, sub_fs=6.4)
    draw_box(ax, 0.30, 0.61, 0.36, 0.22, "Opaque Online Pass", "Entangled locomotion\n& sparse rule exceptions",
             fc=C_RED_L, ec=C_RED, lw=1.1, title_color=C_RED, title_fs=7.3, sub_fs=6.2)
    draw_box(ax, 0.71, 0.61, 0.26, 0.22, "Coupled Risks", "Opaque violations\n88-3551 ms latency",
             fc=C_WHITE, ec=C_RED, lw=0.95, title_color=C_RED, title_fs=7.3, sub_fs=6.2)
    draw_arrow(ax, 0.256, 0.72, 0.294, 0.72, color=C_SLATE, lw=1.2, ms=9)
    draw_arrow(ax, 0.666, 0.72, 0.704, 0.72, color=C_RED, lw=1.2, ms=9)

    # Bottom lane: CoaP (Ours)
    bot_bg = FancyBboxPatch((0.01, 0.02), 0.98, 0.50, boxstyle="round,pad=0.008,rounding_size=0.022",
                            facecolor="#F0F6FF", edgecolor=C_BLUE, linewidth=1.15, zorder=1)
    ax.add_patch(bot_bg)
    ax.text(0.035, 0.485, "CoaP (Ours): Auditable and Evolvable Conduct",
            fontsize=7.9, fontweight="bold", color=C_ACCENT, va="center")

    draw_box(ax, 0.03, 0.24, 0.25, 0.20, "Discrete Skills", "32 AST functions\nSparse illegals",
             fc=C_WHITE, ec=C_ACCENT, lw=1.25, title_color=C_ACCENT, title_fs=7.2, sub_fs=6.2)
    draw_box(ax, 0.33, 0.24, 0.33, 0.20, "Legal Manifold", "Continuous lattice +\nSemantic A* + Shield",
             fc=C_BLUE_L, ec=C_BLUE, lw=1.2, title_color=C_INK, title_fs=7.2, sub_fs=6.2)
    draw_box(ax, 0.71, 0.24, 0.26, 0.20, "Zero-LLM Act", "0 LLM calls online\n~12 ms, auditable",
             fc=C_WHITE, ec=C_TEAL, lw=1.15, title_color=C_TEAL, title_fs=7.2, sub_fs=6.2)
    draw_arrow(ax, 0.286, 0.34, 0.324, 0.34, color=C_ACCENT, lw=1.25, ms=9)
    draw_arrow(ax, 0.666, 0.34, 0.704, 0.34, color=C_BLUE, lw=1.25, ms=9)

    draw_box(ax, 0.04, 0.05, 0.92, 0.13, "Offline LLM Recursive Skill Synthesis (RSI)",
             "Forensics  ->  Code Patch  ->  AST Sandbox  ->  Val Pareto Gate",
             fc=C_PURP_L, ec=C_PURPLE, lw=1.1, title_color=C_PURPLE, sub_color=C_INK, title_fs=7.2, sub_fs=5.9)
    draw_arrow(ax, 0.155, 0.188, 0.155, 0.232, color=C_PURPLE, lw=1.25, ls="--", ms=9)
    draw_arrow(ax, 0.84, 0.232, 0.84, 0.188, color=C_PURPLE, lw=1.25, ls="--", ms=9)

    # Panel (b): Headline ABotN-Bench Comparison
    ax2 = fig.add_subplot(gs[1])
    splits = ["PointBench\nOutdoor\n(225 tasks)", "PointBench\nIndoor\n(240 tasks)", "POIBench\n(163 POIs)"]
    x = np.arange(len(splits))
    w = 0.20

    citywalker = [56.44, 19.58, 97.55]
    socialnav  = [70.22, 32.50, 89.57]
    abot_n0    = [76.90, 89.60]
    coap_ours  = [88.89, 89.17, 96.32]

    ax2.bar(x - 1.5*w, citywalker, width=w, color=C_MUTE_L, edgecolor=C_SLATE, lw=0.7, label="CityWalker")
    ax2.bar(x - 0.5*w, socialnav,  width=w, color=C_MUTED, edgecolor=C_INK, lw=0.7, label="SocialNav")
    ax2.bar(x[:2] + 0.5*w, abot_n0, width=w, color=C_PURP_L, edgecolor=C_PURPLE, lw=0.85, hatch="///", label="ABot-N0 (Ref.)")
    ax2.bar(x + 1.5*w, coap_ours,  width=w, color=C_ACCENT, edgecolor=C_INK, lw=0.85, label="CoaP (Ours)")

    n1_vals = [92.9, 95.4, 77.3]
    for i, v in enumerate(n1_vals):
        ax2.plot([x[i] - 0.38, x[i] + 0.40], [v, v], color=C_ORANGE, ls="--", lw=1.5, zorder=6)
    ax2.plot([], [], color=C_ORANGE, ls="--", lw=1.5, label="ABot-N1 (Closed Ref.)")

    for i, val in enumerate(coap_ours):
        ax2.text(x[i] + 1.5*w, val + 1.8, f"{val:.1f}", ha="center", va="bottom",
                 fontsize=7.3, fontweight="bold", color=C_ACCENT)

    ax2.set_xticks(x)
    ax2.set_xticklabels(splits, fontsize=7.8)
    ax2.set_ylabel("Success Rate (%)")
    ax2.set_ylim(0, 128)
    ax2.set_yticks([0, 20, 40, 60, 80, 100])
    ax2.set_title("(b) Real-World 3DGS Generalization (628 Tasks)", fontsize=9.2, pad=8)
    ax2.grid(axis="y", ls="--", alpha=0.4, color=C_MUTED)
    ax2.set_axisbelow(True)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.50, 0.995), ncol=2, frameon=True,
               fontsize=6.9, handlelength=1.5, columnspacing=0.9, borderpad=0.35)

    save_fig(fig, "fig1_teaser")


# =============================================================================
# FIG 2: SYSTEM ARCHITECTURE (Online Zero-LLM Loop + Offline RSI Loop)
# =============================================================================
def build_fig2_architecture():
    fig, ax = plt.subplots(figsize=(8.8, 4.45))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Lane 1: Online Zero-LLM Execution
    on_bg = FancyBboxPatch((0.015, 0.44), 0.97, 0.54, boxstyle="round,pad=0.008,rounding_size=0.02",
                           facecolor="#F2F7FD", edgecolor=C_BLUE, linewidth=1.2, zorder=1)
    ax.add_patch(on_bg)
    ax.text(0.032, 0.948, "Online Zero-LLM Execution Loop (Pure Code, ~10-12 ms/step, 0 LLM Calls)",
            fontsize=8.6, fontweight="bold", color=C_ACCENT, va="center")

    # Stage 1: Sensing
    draw_box(ax, 0.03, 0.55, 0.145, 0.33, "Zero-GT\nSensing",
             "RGB-D + LiDAR\nOdom + Goal\nSemantic Seg.\n-> NavObs",
             fc=C_WHITE, ec=C_INK, lw=1.05, title_fs=8.0, sub_fs=6.8)

    # Stage 2: 6-Stratum Skill Library (Hero)
    draw_box(ax, 0.200, 0.485, 0.275, 0.425, "", "", fc="#EBF3FF", ec=C_ACCENT, lw=1.45)
    ax.text(0.3375, 0.885, "6-Stratum AST Skill Library (32)", ha="center", va="center",
            fontsize=7.1, fontweight="bold", color=C_ACCENT, zorder=5)
    strata = [
        ("VI  Topological Recovery (3)", C_ORANGE),
        ("V   Traffic & Hazard Rules (2)", C_RED),
        ("IV  Social Etiquette (7)", C_PURPLE),
        ("III Geometric Foresight (6)", C_BLUE),
        ("II  Urban Surface & Crosswalk (11)", C_ACCENT),
        ("I   Legal Backbone & Explore (3)", C_TEAL),
    ]
    for idx, (lbl, col) in enumerate(strata):
        yy = 0.805 - idx * 0.059
        rbox = FancyBboxPatch((0.212, yy), 0.251, 0.045, boxstyle="round,pad=0.003,rounding_size=0.009",
                              facecolor=C_WHITE, edgecolor=col, linewidth=0.9, zorder=4)
        ax.add_patch(rbox)
        ax.text(0.3375, yy + 0.0225, lbl, ha="center", va="center",
                fontsize=6.1, fontweight="bold", color=C_INK, zorder=5)

    # Stage 3: Bounded Control Bus
    draw_box(ax, 0.50, 0.56, 0.125, 0.31, "Bounded\nControl Bus",
             "$\\mathbf{u}_t \\in \\mathcal{U}$\nClipped params\n+ Audit Trace",
             fc=C_WHITE, ec=C_PURPLE, lw=1.15, title_color=C_PURPLE, title_fs=7.8, sub_fs=6.7)

    # Stage 4: Continuous Legal Motion Substrate
    draw_box(ax, 0.655, 0.485, 0.205, 0.425, "", "", fc=C_WHITE, ec=C_BLUE, lw=1.25)
    ax.text(0.7575, 0.885, "Legal Motion Substrate", ha="center", va="center",
            fontsize=7.7, fontweight="bold", color=C_BLUE, zorder=5)
    draw_box(ax, 0.668, 0.742, 0.179, 0.105, "Online Semantic A*", "Metric grid + 6 topology rules",
             fc=C_BLUE_L, ec=C_BLUE, lw=0.85, title_fs=7.0, sub_fs=6.0)
    draw_box(ax, 0.668, 0.618, 0.179, 0.105, "Legal-Set Lattice", "U-corridor + Boltzmann $T$",
             fc=C_BLUE_L, ec=C_BLUE, lw=0.85, title_fs=7.0, sub_fs=6.0)
    draw_box(ax, 0.668, 0.498, 0.179, 0.100, "Safety Shield", "Hard TTC / LiDAR barrier",
             fc=C_ORNG_L, ec=C_ORANGE, lw=0.95, title_color=C_ORANGE, title_fs=7.0, sub_fs=6.0)

    # Stage 5: Action
    draw_box(ax, 0.89, 0.57, 0.082, 0.28, "Action\n$a_t$", "Smooth\nlegal\nmotion",
             fc=C_WHITE, ec=C_TEAL, lw=1.15, title_color=C_TEAL, title_fs=7.8, sub_fs=6.7)

    # Online horizontal arrows
    draw_arrow(ax, 0.180, 0.715, 0.201, 0.715, color=C_INK, lw=1.3, ms=9)
    draw_arrow(ax, 0.474, 0.715, 0.496, 0.715, color=C_ACCENT, lw=1.3, ms=9)
    draw_arrow(ax, 0.629, 0.715, 0.651, 0.715, color=C_PURPLE, lw=1.3, ms=9)
    draw_arrow(ax, 0.864, 0.715, 0.886, 0.715, color=C_TEAL, lw=1.3, ms=9)

    # Subtle sensing bypass text cleanly placed inside bottom of online lane
    ax.plot([0.102, 0.102, 0.7575, 0.7575], [0.545, 0.460, 0.460, 0.481],
            color=C_SLATE, lw=0.9, ls=":", zorder=2)
    draw_arrow(ax, 0.7575, 0.464, 0.7575, 0.483, color=C_SLATE, lw=0.9, ls=":", ms=7)
    ax.text(0.42, 0.460, "  Raw metric LiDAR & depth directly feed online mapping and safety shield  ",
            ha="center", va="center", fontsize=6.4, color=C_SLATE, style="italic",
            bbox=dict(boxstyle="square,pad=0.05", fc="#F2F7FD", ec="none"), zorder=3)

    # Lane 2: Offline LLM-Driven RSI
    off_bg = FancyBboxPatch((0.015, 0.02), 0.97, 0.30, boxstyle="round,pad=0.008,rounding_size=0.02",
                            facecolor="#F7F4FC", edgecolor=C_PURPLE, linewidth=1.2, zorder=1)
    ax.add_patch(off_bg)
    ax.text(0.032, 0.290, "Offline LLM-Driven Recursive Skill Synthesis (Validation Only, Zero Test Leakage)",
            fontsize=8.5, fontweight="bold", color=C_PURPLE, va="center")

    draw_box(ax, 0.03, 0.048, 0.20, 0.195, "Validation Rollouts", "Collect trajectories &\nviolation logs (Val only)",
             fc=C_WHITE, ec=C_SLATE, lw=0.95, title_fs=7.6, sub_fs=6.5)
    draw_box(ax, 0.275, 0.048, 0.21, 0.195, "Failure Forensics", "Cluster sensor causes\n(bleed, loops, yields)",
             fc=C_ORNG_L, ec=C_ORANGE, lw=1.05, title_color=C_ORANGE, title_fs=7.6, sub_fs=6.5)
    draw_box(ax, 0.53, 0.048, 0.205, 0.195, "LLM Policy Architect", "Synthesize / patch skill\nJSON (add / update)",
             fc=C_PURP_L, ec=C_PURPLE, lw=1.15, title_color=C_PURPLE, title_fs=7.6, sub_fs=6.5)
    draw_box(ax, 0.78, 0.048, 0.19, 0.195, "Sandbox & Gate", "AST check + unit tests\nPromote iff Val gain",
             fc=C_WHITE, ec=C_TEAL, lw=1.05, title_color=C_TEAL, title_fs=7.6, sub_fs=6.5)

    draw_arrow(ax, 0.235, 0.145, 0.271, 0.145, color=C_PURPLE, lw=1.25, ms=9)
    draw_arrow(ax, 0.490, 0.145, 0.526, 0.145, color=C_PURPLE, lw=1.25, ms=9)
    draw_arrow(ax, 0.740, 0.145, 0.776, 0.145, color=C_PURPLE, lw=1.25, ms=9)

    # Clean orthogonal non-crossing connectors in the open corridor (y = 0.34..0.42)
    # 1) Rollout logs down from Action (x=0.93) to Validation Rollouts (x=0.13) via clean horizontal bar at y=0.395?
    # Better: Left upward promotion (Gate x=0.875 -> y=0.365 -> x=0.3375 -> Skill Library)
    # and Right downward logging (Action x=0.931 -> y=0.405 -> x=0.13 -> Validation Rollouts) — zero crossing!
    ax.plot([0.875, 0.875, 0.3375, 0.3375], [0.248, 0.362, 0.362, 0.478],
            color=C_PURPLE, lw=1.4, ls="--", zorder=4)
    draw_arrow(ax, 0.3375, 0.455, 0.3375, 0.482, color=C_PURPLE, lw=1.4, ms=10)
    ax.text(0.605, 0.362, "  Verified discrete skills promoted to static library  ",
            ha="center", va="center", fontsize=6.9, fontweight="bold", color=C_PURPLE,
            bbox=dict(boxstyle="round,pad=0.20", fc=C_WHITE, ec=C_PURPLE, lw=0.75), zorder=6)

    ax.plot([0.931, 0.931, 0.13, 0.13], [0.565, 0.404, 0.404, 0.252],
            color=C_SLATE, lw=1.1, ls="--", zorder=3)
    draw_arrow(ax, 0.13, 0.275, 0.13, 0.248, color=C_SLATE, lw=1.1, ms=9)
    ax.text(0.22, 0.404, "  Offline episode logs  ", ha="center", va="center",
            fontsize=6.6, color=C_SLATE,
            bbox=dict(boxstyle="round,pad=0.15", fc=C_WHITE, ec=C_MUTE_L, lw=0.65), zorder=5)

    save_fig(fig, "fig2_architecture")


# =============================================================================
# FIG 3: ABotN-Bench Detailed Breakdown (Outdoor L/M/H + Indoor + POI)
# =============================================================================
def build_fig3_abotn():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8.8, 3.65),
                                   gridspec_kw={"width_ratios": [1.32, 1.0], "wspace": 0.26})

    cats = ["Short\n[5,20)m", "Medium\n[20,35)m", "Long\n[35,50]m", "Overall\n(225 tasks)"]
    x = np.arange(len(cats))
    w = 0.145
    methods = [
        ("NoMaD",       [33.3, 10.7, 12.0, 18.67], "#DCE3EA", C_SLATE),
        ("GNM",         [54.7, 41.3, 37.3, 44.44], "#B8C6D5", C_SLATE),
        ("CityWalker",  [88.0, 50.7, 30.7, 56.44], "#8FA5BC", C_INK),
        ("SocialNav",   [89.3, 64.0, 57.3, 70.22], C_PURP_L,  C_PURPLE),
        ("CoaP (Ours)", [97.33, 89.33, 80.00, 88.89], C_ACCENT, C_INK),
    ]
    offsets = [-2*w, -1*w, 0, 1*w, 2*w]
    for (name, vals, fc, ec), off in zip(methods, offsets):
        lw = 0.95 if "Ours" in name else 0.65
        ax1.bar(x + off, vals, width=w, color=fc, edgecolor=ec, lw=lw, label=name)
        if "Ours" in name:
            for xi, v in zip(x + off, vals):
                ax1.text(xi, v + 1.8, f"{v:.1f}", ha="center", va="bottom",
                         fontsize=7.2, fontweight="bold", color=C_ACCENT)

    n0_out = [93.3, 72.0, 65.3, 76.9]
    n1_out = [96.0, 94.7, 88.0, 92.9]
    for i in range(len(cats)):
        ax1.plot([x[i]-0.38, x[i]+0.38], [n0_out[i], n0_out[i]], color=C_PURPLE, ls=":", lw=1.45)
        ax1.plot([x[i]-0.38, x[i]+0.38], [n1_out[i], n1_out[i]], color=C_ORANGE, ls="--", lw=1.55)
    ax1.plot([], [], color=C_PURPLE, ls=":", lw=1.45, label="ABot-N0 (Ref.)")
    ax1.plot([], [], color=C_ORANGE, ls="--", lw=1.55, label="ABot-N1 (Ref.)")

    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=7.9)
    ax1.set_ylabel("Outdoor SR<3col (%)")
    ax1.set_ylim(0, 110)
    ax1.set_title("(a) ABotN-PointBench Outdoor by Horizon", fontsize=9.1, pad=8)
    ax1.grid(axis="y", ls="--", alpha=0.4, color=C_MUTED)
    ax1.set_axisbelow(True)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel (b): Indoor & POIBench
    cats2 = ["Indoor\nEasy", "Indoor\nHard", "Indoor\nOverall", "POIBench\n(163)"]
    x2 = np.arange(len(cats2))
    w2 = 0.18
    m2 = [
        ("ViNT",        [20.0, 12.5, 16.25, 53.37], "#E6ECF2", C_SLATE),
        ("CityWalker",  [20.8, 18.3, 19.58, 97.55], "#8FA5BC", C_INK),
        ("SocialNav",   [35.8, 29.2, 32.50, 89.57], C_PURP_L,  C_PURPLE),
        ("CoaP (Ours)", [90.0, 88.33, 89.17, 96.32], C_ACCENT, C_INK),
    ]
    off2 = [-1.5*w2, -0.5*w2, 0.5*w2, 1.5*w2]
    for (name, vals, fc, ec), off in zip(m2, off2):
        lw = 0.95 if "Ours" in name else 0.65
        lbl = "ViNT" if name == "ViNT" else None
        ax2.bar(x2 + off, vals, width=w2, color=fc, edgecolor=ec, lw=lw, label=lbl)
        if "Ours" in name:
            for xi, v in zip(x2 + off, vals):
                ax2.text(xi, v + 1.8, f"{v:.1f}", ha="center", va="bottom",
                         fontsize=7.2, fontweight="bold", color=C_ACCENT)

    n0_in = [91.7, 87.5, 89.6, np.nan]
    n1_in = [95.0, 95.8, 95.4, 77.3]
    for i in range(len(cats2)):
        if not np.isnan(n0_in[i]):
            ax2.plot([x2[i]-0.36, x2[i]+0.36], [n0_in[i], n0_in[i]], color=C_PURPLE, ls=":", lw=1.45)
        ax2.plot([x2[i]-0.36, x2[i]+0.36], [n1_in[i], n1_in[i]], color=C_ORANGE, ls="--", lw=1.55)

    ax2.set_xticks(x2)
    ax2.set_xticklabels(cats2, fontsize=7.9)
    ax2.set_ylabel("Indoor SR<1col / POI SR<2m (%)")
    ax2.set_ylim(0, 110)
    ax2.set_title("(b) PointBench Indoor & POIBench", fontsize=9.1, pad=8)
    ax2.grid(axis="y", ls="--", alpha=0.4, color=C_MUTED)
    ax2.set_axisbelow(True)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    # Single shared legend above both panels -> ZERO bar occlusion!
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    fig.legend(h1[:2] + h2 + h1[2:], l1[:2] + l2 + l1[2:],
               loc="upper center", bbox_to_anchor=(0.51, 1.07), ncol=4,
               fontsize=7.4, frameon=True, columnspacing=1.1, handlelength=1.6)

    save_fig(fig, "fig3_abotn_results")


# =============================================================================
# FIG 4: CityNav v5 500-Test Quality-vs-Latency Pareto + VLM Skill Uplift
# =============================================================================
def build_fig4_citynav():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8.8, 3.85),
                                   gridspec_kw={"width_ratios": [1.15, 1.0], "wspace": 0.36})

    neural = [
        ("FlowPilot",  23.7, 31.6, 8.0),
        ("MBRA",       24.8, 28.8, 0.8),
        ("S2E-BC",     39.6, 29.7, 1.2),
        ("CityWalker", 78.4, 25.6, 1.2),
        ("SocialNav", 102.0, 28.3, 0.0),
        ("X-NavDP",   180.7, 30.8, 2.8),
    ]
    llms = [
        ("Qwen3-30B-A3B",   88.2, 29.6, 0.2),
        ("Qwen2.5-7B",     126.7, 28.8, 0.0),
        ("Llama-3.1-8B",   134.7, 29.8, 0.0),
        ("Qwen3-8B",       147.8, 29.2, 0.2),
        ("Qwen3-14B",      244.0, 29.9, 0.0),
        ("GLM-4-32B",      344.0, 30.8, 2.4),
        ("Qwen3-32B",      351.6, 30.1, 0.6),
        ("Llama-3.3-70B",  419.4, 33.5, 2.2),
        ("DeepSeek-R1-32B",3551.2, 31.3, 1.2),
    ]
    vlm_pairs = [
        ("Q3.5-0.8B",  42.3, 31.9, 0.0,  51.8, 34.1, 8.8),
        ("Q3.5-2B",    55.7, 34.5, 0.0,  73.9, 34.0, 8.4),
        ("Q2.5-3B",    73.9, 30.8, 0.0,  86.9, 36.7, 11.0),
        ("Q3.6-35B",   81.6, 31.1, 1.2,  98.3, 36.0, 11.8),
        ("Q3.5-4B",    82.7, 32.0, 0.4,  98.0, 38.4, 14.2),
        ("Q2.5-7B",   120.5, 30.0, 0.0, 135.1, 41.2, 3.2),
        ("Q3.5-9B",   133.5, 30.6, 0.2, 151.8, 36.4, 12.0),
        ("Q3.5-27B",  220.7, 31.6, 1.6, 254.9, 37.4, 12.8),
        ("Gemma3-27B",247.9, 30.5, 0.0, 275.6, 37.5, 11.6),
    ]

    ax1.scatter([m[1] for m in neural], [m[2] for m in neural], s=44, marker="s",
                color=C_SLATE, edgecolor=C_INK, lw=0.7, label="Neural Policies (6)", zorder=4)
    ax1.scatter([m[1] for m in llms], [m[2] for m in llms], s=40, marker="^",
                color=C_MUTED, edgecolor=C_SLATE, lw=0.7, label="Direct LLM-Agent (9)", zorder=3)
    ax1.scatter([m[1] for m in vlm_pairs], [m[2] for m in vlm_pairs], s=44, marker="o",
                color=C_PURP_L, edgecolor=C_PURPLE, lw=1.0, label="Direct VLM-Agent (9)", zorder=4)
    ax1.scatter([m[4] for m in vlm_pairs], [m[5] for m in vlm_pairs], s=54, marker="D",
                color=C_ACCENT, edgecolor=C_INK, lw=0.8, label="VLM + Code Skills (9)", zorder=5)

    for name, lx, lc, ls_, sx, sc, ss in vlm_pairs:
        ax1.annotate("", xy=(sx, sc - 0.35), xytext=(lx, lc + 0.35),
                     arrowprops=dict(arrowstyle="-|>", color=C_ORANGE, lw=0.95, alpha=0.7), zorder=3)

    ax1.annotate("FlowPilot\n(23.7 ms)", xy=(23.7, 31.6), xytext=(15.5, 36.2),
                 fontsize=6.9, color=C_SLATE, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_SLATE, lw=0.75))
    ax1.annotate("Q2.5-VL-7B + Skills\n(CNI 41.2)", xy=(135.1, 41.2), xytext=(340, 41.4),
                 fontsize=7.0, color=C_ACCENT, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_ACCENT, lw=0.85))
    ax1.annotate("Q3.5-4B + Skills\n(14.2% SR)", xy=(98.0, 38.4), xytext=(18.5, 40.5),
                 fontsize=6.9, color=C_ACCENT, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_ACCENT, lw=0.85))
    ax1.annotate("DeepSeek-R1-32B\n(3.55 s/step)", xy=(3551.2, 31.3), xytext=(640, 35.8),
                 fontsize=6.8, color=C_SLATE,
                 arrowprops=dict(arrowstyle="-", color=C_SLATE, lw=0.75))

    ax1.axvspan(9.2, 14.2, color=C_BLUE_L, alpha=0.58, zorder=1)
    ax1.text(11.4, 25.0, "CoaP 0-LLM (~12 ms)", ha="center", va="bottom",
             fontsize=6.8, fontweight="bold", color=C_ACCENT, rotation=90)

    ax1.set_xscale("log")
    ax1.set_xlim(9, 5500)
    ax1.set_ylim(24.0, 44.2)
    ax1.set_xlabel("Mean Step Latency (ms, log)  <- Faster")
    ax1.set_ylabel("CityNav Composite Index (CNI)  ^ Better")
    ax1.set_title("(a) CityNav v5 500-Test Quality vs. Latency", fontsize=9.0, pad=8)
    ax1.grid(True, which="major", ls="--", alpha=0.35, color=C_MUTED)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.legend(loc="lower right", fontsize=6.7, borderpad=0.35, handletextpad=0.45)

    # Panel (b): Direct VLM-Agent vs VLM + Code Skills SR%
    names = [m[0] for m in vlm_pairs]
    sr_direct = [m[3] for m in vlm_pairs]
    sr_skill  = [m[6] for m in vlm_pairs]
    y = np.arange(len(names))
    h = 0.36
    ax2.barh(y - h/2, sr_direct, height=h, color=C_MUTE_L, edgecolor=C_SLATE, lw=0.65, label="Direct VLM-Agent")
    ax2.barh(y + h/2, sr_skill,  height=h, color=C_ACCENT, edgecolor=C_INK, lw=0.65, label="VLM + Code Skills")
    for yi, sd, ss in zip(y, sr_direct, sr_skill):
        ax2.text(ss + 0.35, yi + h/2, f"{ss:.1f}%", va="center", ha="left",
                 fontsize=7.0, fontweight="bold", color=C_ACCENT)
        if sd > 0:
            ax2.text(sd + 0.25, yi - h/2, f"{sd:.1f}%", va="center", ha="left",
                     fontsize=6.4, color=C_SLATE)

    ax2.set_yticks(y)
    ax2.set_yticklabels(names, fontsize=7.5)
    ax2.set_xlabel("Safe Success Rate SR (%) on 500 Test Eps.")
    ax2.set_xlim(0, 17.8)
    ax2.set_ylim(-0.6, 9.6)
    ax2.set_title("(b) Code-Skill Grounding Across 9 VLMs", fontsize=9.0, pad=8)
    ax2.grid(axis="x", ls="--", alpha=0.35, color=C_MUTED)
    ax2.set_axisbelow(True)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.50, 0.995), ncol=2,
               fontsize=6.8, borderpad=0.3, handlelength=1.4, columnspacing=0.8)

    save_fig(fig, "fig4_citynav_pareto")


# =============================================================================
# FIG 5: Offline RSI Evolution & Structural Ablation Trajectories
# =============================================================================
def build_fig5_rsi():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8.8, 3.6), gridspec_kw={"wspace": 0.44})

    stages = ["v7\n(8 sk)", "v9\n(18 sk)", "v11\n(20 sk)", "v11+U\n(Track)", "v12\n(24 sk)", "v16\n(24 sk)"]
    x = np.arange(len(stages))
    safe_sr = [8.3, 8.3, 10.0, 15.3, 17.7, 14.3]
    ped_col = [26, 23, 12, 15, 13, 12]
    timeouts = [46, 27, 28, 29, 18, 23]

    l1 = ax1.plot(x, safe_sr, marker="o", color=C_ACCENT, lw=2.0, ms=5.8, label="Blind Safe SR (%)")
    ax1.fill_between(x, 0, safe_sr, color=C_BLUE_L, alpha=0.32)
    ax1.set_xticks(x)
    ax1.set_xticklabels(stages, fontsize=7.3)
    ax1.set_ylabel("Blind Safe Success (%)", color=C_ACCENT)
    ax1.tick_params(axis="y", labelcolor=C_ACCENT)
    ax1.set_ylim(0, 25.5)
    ax1.grid(axis="y", ls="--", alpha=0.35, color=C_MUTED)
    ax1.spines["top"].set_visible(False)

    ax1b = ax1.twinx()
    l2 = ax1b.plot(x, ped_col, marker="s", color=C_ORANGE, lw=1.6, ls="--", ms=5.0, label="Ped. Collisions (cnt)")
    l3 = ax1b.plot(x, timeouts, marker="^", color=C_PURPLE, lw=1.5, ls=":", ms=5.2, label="Timeouts (cnt)")
    ax1b.set_ylabel("Failure Count (300 Val)", color=C_INK)
    ax1b.set_ylim(0, 58)
    ax1b.spines["top"].set_visible(False)

    lines = l1 + l2 + l3
    ax1.legend(lines, [l.get_label() for l in lines], loc="upper right",
               fontsize=6.7, borderpad=0.3, handlelength=1.7)
    ax1.set_title("(a) CityNav v5 Offline RSI (300 Val, 0 Test)", fontsize=9.0, pad=8)

    # Panel (b): Real-World 3DGS Structural Ladder
    vers = ["v16\n24 sk", "v18\nSemA*", "v19\n0-VLM", "v19\n+VLM", "v20\nMapil.", "v30\n640p", "v36\n32 sk"]
    x2 = np.arange(len(vers))
    sr_out = [75.56, 78.67, 78.22, 71.11, 85.78, 86.22, 88.89]
    spl_out = [74.81, 78.43, 77.20, 69.76, 83.72, 82.97, 85.33]

    pure_idx = [0, 1, 2, 4, 5, 6]
    ax2.plot([x2[i] for i in pure_idx], [sr_out[i] for i in pure_idx],
             marker="o", color=C_ACCENT, lw=2.0, ms=5.8, label="CoaP 0-VLM SR (%)", zorder=4)
    ax2.plot([x2[i] for i in pure_idx], [spl_out[i] for i in pure_idx],
             marker="s", color=C_BLUE, lw=1.45, ls="--", ms=4.8, label="CoaP 0-VLM SPL (%)", zorder=3)
    ax2.scatter([3], [71.11], s=72, marker="X", color=C_RED, edgecolor=C_INK, lw=0.8,
                label="Online +7B VLM", zorder=6)
    ax2.annotate("-7.11%\nVLM drift", xy=(3, 70.6), xytext=(2.45, 64.5), ha="center",
                 fontsize=6.9, fontweight="bold", color=C_RED,
                 arrowprops=dict(arrowstyle="-|>", color=C_RED, lw=0.9))

    ax2.axvspan(4.15, 5.15, color=C_ORNG_L, alpha=0.55, zorder=1)
    ax2.text(4.65, 69.0, "Scalar\nplateau", ha="center", va="center",
             fontsize=6.8, color=C_ORANGE, fontweight="bold")
    ax2.annotate("+2.67%\n6 mechanisms + 2 skills", xy=(6, 89.2), xytext=(4.35, 97.2), ha="center",
                 fontsize=6.8, fontweight="bold", color=C_ACCENT,
                 arrowprops=dict(arrowstyle="-|>", color=C_ACCENT, lw=0.95))

    ax2.axhline(76.9, color=C_PURPLE, ls=":", lw=1.3, label="ABot-N0 (76.9%)")
    ax2.axhline(92.9, color=C_ORANGE, ls="--", lw=1.4, label="ABot-N1 (92.9%)")

    ax2.set_xticks(x2)
    ax2.set_xticklabels(vers, fontsize=7.0)
    ax2.set_ylabel("Outdoor SR<3col / SPL (%)")
    ax2.set_ylim(62, 104)
    ax2.set_title("(b) Real-World 3DGS Structural Evolution", fontsize=9.0, pad=8)
    ax2.grid(axis="y", ls="--", alpha=0.35, color=C_MUTED)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(loc="upper left", fontsize=6.4, borderpad=0.3, handlelength=1.5)

    save_fig(fig, "fig5_rsi_evolution")


# =============================================================================
# FIG 6: QUALITATIVE REAL-WORLD 3DGS CASE STUDY, RESCUE & LEGAL DIVERSITY
# =============================================================================
def build_fig6_qualitative():
    fig = plt.figure(figsize=(8.8, 4.45))
    gs = fig.add_gridspec(2, 3, height_ratios=[1.12, 1.0], hspace=0.36, wspace=0.28)

    img_paths = [
        ("docs/assets/outdoor_failures/seg8_vs_23_cross1_traj_9_s01_rgb.png",
         "(a) cross1/traj_9 RGB + Mapillary"),
        ("docs/assets/outdoor_failures/cross1_traj_9_s08.png",
         "(b) Online Semantic & Cost BEV"),
        ("docs/assets/outdoor_failures/cross1_traj_9_occ_diag.png",
         "(c) GT OccMap (v20 Bleed: 20 Cols)"),
    ]
    for col_i, (p, title) in enumerate(img_paths):
        ax = fig.add_subplot(gs[0, col_i])
        if os.path.exists(p):
            im = Image.open(p)
            ax.imshow(im)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor(C_INK)
            sp.set_linewidth(0.8)
        ax.set_title(title, fontsize=8.4, pad=5)

    # Bottom-left (spans 2 cols): Hard-Case Collision Rescue
    ax_bar = fig.add_subplot(gs[1, :2])
    cases = ["150652/t9\n(L-corner)", "120452/t14\n(Curb)", "271702/t9\n(Fog)", "cross1/t9\n(Bleed)", "cross3/t8\n(Hierarchy)"]
    v20_cols = [43, 35, 32, 20, 18]
    v36_cols = [0, 0, 0, 0, 0]
    xc = np.arange(len(cases))
    w = 0.34
    ax_bar.bar(xc - w/2, v20_cols, width=w, color=C_RED_L, edgecolor=C_RED, lw=1.0, label="CoaP v20 (Before Structural Skills)")
    ax_bar.bar(xc + w/2, [v + 0.6 for v in v36_cols], width=w, color=C_ACCENT, edgecolor=C_INK, lw=0.85, label="CoaP v36 (Zero Collisions)")
    for xi, v in zip(xc, v20_cols):
        ax_bar.text(xi - w/2, v + 1.1, str(v), ha="center", va="bottom", fontsize=7.4, color=C_RED, fontweight="bold")
        ax_bar.text(xi + w/2, 1.8, "0", ha="center", va="bottom", fontsize=7.5, color=C_ACCENT, fontweight="bold")
    ax_bar.set_xticks(xc)
    ax_bar.set_xticklabels(cases, fontsize=7.4)
    ax_bar.set_ylabel("Collision Steps")
    ax_bar.set_ylim(0, 53)
    ax_bar.set_title("(d) Verified Collision Rescue via Offline Skill Synthesis", fontsize=8.6, pad=6)
    ax_bar.grid(axis="y", ls="--", alpha=0.35, color=C_MUTED)
    ax_bar.set_axisbelow(True)
    ax_bar.spines["top"].set_visible(False)
    ax_bar.spines["right"].set_visible(False)
    ax_bar.legend(loc="upper right", fontsize=7.0, borderpad=0.3)

    # Bottom-right: Legal-Set Diversity
    ax_div = fig.add_subplot(gs[1, 2])
    scenes = ["native-04\n(Track A)", "campus-07\n(Track B)", "waterfr.-07\n(Track C)"]
    mean_d = [1.942, 2.350, 2.263]
    max_d  = [4.145, 3.219, 5.091]
    zcr    = ["100% ZCR", "80% ZCR", "100% ZCR"]
    xd = np.arange(len(scenes))
    wd = 0.34
    ax_div.bar(xd - wd/2, mean_d, width=wd, color=C_BLUE, edgecolor=C_INK, lw=0.7, label="Mean Div.")
    ax_div.bar(xd + wd/2, max_d,  width=wd, color=C_PURP_L, edgecolor=C_PURPLE, lw=0.9, label="Max Div.")
    for xi, md, lbl in zip(xd, max_d, zcr):
        ax_div.text(xi, md + 0.25, lbl, ha="center", va="bottom", fontsize=6.7, fontweight="bold", color=C_TEAL)
    ax_div.set_xticks(xd)
    ax_div.set_xticklabels(scenes, fontsize=7.0)
    ax_div.set_ylabel("Pairwise Div. (m)")
    ax_div.set_ylim(0, 7.2)
    ax_div.set_title("(e) Legal Diversity (5 Runs)", fontsize=8.6, pad=6)
    ax_div.grid(axis="y", ls="--", alpha=0.35, color=C_MUTED)
    ax_div.set_axisbelow(True)
    ax_div.spines["top"].set_visible(False)
    ax_div.spines["right"].set_visible(False)
    ax_div.legend(loc="upper center", bbox_to_anchor=(0.50, 0.995), ncol=2,
                  fontsize=6.5, borderpad=0.25, handlelength=1.1, columnspacing=0.6)

    save_fig(fig, "fig6_qualitative_forensics")


if __name__ == "__main__":
    build_fig1_teaser()
    build_fig2_architecture()
    build_fig3_abotn()
    build_fig4_citynav()
    build_fig5_rsi()
    build_fig6_qualitative()
    print("ALL 6 POLISHED FIGURES GENERATED SUCCESSFULLY.")
