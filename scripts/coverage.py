#!/usr/bin/env python3
"""Summarize one project's coverage report and enforce its threshold.

Adapted from PhoneBox's tests/coverage.py. Reads the native report each toolchain
already writes and prints one line of line coverage; exits 1 when below threshold.

Supported inputs:
  cobertura  Cobertura XML (Vitest/pytest-cov/Coverlet)
  jacoco     JaCoCo XML (Gradle Android unit tests)
  lcov       LCOV info (Vitest / Node built-in --experimental-test-coverage)
  python     coverage.py JSON output
"""
import argparse
import json
import sys
import xml.etree.ElementTree as ET


def _ratio(covered, total):
    return 1.0 if total == 0 else covered / total


def cobertura(path):
    root = ET.parse(path).getroot()
    covered = total = 0
    per_file = {}
    for cls in root.iter("class"):
        lines = cls.findall("lines/line")
        if not lines:
            continue
        hit = sum(1 for line in lines if int(line.get("hits", "0")) > 0)
        name = cls.get("filename") or cls.get("name") or "?"
        entry = per_file.setdefault(name, [0, 0])
        entry[0] += hit
        entry[1] += len(lines)
        covered += hit
        total += len(lines)
    return covered, total, per_file


def jacoco(path):
    root = ET.parse(path).getroot()
    covered = total = 0
    per_file = {}
    for counter in root.findall("counter"):
        if counter.get("type") == "LINE":
            covered += int(counter.get("covered", "0"))
            total += int(counter.get("covered", "0")) + int(counter.get("missed", "0"))
    for pkg in root.findall("package"):
        for cls in pkg.findall("class"):
            for counter in cls.findall("counter"):
                if counter.get("type") != "LINE":
                    continue
                hit = int(counter.get("covered", "0"))
                miss = int(counter.get("missed", "0"))
                name = (pkg.get("name") or "") + "/" + (cls.get("name") or "?")
                per_file[name] = [hit, hit + miss]
    return covered, total, per_file


def lcov(path):
    covered = total = 0
    per_file = {}
    current = None
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if line.startswith("SF:"):
                current = line[3:]
                per_file.setdefault(current, [0, 0])
            elif line.startswith("DA:") and current is not None:
                parts = line[3:].split(",")
                if len(parts) >= 2:
                    hits = int(parts[1])
                    per_file[current][1] += 1
                    total += 1
                    if hits > 0:
                        per_file[current][0] += 1
                        covered += 1
    return covered, total, per_file


def python_json(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    covered = total = 0
    per_file = {}
    for name, files in data.get("files", {}).items():
        summary = files.get("summary", {})
        hit = int(summary.get("covered_lines", 0))
        all_lines = int(summary.get("num_statements", 0))
        per_file[name] = [hit, all_lines]
        covered += hit
        total += all_lines
    return covered, total, per_file


KINDS = {"cobertura": cobertura, "jacoco": jacoco, "lcov": lcov, "python": python_json}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", required=True, choices=sorted(KINDS))
    ap.add_argument("--file", required=True, help="native coverage report path")
    ap.add_argument("--threshold", type=float, required=True, help="minimum line coverage percent")
    ap.add_argument("--name", default="coverage", help="label in summary line")
    ap.add_argument("--worst", type=int, default=10, help="max uncovered files to print")
    args = ap.parse_args(argv)

    try:
        covered, total, per_file = KINDS[args.kind](args.file)
    except (OSError, ET.ParseError, ValueError, KeyError) as exc:
        print(f"FAIL {args.name}: cannot read {args.file}: {exc}")
        return 1
    if total == 0:
        print(f"FAIL {args.name}: {args.file} has no lines to measure (nothing ran?)")
        return 1

    pct = 100.0 * _ratio(covered, total)
    ok = pct + 1e-9 >= args.threshold
    print(f"{'PASS' if ok else 'FAIL'} {args.name}: {pct:.2f}% line coverage "
          f"({covered}/{total}) against {args.threshold:g}%")
    if not ok:
        worst = sorted(
            ((name, hit, all_lines) for name, (hit, all_lines) in per_file.items() if all_lines > hit),
            key=lambda row: (row[2] - row[1]), reverse=True)[:args.worst]
        for name, hit, all_lines in worst:
            print(f"    {name}: {all_lines - hit} uncovered lines ({hit}/{all_lines})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
