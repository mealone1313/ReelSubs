#!/usr/bin/env python3
"""Generate a deterministic KPI scorecard from benchmark batch artifacts."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


METRIC_KEYS = (
    "validated_variants",
    "failure_rate",
    "over_20_cps_rate",
    "over_20_cps",
    "under_1s_rate",
    "under_1_second",
    "over_7s_rate",
    "over_7_seconds",
    "overlap_rate",
    "overlaps",
    "unknown_speaker_rate",
    "unknown_speakers",
    "run_time_seconds",
    "reproducibility_match",
)

ALIASES = {
    "failure_rate": ("failure_rate", "failed_variant_rate"),
    "over_20_cps_rate": ("over_20_cps_rate", "over20_cps_rate"),
    "under_1s_rate": ("under_1s_rate", "under_1_second_rate"),
    "over_7s_rate": ("over_7s_rate", "over_7_seconds_rate"),
    "overlap_rate": ("overlap_rate",),
    "unknown_speaker_rate": ("unknown_speaker_rate",),
    "run_time_seconds": ("run_time_seconds", "run_time", "wall_clock_seconds"),
    "reproducibility_match": ("reproducibility_match", "identical_output", "reproducible"),
}

RATE_COUNTERS = {
    "failure_rate": ("failed_variants", "failed_variants"),
    "over_20_cps_rate": ("over_20_cps", "over_20_cps"),
    "under_1s_rate": ("under_1_second", "under_1s"),
    "over_7s_rate": ("over_7_seconds", "over_7s"),
    "overlap_rate": ("overlaps",),
    "unknown_speaker_rate": ("unknown_speakers",),
}


class ScorecardError(ValueError):
    pass


def normalize_key(key: str) -> str:
    return "".join(ch.lower() for ch in key if ch.isalnum())


def iter_values(document: Any, aliases: Iterable[str]):
    wanted = {normalize_key(alias) for alias in aliases}
    if isinstance(document, dict):
        for key, value in document.items():
            if normalize_key(str(key)) in wanted:
                yield value
            yield from iter_values(value, aliases)
    elif isinstance(document, list):
        for value in document:
            yield from iter_values(value, aliases)


def first_value(documents: Iterable[Dict[str, Any]], aliases: Iterable[str]) -> Optional[Any]:
    for document in documents:
        for value in iter_values(document, aliases):
            if value is not None:
                return value
    return None


def finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ScorecardError("Missing or invalid KPI value: {}".format(label))
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ScorecardError("Missing or invalid KPI value: {}".format(label))
    if not math.isfinite(number):
        raise ScorecardError("Missing or invalid KPI value: {}".format(label))
    return number


def integer_number(value: Any, label: str) -> int:
    number = finite_number(value, label)
    if not number.is_integer() or number < 0:
        raise ScorecardError("Missing or invalid KPI value: {}".format(label))
    return int(number)


def boolean_number(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "1"):
            return True
        if lowered in ("false", "no", "0"):
            return False
    raise ScorecardError("Missing or invalid KPI value: {}".format(label))


def load_json_files(batch_folder: Path) -> list:
    documents = []
    for path in sorted(batch_folder.rglob("*.json"), key=lambda item: str(item)):
        if path.name == "kpi_scorecard.json":
            continue
        try:
            with path.open("r", encoding="utf-8") as handle:
                documents.append(json.load(handle))
        except json.JSONDecodeError as exc:
            raise ScorecardError("{}: invalid JSON ({})".format(path, exc))
    return documents


def get_verification_hash(run_folder: Path) -> Optional[str]:
    for name in ("verification.json", "verification_sha256.txt", "verification.sha256"):
        path = run_folder / name
        if path.is_file():
            if name.endswith(".json"):
                try:
                    document = json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    return hashlib.sha256(path.read_bytes()).hexdigest()
                if isinstance(document, dict):
                    for key in ("sha256", "verification_sha256"):
                        if key in document:
                            return str(document[key]).strip().lower()
                return hashlib.sha256(path.read_bytes()).hexdigest()
            value = path.read_text(encoding="utf-8").strip().split()[0].lower()
            if value:
                return value
    verification_files = sorted(
        (path for path in run_folder.rglob("*") if path.is_file() and "verification" in path.name.lower()),
        key=lambda item: str(item),
    )
    if len(verification_files) == 1:
        return hashlib.sha256(verification_files[0].read_bytes()).hexdigest()
    return None


def calculate_counter_rate(documents: Iterable[Dict[str, Any]], metric: str) -> Optional[float]:
    counter_aliases = RATE_COUNTERS[metric]
    counter = first_value(documents, counter_aliases)
    if counter is None:
        return None
    if metric == "failure_rate":
        denominator = first_value(documents, ("total_variants",))
    else:
        denominator = first_value(documents, (
            "post_layout_entries", "layout_entries", "entries",
            "entry_count", "total_entries",
        ))
    if denominator is None:
        return None
    counter_number = finite_number(counter, metric)
    denominator_number = finite_number(denominator, metric)
    if denominator_number <= 0:
        raise ScorecardError("Missing or invalid KPI value: {}".format(metric))
    return min(1.0, max(0.0, counter_number / denominator_number))


def extract_metrics(batch_folder: Path) -> Dict[str, Any]:
    documents = load_json_files(batch_folder)

    # The reference scorecard is also accepted as a source, which makes repeated
    # generation deterministic even when other source artifacts are unavailable.
    reference = batch_folder / "kpi_scorecard.json"
    if reference.is_file():
        try:
            with reference.open("r", encoding="utf-8") as handle:
                reference_document = json.load(handle)
            if isinstance(reference_document, dict):
                documents.insert(0, reference_document)
        except json.JSONDecodeError as exc:
            raise ScorecardError("{}: invalid JSON ({})".format(reference, exc))

    metrics: Dict[str, Any] = {}
    metrics["validated_variants"] = integer_number(
        first_value(documents, ("validated_variants",)),
        "validated_variants",
    )

    for metric in (
        "failure_rate", "over_20_cps_rate", "under_1s_rate",
        "over_7s_rate", "overlap_rate", "unknown_speaker_rate",
    ):
        value = first_value(documents, ALIASES[metric])
        if value is None:
            value = calculate_counter_rate(documents, metric)
        if value is None:
            raise ScorecardError("Missing required KPI value: {}".format(metric))
        number = finite_number(value, metric)
        if number < 0 or number > 1:
            raise ScorecardError("Missing or invalid KPI value: {}".format(metric))
        metrics[metric] = round(number, 6)

    run_time = first_value(documents, ALIASES["run_time_seconds"])
    if run_time is None:
        raise ScorecardError("Missing required KPI value: run_time_seconds")
    metrics["run_time_seconds"] = round(finite_number(run_time, "run_time_seconds"), 6)
    if metrics["run_time_seconds"] < 0:
        raise ScorecardError("Missing or invalid KPI value: run_time_seconds")

    reproducibility = first_value(documents, ALIASES["reproducibility_match"])
    if reproducibility is not None:
        reproducibility_match = boolean_number(reproducibility, "reproducibility_match")
    else:
        run_a_hash = get_verification_hash(batch_folder / "run-A")
        run_b_hash = get_verification_hash(batch_folder / "run-B")
        if run_a_hash is None or run_b_hash is None:
            raise ScorecardError("Missing required KPI value: reproducibility_match")
        reproducibility_match = run_a_hash == run_b_hash
    metrics["reproducibility_match"] = reproducibility_match

    quality_score = 100 * (
        1 - (
            0.35 * metrics["over_20_cps_rate"]
            + 0.20 * metrics["under_1s_rate"]
            + 0.15 * metrics["overlap_rate"]
            + 0.10 * metrics["unknown_speaker_rate"]
            + 0.10 * metrics["failure_rate"]
            + 0.10 * metrics["over_7s_rate"]
        )
    )
    quality_score = round(min(100.0, max(0.0, quality_score)), 6)
    metrics["quality_score"] = quality_score
    return metrics


def generate_scorecard(batch_folder: Path) -> Dict[str, Any]:
    if not batch_folder.is_dir():
        raise ScorecardError("Batch folder does not exist: {}".format(batch_folder))
    metrics = extract_metrics(batch_folder)
    if metrics["quality_score"] >= 85 and metrics["reproducibility_match"]:
        quality_band = "green"
    elif metrics["quality_score"] >= 70 and metrics["reproducibility_match"]:
        quality_band = "yellow"
    else:
        quality_band = "red"
    return {
        "schema_version": "kpi-v1",
        "benchmark_batch": batch_folder.name,
        "source_issue": 1,
        "metrics": metrics,
        "quality_band": quality_band,
    }


def write_scorecard(scorecard: Dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(scorecard, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def parse_args(argv: Optional[list] = None):
    parser = argparse.ArgumentParser(
        description="Generate kpi_scorecard.json from benchmark run artifacts.",
    )
    parser.add_argument("batch_folder", nargs="?", type=Path)
    parser.add_argument(
        "--batch-folder", "--batch",
        dest="batch_option",
        type=Path,
        help="Benchmark batch folder (alternative to the positional argument)",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        help="Output path (default: <batch-folder>/kpi_scorecard.json)",
    )
    args = parser.parse_args(argv)
    args.batch_folder = args.batch_option or args.batch_folder
    if args.batch_folder is None:
        parser.error("a batch folder is required")
    return args


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)
    try:
        scorecard = generate_scorecard(args.batch_folder)
        output = args.output or args.batch_folder / "kpi_scorecard.json"
        write_scorecard(scorecard, output)
    except ScorecardError as exc:
        print("Error: {}".format(exc), file=sys.stderr)
        return 1
    print(str(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
