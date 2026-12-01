
import csv
import re
import sys
from pathlib import Path
from collections import Counter

# ---------------------------------------------------------
# Import the existing Flask application and database models
# ---------------------------------------------------------

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from main import app
from models import Resume


# ---------------------------------------------------------
# Output directory
# ---------------------------------------------------------

OUTPUT_DIR = Path(__file__).resolve().parent / "results"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------
# Skill aliases
# Helps recognize common variations in resume wording.
# ---------------------------------------------------------

ALIASES = {
    "javascript": ["javascript", "js"],
    "typescript": ["typescript", "ts"],
    "postgresql": ["postgresql", "postgres"],
    "node.js": ["node.js", "nodejs", "node js"],
    "react": ["react", "react.js", "reactjs"],
    "next.js": ["next.js", "nextjs", "next js"],
    "scikit-learn": ["scikit-learn", "scikit learn", "sklearn"],
    "machine learning": ["machine learning", "ml"],
    "natural language processing": ["natural language processing", "nlp"],
    "amazon web services": ["amazon web services", "aws"],
    "google cloud": ["google cloud", "gcp"],
    "c++": ["c++"],
    "c#": ["c#"],
    "ci/cd": ["ci/cd", "continuous integration", "continuous delivery"],
    "rest api": ["rest api", "restful api", "restful apis"],
    "sql": ["sql"],
    "html": ["html"],
    "css": ["css"],
}


# ---------------------------------------------------------
# Resume section detection
# ---------------------------------------------------------

SECTION_PATTERNS = {
    "skills": re.compile(
        r"^(technical\s+skills|skills|core\s+competencies|"
        r"technical\s+competencies|technologies|tech\s+stack)$",
        re.I
    ),
    "experience": re.compile(
        r"^(professional\s+experience|work\s+experience|"
        r"employment\s+history|experience|work\s+history)$",
        re.I
    ),
    "projects": re.compile(
        r"^(projects|personal\s+projects|academic\s+projects|"
        r"selected\s+projects|project\s+experience)$",
        re.I
    ),
    "education": re.compile(
        r"^(education|academic\s+background|qualifications)$",
        re.I
    ),
    "certifications": re.compile(
        r"^(certifications|certificates|professional\s+certifications)$",
        re.I
    ),
    "summary": re.compile(
        r"^(professional\s+summary|summary|profile|objective|"
        r"career\s+objective)$",
        re.I
    ),
}


def identify_sections(raw_text):
    """
    Assign each line of a resume to a likely section.

    This is heuristic: resumes do not all use the same formatting.
    """

    lines = raw_text.splitlines()
    sections = []
    current_section = "other"

    for line in lines:
        cleaned = line.strip().strip(":").strip()

        if cleaned:
            for section_name, pattern in SECTION_PATTERNS.items():
                if pattern.fullmatch(cleaned):
                    current_section = section_name
                    break

        sections.append(current_section)

    return lines, sections


# ---------------------------------------------------------
# Skill text matching
# ---------------------------------------------------------

def get_skill_variants(skill_name):
    normalized = skill_name.strip().lower()

    variants = ALIASES.get(normalized, [normalized])

    # Include the original skill name.
    if normalized not in variants:
        variants = variants + [normalized]

    return variants


def find_skill_occurrences(skill_name, raw_text):
    """
    Find occurrences of a skill using exact phrase matching
    and common aliases.

    Returns the matching text and its approximate location.
    """

    lines, sections = identify_sections(raw_text)
    occurrences = []

    variants = get_skill_variants(skill_name)

    for line_index, line in enumerate(lines):
        for variant in variants:

            # Avoid matching short skills such as C or R
            # inside unrelated words.
            if len(variant) == 1:
                pattern = (
                    r"(?<![A-Za-z0-9])"
                    + re.escape(variant)
                    + r"(?![A-Za-z0-9])"
                )
            else:
                pattern = (
                    r"(?<![A-Za-z0-9])"
                    + re.escape(variant)
                    + r"(?![A-Za-z0-9])"
                )

            if re.search(pattern, line, re.I):
                occurrences.append({
                    "section": sections[line_index],
                    "line": line.strip(),
                    "variant": variant,
                    "line_number": line_index + 1
                })

                break

    return occurrences


