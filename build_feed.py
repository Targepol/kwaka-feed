"""Convert the Kwaka Google product feed to a ChatGPT catalog."""
import argparse
import collections
import gzip
import html
import json
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

SOURCE = "https://targetpol-376450.shoparena.pl/console/integration/execute/name/GoogleProductSearch"
ATOM = "{http://www.w3.org/2005/Atom}"
GOOGLE = "{http://base.google.com/ns/1.0}"
ROOT = Path(__file__).resolve().parent

def money(value):
    match = re.fullmatch(r"(\d+(?:\.\d{1,2})?) PLN", value)
    return Decimal(match[1]) if match else Decimal(0)

def https(url):
    address = urlsplit(url)
    return address.scheme == "https" and bool(address.hostname)

def valid_gtin(gtin):
    return (
        len(gtin) in {8, 12, 13, 14} and gtin.isascii() and gtin.isdigit()
        and sum(int(digit) * (3 if i % 2 else 1)
                for i, digit in enumerate(reversed(gtin))) % 10 == 0
    )

def convert(xml_path, destination):
    exclusions = json.loads((ROOT / "exclusions.json").read_text(encoding="utf-8"))
    excluded_ids = set(exclusions["item_ids"])
    excluded_gtins = set(exclusions["gtins"])
    feed = ET.parse(xml_path).getroot()
    updated = datetime.fromisoformat(feed.findtext(ATOM + "updated"))
    rows = {}
    skipped = collections.Counter()
    for entry in feed.findall(ATOM + "entry"):
        def field(name):
            return (entry.findtext(GOOGLE + name) or entry.findtext(ATOM + name) or "").strip()

        item_id, gtin = field("id"), field("gtin")
        if item_id in excluded_ids or gtin in excluded_gtins:
            skipped["excluded"] += 1
            continue
        if field("availability") != "in stock":
            skipped["unavailable"] += 1
            continue
        title, brand = field("title"), field("brand")
        description = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(field("description"))).split())[:5000].strip()
        link = entry.find(ATOM + "link")
        url = field("link") or (link.get("href", "") if link is not None else "")
        image, price = field("image_link"), money(field("price"))
        if not (item_id and title and brand and description and https(url) and https(image) and price > 0):
            skipped["incomplete"] += 1
            continue
        if item_id in rows:
            raise ValueError(f"Duplicate product ID in source: {item_id}")

        record = {
            "item_id": item_id, "title": title, "description": description,
            "url": url, "brand": brand, "seller_name": "Kwaka.pl",
            "image_url": image, "price": f"{price:.2f} PLN", "availability": "in_stock",
            "target_countries": ["PL"], "store_country": "PL",
        }
        if valid_gtin(gtin):
            record["gtin"] = gtin
        sale = money(field("sale_price"))
        date_range = field("sale_price_effective_date")
        if 0 < sale < price:
            if date_range:
                try:
                    start, end = map(datetime.fromisoformat, date_range.split("/"))
                    if start <= updated <= end:
                        record["sale_price"] = f"{sale:.2f} PLN"
                except (TypeError, ValueError):
                    pass
            else:
                record["sale_price"] = f"{sale:.2f} PLN"
        rows[item_id] = record

    if len(rows) < 1000:
        raise ValueError(f"Only {len(rows)} publishable rows; preserve the last successful catalog.")
    destination.mkdir(parents=True, exist_ok=True)
    file_path = destination / "kwaka.jsonl.gz"
    with gzip.open(file_path, "wt", encoding="utf-8") as file:
        for record in rows.values():
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"Source: {updated.isoformat()}; products: {len(rows)}; skipped: {dict(skipped)}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--xml", type=Path)
    parser.add_argument("--destination", type=Path, default=ROOT / "public")
    args = parser.parse_args()
    if args.xml:
        convert(args.xml, args.destination)
    else:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.xml"
            with urlopen(SOURCE, timeout=60) as response, source.open("wb") as file:
                shutil.copyfileobj(response, file)
            convert(source, args.destination)
