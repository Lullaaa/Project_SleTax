import json
import re
import sys
import time
from pathlib import Path
import pdfplumber

# Get the project root directory (3 levels up from src/ingestion/ingest_ITP.py)
ROOT_DIR = Path(__file__).resolve().parent.parent.parent

# Input and output file locations for the proclamation PDF and generated JSON output.
PDF_PATH = ROOT_DIR / "data" / "corpus" / "ITP 979-2016 English.pdf"
OUTPUT_JSON_PATH = ROOT_DIR / "data" / "processed" / "ITP_979_2016.json"

# These regexes identify article titles, part/chapter headers, and clause-like lines.
ARTICLE_HEADER_REGEX = re.compile(r"^(\d+)\.\s+([A-Z].*)")
PART_REGEX = re.compile(r"^PART\s+[A-Z]+")
CHAPTER_REGEX = re.compile(r"^CHAPTER\s+[A-Z]+")

# Lines such as 1/, a), (1), and 1) are treated as clause markers during article parsing.
CLAUSE_PATTERNS = [
    r"^\d+/",     # e.g., 1/, 2/
    r"^[a-z]\)",  # e.g., a), b)
    r"^\(\d+\)",  # e.g., (1), (2)
    r"^\d+\)",    # e.g., 1), 2)
]
CLAUSE_REGEX = re.compile("|".join(CLAUSE_PATTERNS))


# Check whether a text line falls inside any detected table bounding box.
# This helps ignore table content when reconstructing article text from PDF lines.
def is_inside_any_bbox(top: float, bottom: float, bboxes: list) -> bool:
    for x0, t_top, x1, t_bottom in bboxes:
        if top >= (t_top - 2) and bottom <= (t_bottom + 2):
            return True
    return False


# Main extraction pipeline: read page text, detect part/chapter/article boundaries,
# rebuild article paragraphs, and save the structured JSON result.
def extract_proclamation_to_json(pdf_path: Path, output_path: Path) -> dict:
    articles = []
    current_part = ""
    current_chapter = ""
    current_article = None
    expecting_part_subtitle = False
    expecting_chapter_subtitle = False
    just_started_article = False

    with pdfplumber.open(pdf_path) as pdf:
        # The proclamation body starts on page 9 and continues through the last page.
        # We skip the front matter and only process the actual legal text.
        for page_idx in range(8, len(pdf.pages)):
            page = pdf.pages[page_idx]

            # Detect tables so their contents can be ignored while reconstructing text lines.
            found_tables = page.find_tables()
            table_bboxes = [t.bbox for t in found_tables]

            # Collect page elements in top-to-bottom order so article text can be built naturally.
            events = []
            for t in found_tables:
                extracted_rows = t.extract()
                cleaned_rows = [
                    [cell.replace("\n", " ").strip() if cell else "" for cell in row]
                    for row in extracted_rows
                ]
                events.append({
                    "type": "table",
                    "top": t.bbox[1],
                    "data": cleaned_rows,
                })

            for tl in page.extract_text_lines():
                if not is_inside_any_bbox(tl["top"], tl["bottom"], table_bboxes):
                    events.append({
                        "type": "line",
                        "top": tl["top"],
                        "text": tl["text"].strip(),
                    })

            events.sort(key=lambda e: e["top"])

            # Parse the page in reading order and track the current legal section context.
            for event in events:
                if event["type"] == "table":
                    if current_article is not None:
                        current_article["tables"].append(event["data"])
                    continue

                clean_line = event["text"]
                if not clean_line or clean_line.isdigit():
                    continue

                # 1. PART header: a new legislative part begins, and any previous chapter is reset.
                if PART_REGEX.match(clean_line):
                    current_part = clean_line
                    current_chapter = ""
                    expecting_part_subtitle = True
                    expecting_chapter_subtitle = False
                    just_started_article = False
                    continue

                # 2. CHAPTER header: the current chapter is set and a subtitle may follow.
                if CHAPTER_REGEX.match(clean_line):
                    current_chapter = clean_line
                    expecting_chapter_subtitle = True
                    expecting_part_subtitle = False
                    just_started_article = False
                    continue

                # 3. ARTICLE header: start a new article object and finalize the previous one.
                art_match = ARTICLE_HEADER_REGEX.match(clean_line)
                if art_match:
                    expecting_part_subtitle = False
                    expecting_chapter_subtitle = False

                    if current_article:
                        current_article["text"] = "\n".join(current_article["lines"])
                        del current_article["lines"]
                        articles.append(current_article)

                    art_num = int(art_match.group(1))
                    art_title = art_match.group(2).strip()

                    part_label = current_part
                    if current_chapter:
                        part_label = f"{current_part} | {current_chapter}"

                    current_article = {
                        "article_number": art_num,
                        "title": art_title,
                        "part": part_label,
                        "page": page_idx + 1,
                        "lines": [],
                        "tables": [],
                    }
                    just_started_article = True
                    continue

                # 4. Part / chapter uppercase subtitles often appear as a second line below the header.
                if expecting_part_subtitle and clean_line.isupper():
                    current_part = f"{current_part} - {clean_line}"
                    continue
                else:
                    expecting_part_subtitle = False

                if expecting_chapter_subtitle and clean_line.isupper():
                    current_chapter = f"{current_chapter} - {clean_line}"
                    continue
                else:
                    expecting_chapter_subtitle = False

                if current_article is None:
                    continue

                # 5. If the article title wraps to the next line, append it to the title instead of body text.
                # This handles cases like "Operations", "Non-residents", and similar short follow-up title lines.
                if just_started_article:
                    just_started_article = False
                    if (
                        not CLAUSE_REGEX.match(clean_line)
                        and not clean_line.endswith(".")
                        and not clean_line.endswith(":")
                        and len(clean_line.split()) <= 6
                    ):
                        current_article["title"] += " " + clean_line
                        continue

                # 6. Normal body line unwrapping: merge wrapped lines into a single sentence while preserving clause starts.
                if not current_article["lines"] or CLAUSE_REGEX.match(clean_line):
                    current_article["lines"].append(clean_line)
                else:
                    prev = current_article["lines"][-1]
                    if prev.endswith("-"):
                        current_article["lines"][-1] = prev[:-1] + clean_line
                    else:
                        current_article["lines"][-1] = prev + " " + clean_line

        # Finalize the last article in the document if one is still open.
        if current_article:
            current_article["text"] = "\n".join(current_article["lines"])
            del current_article["lines"]
            articles.append(current_article)

    # Package all extracted articles into the final document structure expected by the output JSON schema.
    document_data = {
        "proclamation_no": "979/2016",
        "title": "Federal Income Tax Proclamation",
        "publication_date": "18th August, 2016",
        "effective_date": "8th July, 2016",
        "language": "en",
        "total_articles": len(articles),
        "articles": articles,
    }

    # Ensure the output directory exists and write the final JSON to disk.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(document_data, f, indent=2, ensure_ascii=False)

    print(f"Successfully saved {len(articles)} articles to {output_path}!")
    return document_data


