#!/usr/bin/env python3
"""Update a flat Cydia repository from DEB control records and package bytes."""

import argparse
import bz2
from email.utils import formatdate
import gzip
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def parse_fields(record):
    fields = {}
    for line in record.splitlines():
        if line.startswith((" ", "\t")):
            if not fields:
                raise ValueError("Unexpected continuation line")
            fields[key] += "\n" + line
            continue
        name, separator, value = line.partition(":")
        key = name.lower()
        if not separator or key in fields or not re.fullmatch(r"[a-z0-9-]+", key):
            raise ValueError(f"Invalid or duplicate control field: {line}")
        fields[key] = value.strip()
    return fields


def identity(fields):
    return tuple(fields[key] for key in ("package", "version", "architecture"))


def regenerate(repo, packages):
    index_path = repo / "Packages"
    records = re.split(r"\n[ \t]*\n", index_path.read_text(encoding="utf-8").strip())
    by_identity = {}
    for record in filter(None, records):
        key = identity(parse_fields(record))
        if key in by_identity:
            raise ValueError(f"Duplicate index entry: {key}")
        by_identity[key] = record

    algorithms = (("MD5Sum", "md5"), ("SHA1", "sha1"), ("SHA256", "sha256"))
    updates = set()
    for package in packages:
        path = package.resolve()
        relative = path.relative_to(repo).as_posix()
        if not relative.startswith("debs/") or path.suffix != ".deb":
            raise ValueError(f"Expected a DEB inside {repo / 'debs'}: {package}")
        record = subprocess.check_output(
            ["dpkg-deb", "-f", str(path)], text=True, encoding="utf-8"
        ).strip()
        fields = parse_fields(record)
        key = identity(fields)
        if key in updates:
            raise ValueError(f"Multiple input DEBs share the same identity: {key}")
        updates.add(key)
        previous = by_identity.get(key)
        if previous:
            old = parse_fields(previous)
            if old.get("sha256") != hashlib.sha256(path.read_bytes()).hexdigest():
                raise ValueError(f"Different bytes for {key}; assign a new package version")
        presentation = parse_fields(previous) if previous else {}
        for label in ("Icon", "Depiction", "Homepage"):
            field = label.lower()
            if field not in fields and field in presentation:
                record += f"\n{label}: {presentation[field]}"

        payload = path.read_bytes()
        record += f"\nFilename: ./{relative}\nSize: {len(payload)}"
        for label, algorithm in algorithms:
            index_label = "MD5sum" if label == "MD5Sum" else label
            record += f"\n{index_label}: {hashlib.new(algorithm, payload).hexdigest()}"
        by_identity[key] = record

    index = ("\n\n".join(by_identity.values()) + "\n\n").encode("utf-8")
    files = {
        "Packages": index,
        "Packages.gz": gzip.compress(index, mtime=0),
        "Packages.bz2": bz2.compress(index),
    }
    release = (repo / "Release").read_text(encoding="utf-8")
    header = re.split(r"(?m)^(?:MD5Sum|SHA1|SHA256|SHA512):", release, maxsplit=1)[0]
    header = re.sub(r"(?m)^Date:.*\n?", "", header).rstrip() + "\n"
    header += f"Date: {formatdate(usegmt=True)}\n"
    if re.search(r"(?m)^SHA512:", release):
        algorithms += (("SHA512", "sha512"),)
    for label, algorithm in algorithms:
        header += f"{label}:\n"
        for name, data in files.items():
            header += f" {hashlib.new(algorithm, data).hexdigest()} {len(data):8} {name}\n"
    files["Release"] = header.encode("utf-8")

    with TemporaryDirectory(dir=repo) as scratch:
        temp = Path(scratch)
        for name, data in files.items():
            (temp / name).write_bytes(data)
        for name in files:
            (temp / name).replace(repo / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Repository root containing Packages and Release")
    parser.add_argument("deb", nargs="+", type=Path, help="DEBs already placed under repo/debs")
    args = parser.parse_args()
    try:
        regenerate(args.repo.resolve(), args.deb)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Index update failed: {error}\n")
    print("Updated Packages, Packages.gz, Packages.bz2, and Release.")


if __name__ == "__main__":
    main()
