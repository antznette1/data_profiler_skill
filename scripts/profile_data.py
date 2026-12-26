import argparse
import json
from itertools import combinations
from pathlib import Path

import pandas as pd


# Let the same script work with different datasets and business rules.
parser = argparse.ArgumentParser(description="Profile a CSV or Excel dataset.")
parser.add_argument("file", type=Path)
parser.add_argument("--sheet", default=None)
parser.add_argument("--identifiers", nargs="+", default=[])
parser.add_argument("--dates", nargs="+", default=[])
parser.add_argument("--grain", nargs="+", default=[])
parser.add_argument("--dependency", nargs=2, action="append", default=[])
args = parser.parse_args()

file = args.file

if file.suffix.lower() == ".csv":
    df = pd.read_csv(file, low_memory=False)
elif file.suffix.lower() == ".xlsx":
    df = pd.read_excel(file, sheet_name=args.sheet or 0)
else:
    parser.error("Please provide a CSV or XLSX file.")

rows, columns = df.shape

if rows == 0:
    parser.error("The dataset contains no records.")

# Check the supplied column names before running any calculations.
requested = args.identifiers + args.dates + args.grain
for left, right in args.dependency:
    if left == right:
        parser.error("A dependency requires two different columns.")
    requested.extend([left, right])

unknown = set(requested) - set(df.columns)
if unknown:
    parser.error(f"Unknown columns: {sorted(unknown)}")


# Convert pandas tables into JSON-friendly records, preserving missing values.
def records(table):
    return json.loads(table.to_json(orient="records", date_format="iso"))


# 1. Structure and completeness
# Calculate the basic statistics once and reuse them throughout the report.
profile = pd.DataFrame({
    "data_type": df.dtypes.astype(str),
    "missing": df.isna().sum(),
    "unique": df.nunique()
})

observed = rows - profile["missing"]
profile["missing_pct"] = (profile["missing"] / rows * 100).round(2)
profile["uniqueness_pct"] = (profile["unique"] / observed * 100).round(2)

duplicates = int(df.duplicated().sum())

report = {
    "file": file.name,
    "sheet": (args.sheet or 0) if file.suffix.lower() == ".xlsx" else None,
    "rows": rows,
    "columns": columns,
    "memory_mb": round(df.memory_usage(deep=True).sum() / 1024**2, 2),
    "column_profile": records(profile.rename_axis("column").reset_index()),
    "empty_columns": profile.index[observed == 0].tolist(),
    "constant_observed_columns": profile.index[profile["unique"] == 1].tolist(),
    "empty_rows": int(df.isna().all(axis=1).sum()),
    "repeated_rows": duplicates,
    "repeated_rows_pct": round(duplicates / rows * 100, 2)
}


# 2. Potential keys
# A key must identify every row and cannot contain missing values.
complete = profile[profile["missing"] == 0]
single_keys = complete.index[complete["unique"] == rows].tolist()

# Restrict the pair search to ten eligible columns to control runtime.
candidates = complete[
    complete["unique"].between(2, rows - 1)
].sort_values("unique", ascending=False).head(10).index

pair_keys = []

# Exact repeated rows rule out every possible key on the original data.
if not duplicates:
    for first, second in combinations(candidates, 2):
        if not df.duplicated([first, second]).any():
            pair_keys.append([first, second])

report["keys"] = {
    "single_column": single_keys,
    "two_column": pair_keys,
    "pair_search_skipped": bool(duplicates),
    "pair_search_columns": [] if duplicates else candidates.tolist()
}


# 3. Text consistency and possible semantic types
# Normalise only a temporary series; never change the source dataset.
report["text_profile"] = {}

for col in df.select_dtypes(include=["object", "string", "category"]):
    values = df[col].dropna()
    types = values.map(lambda value: type(value).__name__)
    text = values[types == "str"].astype("string")
    trimmed = text.str.strip()
    nonblank = trimmed[trimmed != ""]

    numeric_text = pd.to_numeric(nonblank, errors="coerce")

    report["text_profile"][col] = {
        "value_types": {str(k): int(v) for k, v in types.value_counts().items()},
        "blank_strings": int(trimmed.eq("").sum()),
        "surrounding_whitespace": int(text.ne(trimmed).sum()),
        "distinct_reduction_after_normalisation": int(
            text.nunique() - trimmed.str.casefold().nunique()
        ),
        "nonblank_text_values": len(nonblank),
        "numeric_text_values": int(numeric_text.notna().sum()),
        "iso_date_like_values": int(
            nonblank.str.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])").sum()
        )
    }


# 4. Numeric distributions
# Exclude known identifiers: their averages and outliers are not meaningful.
numeric = df.select_dtypes(include="number").drop(
    columns=args.identifiers, errors="ignore"
)

report["numeric_profile"] = []
report["strong_correlations"] = []

