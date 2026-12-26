# Data Profiler Agent Skill

A reusable Agent Skill for profiling CSV and Excel
datasets using Python and analytical methodology.

## Features

- Data completeness and uniqueness
- Candidate keys and data grain
- Numeric distributions and potential outliers
- Text and categorical consistency
- Temporal coverage
- Functional dependencies
- Missingness relationships
- Structured JSON reports

## Getting started

Install dependencies:

    uv pip install -r requirements.txt

Run the profiler:

    uv run python scripts/profile_data.py "dataset.csv"

## Use as an Agent Skill

1. Download the skill package.
2. Upload it to a compatible AI assistant.
3. Attach a dataset.
4. Ask the assistant to profile it using the data-profiler skill.

## Tested datasets

- UCI Online Retail: 541,909 records
- dunnhumby Complete Journey transactions: 2,595,732 records

The profiler preserves the original data and identifies
potential analytical risks without automatically cleaning it.

## Author

Anthonette Adanyin