# ---------------------------------------------------------
# Candidate evidence classification
# ---------------------------------------------------------

def classify_skill(occurrences):

    if not occurrences:
        return "not_found_in_text"

    detected_sections = {
        occurrence["section"]
        for occurrence in occurrences
    }

    # A skill appearing in professional experience or projects
    # is a candidate for demonstrated practical evidence.
    if "experience" in detected_sections or "projects" in detected_sections:
        return "potentially_demonstrated"

    # A skill appearing only in the skills section is
    # classified as listed-only.
    if detected_sections == {"skills"}:
        return "listed_only"

    # Found somewhere, but the resume structure does not
    # establish whether practical experience exists.
    return "found_unclear"


# ---------------------------------------------------------
# Extract skills from the existing JSONB analysis
# ---------------------------------------------------------

def extract_skills(analysis):

    if not isinstance(analysis, dict):
        return []

    skills = analysis.get("skills", [])

    if isinstance(skills, dict):
        skills = skills.get("items", [])

    if not isinstance(skills, list):
        return []

    extracted = []

    for skill in skills:

        if isinstance(skill, str):
            extracted.append({
                "name": skill,
                "evidence": "",
                "evidence_details": ""
            })

        elif isinstance(skill, dict):

            name = skill.get("name") or skill.get("skill")

            if not name:
                continue

            extracted.append({
                "name": str(name),
                "evidence": skill.get("evidence", ""),
                "evidence_details": skill.get("evidence_details", "")
            })

    return extracted


# ---------------------------------------------------------
# Main evaluation
# ---------------------------------------------------------