if len(numeric.columns):
    infinite = numeric.isin([float("inf"), float("-inf")])
    numeric = numeric.mask(infinite)

    summary = numeric.describe().T
    summary["infinite"] = infinite.sum()
    summary["negative"] = numeric.lt(0).sum()
    summary["zero"] = numeric.eq(0).sum()
    summary["skewness"] = numeric.skew()

    # Flag potential outliers using the 1.5 x IQR rule.
    q1, q3 = summary["25%"], summary["75%"]
    iqr = q3 - q1
    outside = numeric.lt(q1 - 1.5 * iqr) | numeric.gt(q3 + 1.5 * iqr)

    summary["potential_outliers"] = outside.sum().where(iqr > 0)
    summary["outlier_pct"] = summary["potential_outliers"] / summary["count"] * 100

    report["numeric_profile"] = records(summary.round(3).rename_axis("column").reset_index())

    # Report strong Pearson correlations only when enough paired values exist.
    correlations = numeric.corr(min_periods=30)
    for first, second in combinations(numeric.columns, 2):
        value = correlations.loc[first, second]
        if abs(value) >= 0.8:
            report["strong_correlations"].append({
                "columns": [first, second],
                "correlation": round(float(value), 3),
                "paired_records": int(numeric[[first, second]].notna().all(axis=1).sum())
            })


# 5. Temporal coverage
# Use recognised date columns and explicitly requested ISO-format date strings.
date_columns = df.select_dtypes(include=["datetime", "datetimetz"]).columns
report["temporal_profile"] = {}

for col in dict.fromkeys([*date_columns, *args.dates]):
    dates = df[col]
    if col not in date_columns:
        dates = pd.to_datetime(dates.astype("string"), format="ISO8601",
                               errors="coerce", utc=True)

    invalid = int((df[col].notna() & dates.isna()).sum())
    valid = dates.dropna()
    result = {"unparseable_nonmissing_values": invalid}

    if not valid.empty:
        monthly = valid.dt.strftime("%Y-%m").value_counts().sort_index()
        observed_months = pd.PeriodIndex(monthly.index, freq="M")
        expected = pd.period_range(observed_months.min(), observed_months.max(), freq="M")

        result.update({
            "earliest": valid.min().isoformat(),
            "latest": valid.max().isoformat(),
            "records_by_month": {str(k): int(v) for k, v in monthly.items()},
            "months_without_records": expected.difference(observed_months).astype(str).tolist()
        })

    report["temporal_profile"][col] = result


# 6. Missingness by category
# Check whether gaps in one column are concentrated within particular groups.
incomplete = profile.index[profile["missing"].between(1, rows - 1)]
categories = profile.index[profile["unique"].between(2, 50)]
report["missingness_by_category"] = []
report["category_frequencies"] = {}

# Keep the most frequent values for manageable, low-cardinality columns.
for col in categories:
    counts = df[col].value_counts(dropna=False).head(5)
    frequencies = counts.rename("records").to_frame()
    frequencies["pct_of_rows"] = (frequencies["records"] / rows * 100).round(2)
    report["category_frequencies"][col] = records(
        frequencies.rename_axis("value").reset_index()
    )

for target in incomplete:
    for category in categories:
        if target == category:
            continue

        groups = df[target].isna().groupby(
            df[category], dropna=False, observed=True, sort=False
        ).agg(records="size", missing="sum")

        groups["missing_pct"] = (groups["missing"] / groups["records"] * 100).round(2)

        report["missingness_by_category"].append({
            "target": target,
            "group_by": category,
            "groups": records(groups.rename_axis("category_value").reset_index())
        })


# 7. Data grain and functional dependencies
# Test business relationships supplied by the analyst, rather than guessing them.
if args.grain:
    groups = df.groupby(args.grain, dropna=False, observed=True, sort=False).size()

    report["grain"] = {
        "columns": args.grain,
        "groups": len(groups),
        "rows_with_missing_key": int(df[args.grain].isna().any(axis=1).sum()),
        "groups_with_multiple_rows": int(groups.gt(1).sum()),
        "max_rows_per_group": int(groups.max())
    }

report["dependencies"] = []

for left, right in args.dependency:
    pairs = df[[left, right]].dropna()
    distinct = pairs.groupby(left, observed=True, sort=False)[right].nunique()

    report["dependencies"].append({
        "determinant": left,
        "dependent": right,
        "records_tested": len(pairs),
        "records_excluded_due_to_missing": rows - len(pairs),
        "groups_tested": len(distinct),
        "groups_with_conflicting_values": int(distinct.gt(1).sum())
    })


# 8. Save the full report separately, leaving the input untouched.
output = file.with_name(f"{file.stem}_profile.json")
output.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False),
                  encoding="utf-8")

print("Rows:", rows)
print("Columns:", columns)
print("\nColumn profile:")
print(profile.to_string())
print("\nRepeated rows:", duplicates)
print("Full report saved to:", output)