if __name__ == "__main__":
    print("=" * 60)
    print(" SleTax Agent - Offline Ingestion Pipeline")
    print(" Target: Federal Income Tax Proclamation No. 979/2016")
    print("=" * 60)

    # 1. Validate that the source PDF actually exists before running
    if not PDF_PATH.exists():
        print(f"[ERROR] Corpus PDF not found at expected path: {PDF_PATH}")
        print("Please ensure 'ITP 979-2016 English.pdf' is placed inside 'data/corpus/'.")
        sys.exit(1)

    start_time = time.time()

    try:
        print(f"\n[INFO] Starting extraction from: {PDF_PATH.name}")
        data = extract_proclamation_to_json(PDF_PATH, OUTPUT_JSON_PATH)

        elapsed_time = time.time() - start_time

        print("\n" + "-" * 60)
        print(" INGESTION SUMMARY REPORT")
        print("-" * 60)
        print(f"• Document Title  : {data['title']} (Proclamation No. {data['proclamation_no']})")
        print(f"• Publication Date: {data['publication_date']}")
        print(f"• Effective Date  : {data['effective_date']}")
        print(f"• Total Articles  : {data['total_articles']} / 102 extracted successfully")
        print(f"• Output File     : {OUTPUT_JSON_PATH}")
        print(f"• Processing Time : {elapsed_time:.2f} seconds")
        print("-" * 60)

        # Quick validation check on wrapped titles
        print("\n[VERIFICATION] Checking multi-line article title alignments:")
        for num in [38, 50, 90]:
            art = next((a for a in data["articles"] if a["article_number"] == num), None)
            if art:
                print(f"  - Article {num}: {art['title']}")

        print("\n[SUCCESS] Ingestion pipeline completed cleanly. Ready for RAG indexing!")

    except Exception as e:
        print(f"\n[CRITICAL ERROR] Ingestion failed due to an exception: {e}")
        sys.exit(1)