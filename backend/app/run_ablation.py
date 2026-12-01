
import pandas as pd
import numpy as np

# --------------------------------------------------
# Configuration
# --------------------------------------------------

INPUT_FILE = r"..\Evaluation\results\pair_scores.csv"

TOP_K = 5
RELEVANT_THRESHOLD = 2

# Original Hybrid weights
SEMANTIC_WEIGHT = 0.35
BM25_WEIGHT = 0.25
STRUCTURED_WEIGHT = 0.40


# --------------------------------------------------
# Load and validate dataset
# --------------------------------------------------

df = pd.read_csv(INPUT_FILE)

required_columns = [
    "resume_id",
    "job_id",
    "relevance_label",
    "semantic",
    "bm25",
    "structured",
    "hybrid",
]

missing = set(required_columns) - set(df.columns)

if missing:
    raise ValueError(f"Missing columns: {missing}")

if df.duplicated(["resume_id", "job_id"]).any():
    raise ValueError("Duplicate resume-job pairs found.")

resume_counts = df.groupby("resume_id")["job_id"].nunique()

if not (resume_counts == 15).all():
    raise ValueError("Every resume must have exactly 15 unique jobs.")

if len(df) != 300 or len(resume_counts) != 20:
    raise ValueError(
        f"Expected 300 pairs and 20 resumes. "
        f"Found {len(df)} pairs and {len(resume_counts)} resumes."
    )

print("Dataset validation passed.")
print(f"Resumes: {len(resume_counts)}")
print(f"Resume-job pairs: {len(df)}")


# --------------------------------------------------
# Calculate ablation scores
# --------------------------------------------------

df["full_hybrid"] = df["hybrid"]

# Remove Semantic: BM25 + Structured
df["without_semantic"] = (
    (BM25_WEIGHT / (BM25_WEIGHT + STRUCTURED_WEIGHT))
    * df["bm25"]
    +
    (STRUCTURED_WEIGHT / (BM25_WEIGHT + STRUCTURED_WEIGHT))
    * df["structured"]
)

# Remove BM25: Semantic + Structured
df["without_bm25"] = (
    (SEMANTIC_WEIGHT / (SEMANTIC_WEIGHT + STRUCTURED_WEIGHT))
    * df["semantic"]
    +
    (STRUCTURED_WEIGHT / (SEMANTIC_WEIGHT + STRUCTURED_WEIGHT))
    * df["structured"]
)

# Remove Structured: Semantic + BM25
df["without_structured"] = (
    (SEMANTIC_WEIGHT / (SEMANTIC_WEIGHT + BM25_WEIGHT))
    * df["semantic"]
    +
    (BM25_WEIGHT / (SEMANTIC_WEIGHT + BM25_WEIGHT))
    * df["bm25"]
)


# --------------------------------------------------
# Ranking metrics
# --------------------------------------------------

def calculate_metrics(group, score_column):

    ranked = group.sort_values(
        by=[score_column, "job_id"],
        ascending=[False, True]
    )

    relevance = ranked["relevance_label"].tolist()

    # Precision@5
    top_relevance = relevance[:TOP_K]

    precision = (
        sum(r >= RELEVANT_THRESHOLD for r in top_relevance)
        / TOP_K
    )

    # DCG@5
    dcg = sum(
        (2 ** rel - 1) / np.log2(rank + 1)
        for rank, rel in enumerate(top_relevance, start=1)
    )

    # Ideal DCG@5
    ideal_relevance = sorted(relevance, reverse=True)[:TOP_K]

    idcg = sum(
        (2 ** rel - 1) / np.log2(rank + 1)
        for rank, rel in enumerate(ideal_relevance, start=1)
    )

    ndcg = dcg / idcg if idcg > 0 else 0.0

    # MRR across all 15 jobs
    reciprocal_rank = 0.0

    for rank, rel in enumerate(relevance, start=1):
        if rel >= RELEVANT_THRESHOLD:
            reciprocal_rank = 1.0 / rank
            break

    return {
        "nDCG@5": ndcg,
        "Precision@5": precision,
        "MRR": reciprocal_rank,
    }


# --------------------------------------------------
# Evaluate each configuration
# --------------------------------------------------

methods = {
    "Full Hybrid": "full_hybrid",
    "Without Semantic": "without_semantic",
    "Without BM25": "without_bm25",
    "Without Structured": "without_structured",
}

all_results = []
summary = []

for method_name, score_column in methods.items():

    resume_results = []

    for resume_id, group in df.groupby("resume_id"):

        metrics = calculate_metrics(group, score_column)

        result = {
            "resume_id": resume_id,
            "method": method_name,
            **metrics,
        }

        resume_results.append(result)
        all_results.append(result)

    results_df = pd.DataFrame(resume_results)

    summary.append({
        "Method": method_name,
        "nDCG@5": results_df["nDCG@5"].mean(),
        "Precision@5": results_df["Precision@5"].mean(),
        "MRR": results_df["MRR"].mean(),
    })


# --------------------------------------------------
# Calculate changes against Full Hybrid
# --------------------------------------------------

summary_df = pd.DataFrame(summary)

baseline = summary_df.iloc[0]

for metric in ["nDCG@5", "Precision@5", "MRR"]:

    summary_df[f"{metric} Change"] = (
        summary_df[metric] - baseline[metric]
    )

    summary_df[f"{metric} Change (%)"] = (
        (summary_df[metric] - baseline[metric])
        / baseline[metric] * 100
    )


# --------------------------------------------------
# Export results
# --------------------------------------------------

ranking_rows = []

for method_name, score_column in methods.items():

    for resume_id, group in df.groupby("resume_id"):

        ranked = group.sort_values(
            by=[score_column, "job_id"],
            ascending=[False, True]
        ).copy()

        ranked["rank"] = range(1, len(ranked) + 1)
        ranked["method"] = method_name
        ranked["score"] = ranked[score_column]

        ranking_rows.append(
            ranked[
                [
                    "resume_id",
                    "method",
                    "rank",
                    "job_id",
                    "score",
                    "relevance_label",
                ]
            ]
        )

rankings_df = pd.concat(ranking_rows, ignore_index=True)

summary_df.to_csv("ablation_summary.csv", index=False)
pd.DataFrame(all_results).to_csv(
    "ablation_per_resume.csv", index=False
)
rankings_df.to_csv("ablation_rankings.csv", index=False)

print("\nCOMPONENT ABLATION RESULTS")
print("=" * 75)

print(
    summary_df.round(4).to_string(index=False)
)

print("\nFiles generated:")
print("- ablation_summary.csv")
print("- ablation_per_resume.csv")
print("- ablation_rankings.csv")
