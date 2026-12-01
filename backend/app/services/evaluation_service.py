
import csv
import json
import re
import unicodedata

from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from services.database import db
from models import Resume, Job

from services.hybrid_matching import (
    calculate_hybrid_matches,
    rerank_with_cross_encoder,
)

from services.matching_service import (
    resume_to_dict,
    job_to_dict,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVALUATION_DIR = PROJECT_ROOT / "Evaluation"
RESULTS_DIR = EVALUATION_DIR / "results"

METHODS = [
    "semantic",
    "bm25",
    "structured",
    "hybrid",
    "cross_encoder",
]

METHOD_LABELS = {
    "semantic": "Semantic",
    "bm25": "BM25",
    "structured": "Structured",
    "hybrid": "Hybrid",
    "cross_encoder": "Hybrid + Cross-Encoder",
}

RELEVANCE_THRESHOLD = 2
TOP_K = 5


# --------------------------------------------------
# DATASET HELPERS
# --------------------------------------------------

def normalize_name(value):
    """Normalize names for reliable manifest/database matching."""
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = value.casefold().strip()

    # Treat different dash characters consistently.
    value = re.sub(r"[\u2010-\u2015\u2212]", "-", value)

    # Normalize whitespace.
    value = re.sub(r"\s+", " ", value)

    return value


def read_csv_file(path):
    if not path.exists():
        raise FileNotFoundError(
            f"Required evaluation file not found: {path}"
        )

    with path.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as file:
        return list(csv.DictReader(file))


def load_manifest():
    rows = read_csv_file(
        EVALUATION_DIR / "Dataset_manifest.csv"
    )

    required_columns = {
        "id",
        "type",
        "title_or_name",
    }

    if not rows:
        raise ValueError("Dataset manifest is empty.")

    missing = required_columns - set(rows[0].keys())

    if missing:
        raise ValueError(
            f"Manifest is missing columns: {sorted(missing)}"
        )

    return rows


def load_relevance_labels():
    rows = read_csv_file(
        EVALUATION_DIR / "Relevance_labels.csv"
    )

    required_columns = {
        "resume_id",
        "job_id",
        "suggested_relevance_label",
    }

    if not rows:
        raise ValueError("Relevance labels file is empty.")

    missing = required_columns - set(rows[0].keys())

    if missing:
        raise ValueError(
            f"Relevance labels are missing columns: {sorted(missing)}"
        )

    return rows


def resolve_manifest_records(manifest):
    """
    Resolve dataset IDs to database records using:
      - title_or_name -> Job.title
      - title_or_name -> Resume.candidate_name

    Stops if a mapping is missing or ambiguous.
    """

    resume_entries = {}
    job_entries = {}

    for row in manifest:
        dataset_id = row["id"].strip()
        record_type = row["type"].strip().casefold()
        title_or_name = row["title_or_name"].strip()

        if not dataset_id or not title_or_name:
            raise ValueError(
                "Manifest contains an empty ID or title/name."
            )

        if record_type == "resume":
            target = resume_entries
        elif record_type == "job":
            target = job_entries
        else:
            raise ValueError(
                f"Unsupported manifest type '{record_type}' "
                f"for dataset ID '{dataset_id}'. "
                "Expected 'resume' or 'job'."
            )

        if dataset_id in target:
            raise ValueError(
                f"Duplicate manifest ID: {dataset_id}"
            )

        target[dataset_id] = title_or_name

    if len(resume_entries) != 20:
        raise ValueError(
            f"Expected 20 resumes in manifest; "
            f"found {len(resume_entries)}."
        )

    if len(job_entries) != 15:
        raise ValueError(
            f"Expected 15 jobs in manifest; "
            f"found {len(job_entries)}."
        )

    database_resumes = Resume.query.all()
    database_jobs = Job.query.all()

    resume_lookup = defaultdict(list)
    job_lookup = defaultdict(list)

    for resume in database_resumes:
        key = normalize_name(resume.candidate_name)
        resume_lookup[key].append(resume)

    for job in database_jobs:
        key = normalize_name(job.title)
        job_lookup[key].append(job)

    resolved_resumes = {}
    resolved_jobs = {}
    mapping_rows = []

    for dataset_id, candidate_name in resume_entries.items():
        key = normalize_name(candidate_name)
        matches = resume_lookup.get(key, [])

        if len(matches) != 1:
            raise ValueError(
                f"Resume mapping for '{dataset_id}' "
                f"('{candidate_name}') returned {len(matches)} "
                "database matches. Exactly one is required."
            )

        record = matches[0]
        resolved_resumes[dataset_id] = record

        mapping_rows.append({
            "dataset_id": dataset_id,
            "record_type": "resume",
            "title_or_name": candidate_name,
            "database_id": str(record.id),
        })

    for dataset_id, job_title in job_entries.items():
        key = normalize_name(job_title)
        matches = job_lookup.get(key, [])

        if len(matches) != 1:
            raise ValueError(
                f"Job mapping for '{dataset_id}' "
                f"('{job_title}') returned {len(matches)} "
                "database matches. Exactly one is required."
            )

        record = matches[0]
        resolved_jobs[dataset_id] = record

        mapping_rows.append({
            "dataset_id": dataset_id,
            "record_type": "job",
            "title_or_name": job_title,
            "database_id": str(record.id),
        })

    return resolved_resumes, resolved_jobs, mapping_rows


# --------------------------------------------------
# RELEVANCE VALIDATION
# --------------------------------------------------

def validate_relevance_labels(
    rows,
    resume_ids,
    job_ids,
):
    labels = {}

    for row in rows:
        resume_id = row["resume_id"].strip()
        job_id = row["job_id"].strip()

        try:
            relevance = int(
                row["suggested_relevance_label"]
            )
        except (ValueError, TypeError):
            raise ValueError(
                f"Invalid relevance label for "
                f"{resume_id}, {job_id}."
            )

        if relevance not in (0, 1, 2, 3):
            raise ValueError(
                f"Relevance must be 0, 1, 2, or 3. "
                f"Found {relevance} for {resume_id}, {job_id}."
            )

        if resume_id not in resume_ids:
            raise ValueError(
                f"Unknown resume ID in relevance labels: {resume_id}"
            )

        if job_id not in job_ids:
            raise ValueError(
                f"Unknown job ID in relevance labels: {job_id}"
            )

        pair = (resume_id, job_id)

        if pair in labels:
            raise ValueError(
                f"Duplicate relevance judgment: {pair}"
            )

        labels[pair] = relevance

    expected_pairs = {
        (resume_id, job_id)
        for resume_id in resume_ids
        for job_id in job_ids
    }

    actual_pairs = set(labels.keys())

    if actual_pairs != expected_pairs:
        missing = expected_pairs - actual_pairs
        extra = actual_pairs - expected_pairs

        raise ValueError(
            "Relevance-label coverage is invalid. "
            f"Missing pairs: {len(missing)}; "
            f"unexpected pairs: {len(extra)}."
        )

    if len(labels) != 300:
        raise ValueError(
            f"Expected 300 relevance judgments; found {len(labels)}."
        )

    return labels


# --------------------------------------------------
# RANKING METRICS
# --------------------------------------------------

def calculate_dcg(relevances):
    total = 0.0

    for rank, relevance in enumerate(relevances, start=1):
        gain = (2 ** relevance) - 1
        discount = 1 / __import__("math").log2(rank + 1)
        total += gain * discount

    return total


def calculate_ndcg(ranked_job_ids, resume_id, labels, all_job_ids):
    actual_relevances = [
        labels[(resume_id, job_id)]
        for job_id in ranked_job_ids[:TOP_K]
    ]

    ideal_relevances = sorted(
        [
            labels[(resume_id, job_id)]
            for job_id in all_job_ids
        ],
        reverse=True,
    )[:TOP_K]

    ideal_dcg = calculate_dcg(ideal_relevances)

    if ideal_dcg == 0:
        return 0.0

    return calculate_dcg(actual_relevances) / ideal_dcg


def calculate_precision_at_5(
    ranked_job_ids,
    resume_id,
    labels,
):
    top_jobs = ranked_job_ids[:TOP_K]

    relevant_count = sum(
        labels[(resume_id, job_id)] >= RELEVANCE_THRESHOLD
        for job_id in top_jobs
    )

    return relevant_count / TOP_K


def calculate_mrr(
    ranked_job_ids,
    resume_id,
    labels,
):
    for rank, job_id in enumerate(ranked_job_ids, start=1):
        if labels[(resume_id, job_id)] >= RELEVANCE_THRESHOLD:
            return 1 / rank

    return 0.0


# --------------------------------------------------
# CSV EXPORT
# --------------------------------------------------

def write_csv(path, rows, fieldnames):
    with path.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
        )

        writer.writeheader()
        writer.writerows(rows)