def run_evaluation():

    audit_rows = []
    resume_count = 0
    resumes_without_skills = 0

    with app.app_context():

        # Read-only database query.
        resumes = Resume.query.order_by(Resume.created_at).all()

        print(f"\nRetrieved {len(resumes)} resumes.")

        for resume in resumes:

            resume_count += 1

            raw_text = resume.raw_text or ""
            analysis = resume.analysis or {}

            skills = extract_skills(analysis)

            if not skills:
                resumes_without_skills += 1

            seen_skills = set()

            for skill in skills:

                name = skill["name"].strip()

                if not name:
                    continue

                # Avoid duplicate skill records within one resume.
                normalized_name = name.lower()

                if normalized_name in seen_skills:
                    continue

                seen_skills.add(normalized_name)

                occurrences = find_skill_occurrences(
                    name,
                    raw_text
                )

                candidate_classification = classify_skill(
                    occurrences
                )

                detected_sections = sorted({
                    occurrence["section"]
                    for occurrence in occurrences
                })

                evidence_lines = [
                    occurrence["line"]
                    for occurrence in occurrences
                ]

                audit_rows.append({

                    "resume_id": str(resume.id),

                    "candidate_name": (
                        resume.candidate_name or "Unknown"
                    ),

                    "skill": name,

                    "system_evidence": str(
                        skill["evidence"]
                    ),

                    "system_evidence_details": str(
                        skill["evidence_details"]
                    ),

                    "found_in_original_resume": (
                        "yes" if occurrences else "no"
                    ),

                    "detected_sections": ", ".join(
                        detected_sections
                    ),

                    "program_classification": (
                        candidate_classification
                    ),

                    "matched_resume_text": " | ".join(
                        evidence_lines
                    ),

                    # These fields are intentionally left
                    # blank for independent human verification.
                    "verified_classification": "",

                    "verification_notes": ""

                })

    # -----------------------------------------------------
    # Export detailed audit CSV
    # -----------------------------------------------------

    audit_path = OUTPUT_DIR / "skill_audit.csv"

    fieldnames = list(audit_rows[0].keys()) if audit_rows else []

    if audit_rows:
        with open(
            audit_path,
            "w",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=fieldnames
            )

            writer.writeheader()
            writer.writerows(audit_rows)

    # -----------------------------------------------------
    # Aggregate summary
    # -----------------------------------------------------

    classification_counts = Counter(
        row["program_classification"]
        for row in audit_rows
    )

    system_evidence_counts = Counter(
        row["system_evidence"]
        for row in audit_rows
    )

    total_skills = len(audit_rows)

    summary_rows = [

        {
            "metric": "Total resumes",
            "value": resume_count
        },

        {
            "metric": "Resumes without extracted skills",
            "value": resumes_without_skills
        },

        {
            "metric": "Total unique resume-skill records",
            "value": total_skills
        },

        {
            "metric": "Potentially demonstrated",
            "value": classification_counts[
                "potentially_demonstrated"
            ]
        },

        {
            "metric": "Listed only",
            "value": classification_counts[
                "listed_only"
            ]
        },

        {
            "metric": "Found but unclear",
            "value": classification_counts[
                "found_unclear"
            ]
        },

        {
            "metric": "Not found in original resume",
            "value": classification_counts[
                "not_found_in_text"
            ]
        }

    ]

    summary_path = OUTPUT_DIR / "skill_evaluation_summary.csv"

    with open(
        summary_path,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=["metric", "value"]
        )

        writer.writeheader()
        writer.writerows(summary_rows)

    # -----------------------------------------------------
    # Export records needing manual verification
    # -----------------------------------------------------

    review_rows = [
        row for row in audit_rows
        if row["program_classification"] in (
            "found_unclear",
            "not_found_in_text"
        )
    ]

    review_path = OUTPUT_DIR / "skill_manual_review.csv"

    if review_rows:

        with open(
            review_path,
            "w",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=fieldnames
            )

            writer.writeheader()
            writer.writerows(review_rows)

    # -----------------------------------------------------
    # Export system evidence distribution
    # -----------------------------------------------------

    evidence_path = OUTPUT_DIR / "system_evidence_distribution.csv"

    with open(
        evidence_path,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.writer(file)

        writer.writerow(["system_evidence", "count"])

        for evidence, count in system_evidence_counts.items():
            writer.writerow([evidence, count])

    # -----------------------------------------------------
    # Generate chart
    # -----------------------------------------------------

    try:
        import matplotlib.pyplot as plt

        labels = [
            "Potentially demonstrated",
            "Listed only",
            "Found unclear",
            "Not found"
        ]

        values = [
            classification_counts["potentially_demonstrated"],
            classification_counts["listed_only"],
            classification_counts["found_unclear"],
            classification_counts["not_found_in_text"]
        ]

        plt.figure(figsize=(10, 6))

        bars = plt.bar(labels, values)

        plt.title("Resume Skill Evidence Classification")
        plt.xlabel("Classification")
        plt.ylabel("Number of Skills")

        plt.xticks(rotation=15, ha="right")

        for bar, value in zip(bars, values):
            plt.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height(),
                str(value),
                ha="center",
                va="bottom"
            )

        plt.tight_layout()

        chart_path = OUTPUT_DIR / "skill_evaluation_chart.png"

        plt.savefig(chart_path, dpi=300)
        plt.close()

        print(f"Chart saved: {chart_path}")

    except ImportError:
        print(
            "\nMatplotlib is not installed. "
            "CSV reports were still generated."
        )

    # -----------------------------------------------------
    # Final output
    # -----------------------------------------------------

    print("\n" + "=" * 55)
    print("SKILL RELIABILITY EXPERIMENT")
    print("=" * 55)

    print(f"Resumes evaluated: {resume_count}")
    print(f"Skill records evaluated: {total_skills}")

    for label, count in classification_counts.items():
        print(f"{label}: {count}")

    print("\nGenerated files:")
    print(f"1. {audit_path}")
    print(f"2. {summary_path}")
    print(f"3. {review_path}")
    print(f"4. {evidence_path}")

    print("\nEvaluation completed.")


if __name__ == "__main__":
    run_evaluation()
