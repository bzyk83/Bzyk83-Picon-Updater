#!/usr/bin/env python3
"""Makes a picon repository from a collection of folders.

  python3 make_repo.py COLLECTION OUTPUT [--name "Name"]

COLLECTION: folders (or a ZIP) named by author and size, for example
  Author/220x132/*.png   or   Author/220x132/black/*.png
and Author/Nadawcy/220x132/*.png for logos of providers (Nadawcy or Providers).
OUTPUT: index.json + sets/*.zip, ready to be put on any web server.
A set which hasn't changed keeps its file and its date.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from src.sources import Library, PNG_MAGIC  # noqa: E402


def slug(value):
	value = unicodedata.normalize("NFKD", value.replace("ł", "l").replace("Ł", "L")).encode("ascii", "ignore").decode()
	return re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()


def main():
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("collection")
	parser.add_argument("output")
	parser.add_argument("--name", default="Picons")
	args = parser.parse_args()

	index_path = os.path.join(args.output, "index.json")
	old = {}
	if os.path.isfile(index_path):
		with open(index_path, encoding="utf-8") as f:
			index = json.load(f)
			old = {item["url"]: item for key in ("sets", "providers") for item in index.get(key, [])}
	os.makedirs(os.path.join(args.output, "sets"), exist_ok=True)

	library = Library(args.collection)
	result, providers = [], []
	for picon_set in library.sets + library.providers:
		pictures, bad = {}, 0
		entries = picon_set.entries
		for entry, data in entries[0].reader.read_many(entries):
			if data.startswith(PNG_MAGIC):
				pictures.setdefault(entry.stem, data)
			else:
				bad += 1
		if not pictures:
			continue
		base = "-".join(slug(x) for x in (picon_set.author, "nadawcy" if picon_set.provider else "", picon_set.size, picon_set.style) if x) or "picons"
		url, number = "sets/%s.zip" % base, 2
		while any(item["url"] == url for item in result + providers):
			url, number = "sets/%s-%d.zip" % (base, number), number + 1
		digest = hashlib.sha256()
		for stem in sorted(pictures):
			digest.update(stem.encode() + b"\0" + hashlib.sha256(pictures[stem]).digest())
		path = os.path.join(args.output, url)
		same = old.get(url, {}).get("sha256") == digest.hexdigest() and os.path.isfile(path)
		if not same:
			with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
				for stem in sorted(pictures):
					z.writestr(zipfile.ZipInfo(stem + ".png", (1980, 1, 1, 0, 0, 0)), pictures[stem])
		(providers if picon_set.provider else result).append({
			"author": picon_set.author, "size": picon_set.size, "style": picon_set.style, "url": url,
			"count": len(pictures), "sha256": digest.hexdigest(),
			"updated": old[url]["updated"] if same else time.strftime("%Y-%m-%d")})
		print("%-50s %5d picons%s%s" % (picon_set.label(), len(pictures), "  (unchanged)" if same else "", "  skipped, not PNG: %d" % bad if bad else ""))
	with open(index_path, "w", encoding="utf-8") as f:
		json.dump({"format": 1, "name": args.name, "sets": result, "providers": providers}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
	main()