# --------------------------------------------------
# GRAPH GENERATION
# --------------------------------------------------

def generate_graphs(metrics_summary):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    metrics = [
        ("ndcg_at_5", "Mean nDCG@5", "NDCG@5"),
        ("precision_at_5", "Mean Precision@5", "Precision@5"),
        ("mrr", "Mean Reciprocal Rank", "MRR"),
    ]

    for metric_key, title, filename in metrics:
        methods = [
            row["method_label"]
            for row in metrics_summary
        ]

        values = [
            row[metric_key]
            for row in metrics_summary
        ]

        plt.figure(figsize=(10, 6))

        bars = plt.bar(methods, values)

        plt.title(title)
        plt.ylabel("Score")
        plt.ylim(0, 1.05)
        plt.xticks(rotation=20, ha="right")
        plt.grid(axis="y", alpha=0.25)

        for bar, value in zip(bars, values):
            plt.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.015,
                f"{value:.3f}",
                ha="center",
                va="bottom",
            )

        plt.tight_layout()

        plt.savefig(
            RESULTS_DIR / f"{filename.lower().replace('@', '_')}.png",
            dpi=300,
            bbox_inches="tight",
        )

        plt.close()


# --------------------------------------------------
# MAIN EXPERIMENT
# --------------------------------------------------

