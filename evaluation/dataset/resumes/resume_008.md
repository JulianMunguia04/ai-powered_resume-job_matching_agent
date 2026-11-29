# Yuki Tanaka
Machine Learning Engineer (NLP) · yuki.tanaka@example.com · Fictional City, FC · github.com/example-ytanaka

## Summary
ML engineer with three years of applied NLP experience, focused on document understanding
and retrieval systems. Have taken models from notebook to production service and maintained
them under real traffic.

## Technical Skills
Python, PyTorch, Hugging Face Transformers, spaCy, scikit-learn, NLP pipelines, Docker,
AWS SageMaker, SQL, Git, Kubernetes, Go, TensorFlow

## Experience

**Machine Learning Engineer — Fieldstone Analytics** · May 2023 – Present
- Shipped a document classification service (fine-tuned DeBERTa) to production; 94% F1 on a
  12-class internal benchmark, serving 300k documents/month.
- Built a semantic search pipeline using sentence embeddings plus a lexical fallback, improving
  retrieval nDCG@10 from 0.52 to 0.71.
- Packaged the service as a Docker image with a SageMaker endpoint; added drift monitoring and
  a retraining runbook.

**NLP Engineer — Mallow & Finch** · Sep 2022 – Apr 2023
- Built named-entity extraction pipelines in spaCy for contract review, reducing manual review
  time by 35%.
- Created the annotation guidelines and gold-standard set used for model evaluation.

## Projects

**Multilingual retrieval experiment** — Python, PyTorch, Hugging Face
Compared cross-encoder reranking against bi-encoder retrieval on a 50k-document corpus.

**Tokenizer playground** — Python
Small internal tool for comparing tokenisation across models.

## Education
MSc Artificial Intelligence — Northgate University, 2022
BSc Computer Science — Ridgeway University, 2020

## Certifications
AWS Certified Machine Learning – Specialty (2024)