"""Build the Knowledge ZIP of the instructions of ``investment_portfolio``.

Format: the one of the ``knowledge_transfer`` module (Zinapsia),
``format_version`` 1. Run it after every change of the articles:

    python3 docs/knowledge/build_knowledge_zip.py

The result goes to ``docs/<zip_name>``, ready to be imported from Knowledge.
"""

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    config = json.loads((HERE / "articles.json").read_text(encoding="utf-8"))
    articles, files = [], {}
    for sequence, article in enumerate(config["articles"], start=1):
        path = f"articles/{article['key']}/body.html"
        files[path] = (HERE / article["body"]).read_text(encoding="utf-8")
        articles.append({
            "key": article["key"], "parent_key": article["parent"], "sequence": sequence * 10,
            "name": article["name"], "icon": article["icon"], "full_width": False, "is_article_item": False,
            "body": path, "cover": None, "stage_key": None, "stages": [], "properties_definition": [],
            "properties": {}, "attachments": [],
        })
    manifest = {
        "format_version": 1, "odoo_series": "19.0",
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "articles": articles, "attachments": [], "warnings": [],
    }
    target = HERE.parent / config["zip_name"]
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        for path, content in files.items():
            archive.writestr(path, content)
    print(f"{target}: {len(articles)} articles, {target.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