def run_matching_performance_experiment():
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest()
    relevance_rows = load_relevance_labels()

    resumes, jobs, mapping_rows = resolve_manifest_records(
        manifest
    )

    resume_ids = list(resumes.keys())
    job_ids = list(jobs.keys())

    labels = validate_relevance_labels(
        relevance_rows,
        set(resume_ids),
        set(job_ids),
    )

    # Prepare database records using the existing adapters.
    resume_data = {
        dataset_id: resume_to_dict(record)
        for dataset_id, record in resumes.items()
    }

    job_data = {
        dataset_id: job_to_dict(record)
        for dataset_id, record in jobs.items()
    }

    # Verify all records have analysis and embeddings.
    for dataset_id, resume in resume_data.items():
        if not resume["analysis"] or not resume["embedding"]:
            raise ValueError(
                f"Resume {dataset_id} has no analysis or embedding."
            )

    for dataset_id, job in job_data.items():
        if not job["analysis"] or not job["embedding"]:
            raise ValueError(
                f"Job {dataset_id} has no analysis or embedding."
            )

    # Verify all records are compatible with the same embedding model.
    embedding_models = {
        item["embedding_model"]
        for item in list(resume_data.values())
        + list(job_data.values())
    }

    if len(embedding_models) != 1:
        raise ValueError(
            "The evaluation dataset contains multiple embedding models: "
            f"{sorted(embedding_models)}"
        )

    # Map database UUIDs back to dataset IDs.
    database_job_to_dataset_id = {
        str(record.id): dataset_id
        for dataset_id, record in jobs.items()
    }

    pair_score_rows = []
    ranking_rows = []
    per_resume_metrics = {
        method: []
        for method in METHODS
    }

    # Evaluate each resume against all 15 jobs.
    for resume_id in resume_ids:
        resume = resume_data[resume_id]

        # Use the existing hybrid matching pipeline.
        # This calculates semantic, BM25, structured and hybrid scores.
        hybrid_results = calculate_hybrid_matches(
            resume,
            {
                str(jobs[job_id].id): job_data[job_id]
                for job_id in job_ids
            },
        )

        # Cross-Encoder reranks every candidate returned by hybrid.
        hybrid_results = rerank_with_cross_encoder(
            resume,
            hybrid_results,
            {
                str(jobs[job_id].id): job_data[job_id]
                for job_id in job_ids
            },
        )

        if len(hybrid_results) != len(job_ids):
            raise ValueError(
                f"{resume_id}: expected {len(job_ids)} compatible jobs, "
                f"but matching pipeline returned {len(hybrid_results)}. "
                "Check embedding compatibility and job analyses."
            )

        # Convert database job IDs back to dataset IDs.
        scores_by_job = {}

        for result in hybrid_results:
            dataset_job_id = database_job_to_dataset_id.get(
                result["job_id"]
            )

            if dataset_job_id is None:
                raise ValueError(
                    f"Unexpected database job ID: {result['job_id']}"
                )

            scores_by_job[dataset_job_id] = result["scores"]

        if set(scores_by_job.keys()) != set(job_ids):
            raise ValueError(
                f"{resume_id}: the scoring results do not contain "
                "exactly the 15 expected jobs."
            )

        # Export one score row per resume-job pair.
        for job_id in job_ids:
            scores = scores_by_job[job_id]

            pair_score_rows.append({
                "resume_id": resume_id,
                "job_id": job_id,
                "relevance_label": labels[(resume_id, job_id)],
                "is_relevant": int(
                    labels[(resume_id, job_id)] >= RELEVANCE_THRESHOLD
                ),
                "semantic": scores["semantic"],
                "bm25": scores["bm25"],
                "structured": scores["structured"],
                "hybrid": scores["hybrid"],
                "cross_encoder": scores["cross_encoder"],
            })

        # Independently rank all 15 jobs using each score.
        for method in METHODS:
            ranked_job_ids = sorted(
                job_ids,
                key=lambda job_id: (
                    -scores_by_job[job_id][method],
                    job_id,
                ),
            )

            ndcg = calculate_ndcg(
                ranked_job_ids,
                resume_id,
                labels,
                job_ids,
            )

            precision = calculate_precision_at_5(
                ranked_job_ids,
                resume_id,
                labels,
            )

            mrr = calculate_mrr(
                ranked_job_ids,
                resume_id,
                labels,
            )

            per_resume_metrics[method].append({
                "resume_id": resume_id,
                "ndcg_at_5": ndcg,
                "precision_at_5": precision,
                "mrr": mrr,
            })

            for rank, job_id in enumerate(
                ranked_job_ids,
                start=1,
            ):
                ranking_rows.append({
                    "resume_id": resume_id,
                    "method": method,
                    "method_label": METHOD_LABELS[method],
                    "rank": rank,
                    "job_id": job_id,
                    "job_title": job_data[job_id]["title"],
                    "score": scores_by_job[job_id][method],
                    "relevance_label": labels[(resume_id, job_id)],
                    "is_relevant": int(
                        labels[(resume_id, job_id)]
                        >= RELEVANCE_THRESHOLD
                    ),
                })

    # Average each metric across all 20 resumes.
    metrics_summary = []

    for method in METHODS:
        observations = per_resume_metrics[method]
        count = len(observations)

        if count != 20:
            raise ValueError(
                f"{method} has {count} evaluated resumes, expected 20."
            )

        metrics_summary.append({
            "method": method,
            "method_label": METHOD_LABELS[method],
            "ndcg_at_5": sum(
                row["ndcg_at_5"] for row in observations
            ) / count,
            "precision_at_5": sum(
                row["precision_at_5"] for row in observations
            ) / count,
            "mrr": sum(
                row["mrr"] for row in observations
            ) / count,
            "resume_count": count,
        })

    # Export all experiment files.
    write_csv(
        RESULTS_DIR / "record_mapping.csv",
        mapping_rows,
        [
            "dataset_id",
            "record_type",
            "title_or_name",
            "database_id",
        ],
    )

    write_csv(
        RESULTS_DIR / "pair_scores.csv",
        pair_score_rows,
        [
            "resume_id",
            "job_id",
            "relevance_label",
            "is_relevant",
            "semantic",
            "bm25",
            "structured",
            "hybrid",
            "cross_encoder",
        ],
    )

    write_csv(
        RESULTS_DIR / "ranking_results.csv",
        ranking_rows,
        [
            "resume_id",
            "method",
            "method_label",
            "rank",
            "job_id",
            "job_title",
            "score",
            "relevance_label",
            "is_relevant",
        ],
    )

    write_csv(
        RESULTS_DIR / "metrics_summary.csv",
        metrics_summary,
        [
            "method",
            "method_label",
            "ndcg_at_5",
            "precision_at_5",
            "mrr",
            "resume_count",
        ],
    )

    generate_graphs(metrics_summary)

    output = {
        "experiment": "Experiment 1 - Matching Performance",
        "resume_count": len(resume_ids),
        "job_count": len(job_ids),
        "pair_count": len(pair_score_rows),
        "methods": len(METHODS),
        "scored_results": len(pair_score_rows) * len(METHODS),
        "relevance_threshold": RELEVANCE_THRESHOLD,
        "ndcg_gain": "2^relevance - 1",
        "ranking_cutoff": TOP_K,
        "metrics": metrics_summary,
        "files": [
            "record_mapping.csv",
            "pair_scores.csv",
            "ranking_results.csv",
            "metrics_summary.csv",
            "ndcg_5.png",
            "precision_5.png",
            "mrr.png",
        ],
    }

    with (
        RESULTS_DIR / "experiment_results.json"
    ).open("w", encoding="utf-8") as file:
        json.dump(output, file, indent=4)

    return output
