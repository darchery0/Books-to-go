#!/usr/bin/env python3
"""
Safely split existing General Fiction books into the approved subgenres.

Run from the SQLStuff folder:
    python3 apply_fiction_genres.py general_fiction_genre_mapping.csv

Only active rows currently labeled exactly "General Fiction" are changed.
Picture Books, Graphic Novels, every Nonfiction category, existing fiction
subgenres, users, loans, and notifications are left untouched.
A timestamped SQLite backup is created before the update.
"""
import csv
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "library.db"

def normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in value).split())

def key(call_number, title, author):
    return (normalize(call_number), normalize(title), normalize(author))

def main():
    mapping_file = Path(sys.argv[1]).expanduser().resolve() if len(sys.argv) > 1 else BASE / "general_fiction_genre_mapping.csv"

    if not DB.is_file():
        raise SystemExit(f"Database not found: {DB}")
    if not mapping_file.is_file():
        raise SystemExit(
            f"Mapping file not found: {mapping_file}\n"
            "Place general_fiction_genre_mapping.csv beside app.py or pass its path."
        )

    mapping = {}
    with mapping_file.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"Call Number", "Genre", "Title", "Author"}
        if not required.issubset(reader.fieldnames or []):
            raise SystemExit("Mapping CSV must contain: Call Number, Genre, Title, Author")
        for row in reader:
            k = key(row["Call Number"], row["Title"], row["Author"])
            genre = (row["Genre"] or "").strip()
            if not all(k) or not genre:
                raise SystemExit("Mapping contains a blank call number, title, author, or genre.")
            if k in mapping and mapping[k] != genre:
                raise SystemExit(f"Conflicting duplicate mapping entry: {row['Title']} / {row['Author']}")
            mapping[k] = genre

    if not mapping:
        raise SystemExit("Mapping file is empty. Database was not changed.")

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    backup_path = None
    try:
        columns = {r["name"] for r in con.execute("PRAGMA table_info(library)")}
        required_columns = {"id", "genre", "call_number", "title", "author", "is_active"}
        if not required_columns.issubset(columns):
            raise SystemExit("The library table is missing required columns.")

        targets = con.execute("""
            SELECT id, call_number, title, author
            FROM library
            WHERE is_active=1 AND TRIM(COALESCE(genre,''))='General Fiction'
            ORDER BY id
        """).fetchall()

        target_by_key = defaultdict(list)
        for book in targets:
            target_by_key[key(book["call_number"], book["title"], book["author"])].append(book)

        missing = [k for k in target_by_key if k not in mapping]
        extra = [k for k in mapping if k not in target_by_key]
        if missing or extra:
            raise SystemExit(
                "Safety stop: mapping does not exactly match the current General Fiction catalog.\n"
                f"Unmapped General Fiction books: {len(missing)}\n"
                f"Mapping rows not found in General Fiction: {len(extra)}\n"
                "No database changes were made. Check that this is the matching catalog and mapping file."
            )

        # Create a consistent backup using SQLite's online backup API.
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = DB.with_name(f"library_before_fiction_genres_{stamp}.db")
        backup = sqlite3.connect(backup_path)
        con.backup(backup)
        backup.close()

        con.execute("BEGIN IMMEDIATE")
        updated = 0
        for k, books in target_by_key.items():
            for book in books:
                cur = con.execute(
                    "UPDATE library SET genre=? WHERE id=? AND is_active=1 AND genre='General Fiction'",
                    (mapping[k], book["id"])
                )
                if cur.rowcount != 1:
                    raise RuntimeError(f"Unexpected update count for book ID {book['id']}.")
                updated += cur.rowcount

        remaining = con.execute("""
            SELECT COUNT(*) FROM library
            WHERE is_active=1 AND TRIM(COALESCE(genre,''))='General Fiction'
        """).fetchone()[0]
        if remaining != 0 or updated != len(targets):
            raise RuntimeError("Post-update verification failed.")

        con.commit()
        print("Fiction genre update completed successfully.")
        print(f"General Fiction books reclassified: {updated}")
        print("Existing Picture Books, Graphic Novels, Nonfiction, and other genres were not changed.")
        print(f"Remaining active General Fiction books: {remaining}")
        print(f"Backup created: {backup_path}")
        print("\nCurrent fiction genre counts:")
        for genre, count in con.execute("""
            SELECT genre, COUNT(*) FROM library
            WHERE is_active=1 AND genre IN (
                'Adventure','Classic Fiction','Dystopian','Fantasy',
                'Historical Fiction','Horror','Mystery','Paranormal Horror',
                'Paranormal Romance','Realistic Fiction','Romance',
                'Science Fiction','Speculative Fiction','Sports Fiction','Thriller'
            )
            GROUP BY genre ORDER BY genre
        """):
            print(f"  {genre}: {count}")
    except Exception:
        if con.in_transaction:
            con.rollback()
        if backup_path:
            print(f"Database update rolled back. Backup retained at: {backup_path}")
        raise
    finally:
        con.close()

if __name__ == "__main__":
    main()
