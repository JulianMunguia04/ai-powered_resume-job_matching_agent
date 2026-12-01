# Priya Raghunathan
Backend Software Engineer · priya.raghunathan@example.com · Fictional City, FC · github.com/example-priya

## Professional Summary
Backend engineer with three years of experience building and maintaining Python web services
in high-volume transactional environments. Comfortable owning a service end to end, from schema
design through deployment and on-call. Focused on clean API contracts and test coverage.

## Technical Skills
Python, Django, Django REST Framework, PostgreSQL, Redis, Celery, Docker, pytest, Git,
AWS (EC2, S3), Kubernetes, Apache Kafka

## Employment History

**Backend Engineer — Ardent Ledger** · Mar 2023 – Present
- Own the payments reconciliation API (Django REST Framework, PostgreSQL), serving ~4M requests/day.
- Cut p95 latency on the ledger query endpoint from 840 ms to 210 ms by adding Redis caching and
  rewriting two N+1 ORM queries.
- Raised test coverage from 61% to 88% and introduced pytest fixtures used across three teams.
- Containerised two legacy services and moved deployment to a GitHub Actions pipeline.

**Software Developer — Bramble Works** · Jun 2021 – Feb 2023
- Built customer-facing REST endpoints in Django for a B2B ordering portal (12k monthly users).
- Designed the PostgreSQL schema for multi-tenant order history; wrote migrations with zero downtime.
- Integrated a third-party payment gateway and handled idempotency and retry logic.

## Projects

**Order Sync Service** — Python, Celery, Redis, PostgreSQL
Background worker that reconciles order state between two internal systems; processes ~50k jobs/day
with retry and dead-letter handling.

**Ops Dashboard** — Django, Chart.js
Internal read-only dashboard surfacing reconciliation failures to support staff.

## Education
BSc Computer Science — Ridgeway University, 2021

## Certifications
AWS Certified Cloud Practitioner (2024)