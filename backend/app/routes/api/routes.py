
# Routes for /api

import csv
import json
import math
import re
import unicodedata

from pathlib import Path
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from flask import Blueprint, jsonify, current_app

from services.database import db
from services.matching_service import resume_to_dict, job_to_dict
from services.hybrid_matching import (
    calculate_hybrid_matches,
    rerank_with_cross_encoder,
)

from models import Resume, Job

from .jobs import jobs_bp
from .resumes import resumes_bp
from .matches import matches_bp


api_bp = Blueprint("api", __name__)

api_bp.register_blueprint(jobs_bp, url_prefix="/jobs")
api_bp.register_blueprint(resumes_bp, url_prefix="/resumes")
api_bp.register_blueprint(matches_bp, url_prefix="/matches")


# ==================================================
# EXPERIMENT 1: MATCHING PERFORMANCE
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parents[3]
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
    value = unicodedata.normalize(
        "NFKC",
        str(value or "")
    ).casefold().strip()

    value = re.sub(
        r"[\u2010-\u2015\u2212]",
        "-",
        value
    )

    return re.sub(r"\s+", " ", value)


def read_csv(path):
    if not path.exists():
        raise FileNotFoundError(
            f"File not found: {path}"
        )

    with path.open(
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as file:
        return list(csv.DictReader(file))


def load_manifest():
    rows = read_csv(
        EVALUATION_DIR / "Dataset_manifest.csv"
    )

    required = {
        "id",
        "type",
        "title_or_name",
    }

    if not rows or not required.issubset(rows[0]):
        raise ValueError(
            "Dataset_manifest.csv has missing columns."
        )

    return rows


def load_labels():
    rows = read_csv(
        EVALUATION_DIR / "Relevance_labels.csv"
    )

    required = {
        "resume_id",
        "job_id",
        "suggested_relevance_label",
    }

    if not rows or not required.issubset(rows[0]):
        raise ValueError(
            "Relevance_labels.csv has missing columns."
        )

    return rows


# --------------------------------------------------
# DATABASE MAPPING
# --------------------------------------------------

def resolve_records(manifest):

    resume_entries = {}
    job_entries = {}

    for row in manifest:

        dataset_id = row["id"].strip()
        record_type = row["type"].strip().casefold()
        name = row["title_or_name"].strip()

        if record_type == "resume":
            target = resume_entries
        elif record_type == "job":
            target = job_entries
        else:
            raise ValueError(
                f"Unknown manifest type: {record_type}"
            )

        if not dataset_id or not name:
            raise ValueError(
                "Manifest contains an empty ID or name."
            )

        if dataset_id in target:
            raise ValueError(
                f"Duplicate manifest ID: {dataset_id}"
            )

        target[dataset_id] = name

    if len(resume_entries) != 20:
        raise ValueError(
            f"Expected 20 resumes, found {len(resume_entries)}."
        )

    if len(job_entries) != 15:
        raise ValueError(
            f"Expected 15 jobs, found {len(job_entries)}."
        )

    resume_lookup = defaultdict(list)
    job_lookup = defaultdict(list)

    for resume in Resume.query.all():
        resume_lookup[
            normalize_name(resume.candidate_name)
        ].append(resume)

    for job in Job.query.all():
      normalized_title = normalize_name(job.title)
      job_lookup[normalized_title].append(job)

      if " - " in normalized_title:
          base_title = normalized_title.split(" - ", 1)[0].strip()
          job_lookup[base_title].append(job)


    resumes = {}
    jobs = {}
    mapping_rows = []

    for dataset_id, name in resume_entries.items():

        matches = resume_lookup.get(
            normalize_name(name),
            []
        )

        if len(matches) != 1:
            raise ValueError(
                f"Resume '{name}' matched {len(matches)} "
                "database records. Exactly one is required."
            )

        record = matches[0]
        resumes[dataset_id] = record

        mapping_rows.append({
            "dataset_id": dataset_id,
            "type": "resume",
            "title_or_name": name,
            "database_id": str(record.id),
        })

    for dataset_id, name in job_entries.items():

        matches = job_lookup.get(
            normalize_name(name),
            []
        )

        if len(matches) != 1:
            raise ValueError(
                f"Job '{name}' matched {len(matches)} "
                "database records. Exactly one is required."
            )

        record = matches[0]
        jobs[dataset_id] = record

        mapping_rows.append({
            "dataset_id": dataset_id,
            "type": "job",
            "title_or_name": name,
            "database_id": str(record.id),
        })

    return resumes, jobs, mapping_rows


# --------------------------------------------------
# RELEVANCE VALIDATION
# --------------------------------------------------

def validate_labels(rows, resume_ids, job_ids):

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
                f"Invalid relevance label: {row}"
            )

        if relevance not in (0, 1, 2, 3):
            raise ValueError(
                f"Relevance must be between 0 and 3: {row}"
            )

        if resume_id not in resume_ids:
            raise ValueError(
                f"Unknown resume ID: {resume_id}"
            )

        if job_id not in job_ids:
            raise ValueError(
                f"Unknown job ID: {job_id}"
            )

        pair = (resume_id, job_id)

        if pair in labels:
            raise ValueError(
                f"Duplicate relevance judgment: {pair}"
            )

        labels[pair] = relevance

    expected = {
        (resume_id, job_id)
        for resume_id in resume_ids
        for job_id in job_ids
    }

    if set(labels) != expected:
        raise ValueError(
            "Relevance labels do not contain exactly "
            "the expected 300 resume-job pairs."
        )

    return labels


