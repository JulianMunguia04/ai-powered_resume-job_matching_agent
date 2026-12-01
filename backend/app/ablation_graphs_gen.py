import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# --------------------------------------------------
# Load ablation summary
# --------------------------------------------------
summary_df = pd.read_csv("ablation_summary.csv")

methods = summary_df["Method"].tolist()
metrics = ["nDCG@5", "Precision@5", "MRR"]

# --------------------------------------------------
# Chart 1: Grouped bar chart — absolute performance
# --------------------------------------------------
x = np.arange(len(methods))
width = 0.25

fig, ax = plt.subplots(figsize=(10, 6))

colors = ["#2E86AB", "#F18F01", "#6A994E"]

for i, metric in enumerate(metrics):
    values = summary_df[metric].values
    bars = ax.bar(
        x + (i - 1) * width,
        values,
        width,
        label=metric,
        color=colors[i],
        edgecolor="black",
        linewidth=0.5,
    )
    # Value labels
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 0.005,
            f"{val:.3f}",
            ha="center",
            va="bottom",
            fontsize=8,
        )

ax.set_ylabel("Score")
ax.set_title("Component Ablation: Ranking Performance Across Configurations")
ax.set_xticks(x)
ax.set_xticklabels(methods, rotation=15, ha="right")
ax.set_ylim(0, max(summary_df[metrics].values.max() * 1.15, 1.0))
ax.legend(title="Metric", loc="upper right")
ax.grid(axis="y", linestyle="--", alpha=0.4)
ax.set_axisbelow(True)

plt.tight_layout()
plt.savefig("ablation_grouped_bar.png", dpi=300, bbox_inches="tight")
plt.show()

# --------------------------------------------------
# Chart 2: Performance change vs Full Hybrid
# --------------------------------------------------
change_metrics = [f"{m} Change (%)" for m in metrics]
change_df = summary_df[change_metrics].copy()
change_df.index = summary_df["Method"]

# Drop the baseline row (Full Hybrid = 0 change everywhere)
change_df_plot = change_df.drop(index="Full Hybrid")

fig, ax = plt.subplots(figsize=(10, 6))

x2 = np.arange(len(change_df_plot.index))
width2 = 0.25

for i, metric in enumerate(change_metrics):
    values = change_df_plot[metric].values
    bars = ax.bar(
        x2 + (i - 1) * width2,
        values,
        width2,
        label=metric.replace(" Change (%)", ""),
        color=colors[i],
        edgecolor="black",
        linewidth=0.5,
    )
    for bar, val in zip(bars, values):
        offset = 0.5 if val >= 0 else -0.5
        va = "bottom" if val >= 0 else "top"
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + offset,
            f"{val:+.2f}%",
            ha="center",
            va=va,
            fontsize=8,
        )

ax.axhline(0, color="black", linewidth=0.8)
ax.set_ylabel("Change vs Full Hybrid (%)")
ax.set_title("Performance Impact of Removing Each Component")
ax.set_xticks(x2)
ax.set_xticklabels(change_df_plot.index, rotation=15, ha="right")
ax.legend(title="Metric")
ax.grid(axis="y", linestyle="--", alpha=0.4)
ax.set_axisbelow(True)

# Annotate the largest drop for each metric
for metric in change_metrics:
    vals = change_df_plot[metric]
    worst = vals.idxmin()
    ax.annotate(
        "",
        xy=(list(change_df_plot.index).index(worst), vals.min()),
        xytext=(list(change_df_plot.index).index(worst), 0),
        arrowprops=dict(arrowstyle="->", color="red", lw=1.5),
    )

plt.tight_layout()
plt.savefig("ablation_change_bar.png", dpi=300, bbox_inches="tight")
plt.show()

print("Saved:")
print("- ablation_grouped_bar.png")
print("- ablation_change_bar.png")