# --------------------------------------------------
# METRICS
# --------------------------------------------------

def calculate_dcg(relevances):

    total = 0.0

    for rank, relevance in enumerate(
        relevances,
        start=1
    ):
        gain = (2 ** relevance) - 1
        discount = math.log2(rank + 1)

        total += gain / discount

    return total


def calculate_ndcg(ranked_jobs, resume_id, labels, all_jobs):

    actual = [
        labels[(resume_id, job_id)]
        for job_id in ranked_jobs[:TOP_K]
    ]

    ideal = sorted(
        [
            labels[(resume_id, job_id)]
            for job_id in all_jobs
        ],
        reverse=True
    )[:TOP_K]

    ideal_dcg = calculate_dcg(ideal)

    if ideal_dcg == 0:
        return 0.0

    return calculate_dcg(actual) / ideal_dcg


def calculate_precision(ranked_jobs, resume_id, labels):

    top_jobs = ranked_jobs[:TOP_K]

    relevant = sum(
        labels[(resume_id, job_id)] >= RELEVANCE_THRESHOLD
        for job_id in top_jobs
    )

    return relevant / TOP_K


def calculate_mrr(ranked_jobs, resume_id, labels):

    for rank, job_id in enumerate(
        ranked_jobs,
        start=1
    ):
        if labels[(resume_id, job_id)] >= RELEVANCE_THRESHOLD:
            return 1.0 / rank

    return 0.0


# --------------------------------------------------
# EXPORT HELPERS
# --------------------------------------------------

def export_csv(filename, rows, columns):

    RESULTS_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    with (
        RESULTS_DIR / filename
    ).open(
        "w",
        encoding="utf-8",
        newline=""
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=columns
        )

        writer.writeheader()
        writer.writerows(rows)


def generate_graphs(summary):

    graph_settings = [
        ("ndcg_at_5", "Mean nDCG@5", "ndcg_5.png"),
        ("precision_at_5", "Mean Precision@5", "precision_5.png"),
        ("mrr", "Mean Reciprocal Rank", "mrr.png"),
    ]

    for metric, title, filename in graph_settings:

        methods = [
            row["method_label"]
            for row in summary
        ]

        scores = [
            row[metric]
            for row in summary
        ]

        plt.figure(figsize=(10, 6))

        bars = plt.bar(methods, scores)

        plt.title(title)
        plt.ylabel("Score")
        plt.ylim(0, 1.05)
        plt.xticks(
            rotation=20,
            ha="right"
        )
        plt.grid(
            axis="y",
            alpha=0.25
        )

        for bar, score in zip(bars, scores):

            plt.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.015,
                f"{score:.3f}",
                ha="center"
            )

        plt.tight_layout()

        plt.savefig(
            RESULTS_DIR / filename,
            dpi=300,
            bbox_inches="tight"
        )

        plt.close()


# --------------------------------------------------
# RUN EXPERIMENT
# --------------------------------------------------

def run_experiment():

    RESULTS_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    manifest = load_manifest()
    relevance_rows = load_labels()

    resumes, jobs, mapping_rows = resolve_records(
        manifest
    )

    resume_ids = list(resumes.keys())
    job_ids = list(jobs.keys())

    labels = validate_labels(
        relevance_rows,
        set(resume_ids),
        set(job_ids)
    )

    resume_data = {
        dataset_id: resume_to_dict(record)
        for dataset_id, record in resumes.items()
    }

    job_data = {
        dataset_id: job_to_dict(record)
        for dataset_id, record in jobs.items()
    }

    # Validate analyses and embeddings.
    for dataset_id, resume in resume_data.items():

        if not resume["analysis"] or not resume["embedding"]:
            raise ValueError(
                f"Resume {dataset_id} has missing analysis or embedding."
            )

    for dataset_id, job in job_data.items():

        if not job["analysis"] or not job["embedding"]:
            raise ValueError(
                f"Job {dataset_id} has missing analysis or embedding."
            )

    # Ensure a common embedding model and dimensions.
    embedding_models = {
        item["embedding_model"]
        for item in (
            list(resume_data.values())
            + list(job_data.values())
        )
    }

    embedding_dimensions = {
        len(item["embedding"])
        for item in (
            list(resume_data.values())
            + list(job_data.values())
        )
    }

    if len(embedding_models) != 1 or len(embedding_dimensions) != 1:
        raise ValueError(
            "All evaluation records must use the same embedding "
            "model and dimensions."
        )

    db_job_to_dataset = {
        str(record.id): dataset_id
        for dataset_id, record in jobs.items()
    }

    pair_rows = []
    ranking_rows = []

    metric_results = {
        method: []
        for method in METHODS
    }

    # Evaluate each resume against all 15 jobs.
    for resume_id in resume_ids:

        resume = resume_data[resume_id]

        database_jobs = {
            str(jobs[job_id].id): job_data[job_id]
            for job_id in job_ids
        }

        # Existing hybrid matching algorithm.
        matches = calculate_hybrid_matches(
            resume,
            database_jobs
        )

        # Existing Cross-Encoder reranking algorithm.
        matches = rerank_with_cross_encoder(
            resume,
            matches,
            database_jobs
        )

        if len(matches) != 15:
            raise ValueError(
                f"{resume_id}: expected 15 matching jobs, "
                f"received {len(matches)}."
            )

        scores_by_job = {}

        for match in matches:

            dataset_job_id = db_job_to_dataset.get(
                match["job_id"]
            )

            if dataset_job_id is None:
                raise ValueError(
                    f"Unexpected job returned: {match['job_id']}"
                )

            scores_by_job[dataset_job_id] = match["scores"]

        if set(scores_by_job) != set(job_ids):
            raise ValueError(
                f"{resume_id}: not all 15 jobs were scored."
            )

        # Export pair scores.
        for job_id in job_ids:

            scores = scores_by_job[job_id]
            relevance = labels[(resume_id, job_id)]

            pair_rows.append({
                "resume_id": resume_id,
                "job_id": job_id,
                "relevance_label": relevance,
                "is_relevant": int(
                    relevance >= RELEVANCE_THRESHOLD
                ),
                "semantic": scores["semantic"],
                "bm25": scores["bm25"],
                "structured": scores["structured"],
                "hybrid": scores["hybrid"],
                "cross_encoder": scores["cross_encoder"],
            })

        # Rank independently using each method.
        for method in METHODS:

            ranked_jobs = sorted(
                job_ids,
                key=lambda job_id: (
                    -scores_by_job[job_id][method],
                    job_id
                )
            )

            ndcg = calculate_ndcg(
                ranked_jobs,
                resume_id,
                labels,
                job_ids
            )

            precision = calculate_precision(
                ranked_jobs,
                resume_id,
                labels
            )

            mrr = calculate_mrr(
                ranked_jobs,
                resume_id,
                labels
            )

            metric_results[method].append({
                "resume_id": resume_id,
                "ndcg_at_5": ndcg,
                "precision_at_5": precision,
                "mrr": mrr,
            })

            for rank, job_id in enumerate(
                ranked_jobs,
                start=1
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

    # Aggregate metrics across all 20 resumes.
    summary = []

    for method in METHODS:

        observations = metric_results[method]

        if len(observations) != 20:
            raise ValueError(
                f"{method}: expected 20 evaluated resumes."
            )

        summary.append({
            "method": method,
            "method_label": METHOD_LABELS[method],
            "ndcg_at_5": sum(
                row["ndcg_at_5"]
                for row in observations
            ) / 20,
            "precision_at_5": sum(
                row["precision_at_5"]
                for row in observations
            ) / 20,
            "mrr": sum(
                row["mrr"]
                for row in observations
            ) / 20,
            "resume_count": 20,
        })

    # Save all outputs.
    export_csv(
        "record_mapping.csv",
        mapping_rows,
        [
            "dataset_id",
            "type",
            "title_or_name",
            "database_id",
        ]
    )

    export_csv(
        "pair_scores.csv",
        pair_rows,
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
        ]
    )

    export_csv(
        "ranking_results.csv",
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
        ]
    )

    export_csv(
        "metrics_summary.csv",
        summary,
        [
            "method",
            "method_label",
            "ndcg_at_5",
            "precision_at_5",
            "mrr",
            "resume_count",
        ]
    )

    generate_graphs(summary)

    output = {
        "experiment": "Experiment 1 - Matching Performance",
        "resumes": 20,
        "jobs": 15,
        "pairs": len(pair_rows),
        "methods": len(METHODS),
        "total_scored_results": len(pair_rows) * len(METHODS),
        "relevance_threshold": RELEVANCE_THRESHOLD,
        "ranking_cutoff": TOP_K,
        "metrics": summary,
    }

    with (
        RESULTS_DIR / "experiment_results.json"
    ).open(
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            output,
            file,
            indent=4
        )

    return output


# --------------------------------------------------
# EXPERIMENT API ENDPOINT
# --------------------------------------------------

@api_bp.route(
    "/evaluation/matching-performance",
    methods=["POST"]
)
def matching_performance_experiment():

    try:

        current_app.logger.info(
            "Starting Experiment 1."
        )

        results = run_experiment()

        return jsonify({
            "success": True,
            "message": "Experiment 1 completed successfully.",
            "results": results,
        }), 200

    except (ValueError, FileNotFoundError) as error:

        current_app.logger.warning(
            "Experiment validation failed: %s",
            str(error)
        )

        return jsonify({
            "success": False,
            "error": str(error),
        }), 400

    except Exception as error:

        db.session.rollback()

        current_app.logger.exception(
            "Experiment 1 failed."
        )

        return jsonify({
            "success": False,
            "error": "Experiment 1 failed.",
            "details": str(error),
        }), 500
