Architecture and Design
========================

This document explains the full technical architecture of the Earnings
Extractor, why each component was designed the way it was, and how the
pieces fit together. It is intended to help you explain the project to
others in detail.


Why this project exists
------------------------

Financial analysts and investment teams receive earnings documents every
quarter for every company they cover. Manually reading each document and
copying numbers into a spreadsheet takes time and introduces human error.
The goal of this project is to automate that process reliably enough that
the output can be trusted without re-reading the source document for every
field.

The client gave us two document types: earnings call transcripts and prepared
quarterly reports. They set a 90% accuracy target. They want GAAP values
whenever both GAAP and non-GAAP figures appear. They want a score that lets
investors judge performance at a glance.

The additional constraint that shaped the architecture is that different
companies report different metrics. A technology company reports gross profit
and gross margin. A bank reports net interest margin, return on tangible
common equity, and an efficiency ratio. A fixed schema with the same columns
for every document would produce empty rows for metrics that simply do not
exist in that document. The architecture therefore uses a dynamic schema:
extract whatever is actually present, and include only those fields in the
output. All extracted fields are treated equally regardless of how they were
found.


High-level structure
---------------------

The application has two parts that run independently.

The backend is a Python API built with FastAPI. It receives uploaded files,
runs the extraction pipeline in the background, stores results in memory,
writes output files to disk, and serves them through REST endpoints.

The frontend is a Next.js application. It provides the upload interface,
shows pipeline progress in real time, displays extracted results, and
triggers file downloads.

They communicate over HTTP. The frontend calls the backend API. There is no
shared database.


Backend file structure
-----------------------

  Backend/Backend/
    app/
      main.py                    All API routes
      config.py                  Settings loaded from .env
      schemas/
        documents.py             Response shapes for the API
        upload.py                Upload response
        review.py                Review request shape
      services/
        pdf_service.py           Reads PDFs and DOCX files into structured pages
        classify_service.py      Decides if a document is a report or transcript
        sector_service.py        Detects the company industry sector
        normalize.py             Parses number strings, formats human-readable values
        scoring.py               Computes the investor score
        openai_service.py        OpenAI client and system prompt
        pipeline_service.py      Orchestrates the full extraction workflow
        registry_service.py      Writes Excel, CSV, and JSON output files
        validate_extractions.py  Sanity checks on extracted values
      extractors/
        prepared_report.py       Table-first extractor for prepared reports
        transcript.py            Regex-first extractor for transcripts
        llm_verify.py            LLM fallback for missing standard fields
        llm_supplemental.py      LLM pass for company-type-specific fields
      store/
        document_store.py        In-memory document store (thread-safe)
    data/
      uploads/                   Uploaded files stored here
      registry/
        exports/                 Output files written here


Frontend file structure
------------------------

  Frontend/
    app/
      page.tsx                   Home page with pipeline overview
      layout.tsx                 Global layout with navigation header
      globals.css                Global styles
      upload/
        page.tsx                 Upload form with progress tracking
      documents/
        page.tsx                 Document list
        [id]/
          page.tsx               Document detail with metrics, review, and export
    components/
      SiteHeader.tsx             Navigation header
    lib/
      api.ts                     All backend API calls and TypeScript types


The extraction pipeline
------------------------

When a file is uploaded, the backend creates a document record and immediately
returns a document ID to the frontend. The actual extraction runs in a
background task so the HTTP response is instant. The frontend polls the
document status every two seconds and updates the progress bar.

The pipeline has seven steps.


Step 1 - Ingestion

pdf_service.py reads the file using pdfplumber for PDFs or python-docx for
Word documents. The output is a list of page objects. Each page object
contains the raw text and any structured table data that pdfplumber could
extract. Tables are represented as lists of rows, where each row is a list
of cell values.

Keeping text and tables separate matters because the table extractor needs
the structured cell data, while the regex extractor works on the raw text.


Step 2 - Classification

classify_service.py reads the first few pages and counts keyword signals.
Words like "operator", "question and answer", "thank you", and speaker names
followed by colons indicate a transcript. Words like "condensed consolidated",
"balance sheet", "three months ended", and "per share" indicate a prepared
report.

The classifier returns one of two values: "prepared_report" or "transcript".
This single decision determines which extractor runs next.


Step 3 - Sector Detection

sector_service.py scans the first ten pages for industry-specific keywords.
It counts hits per sector and returns the sector with the most hits, provided
it clears a minimum-hit threshold to prevent a single incidental mention from
mis-classifying a document.

The sectors are: financial, technology, energy, general.

This tag is used downstream to guide the dynamic LLM pass and to apply
sector-appropriate thresholds in the investor score.


Step 4 - Deterministic Extraction

For prepared reports, prepared_report.py runs a table-first extraction.

  It scans every table on every page.
  For each table, it looks at the column headers to find the most recent
  reporting period. A table might show Q2-2024, Q3-2024, Q4-2024, Q1-2025,
  Q2-2025 side by side. The extractor parses each header and picks the column
  with the highest date value.
  For each row, it checks the row label against a list of known aliases for
  each field. GAAP-labeled aliases are listed first so they win over generic
  aliases when both match.
  It applies the page-level scale multiplier (millions or billions) to bare
  numbers that have no unit suffix.
  If a field is not found in any table, it falls back to scanning page text
  line by line.

For transcripts, transcript.py runs a regex-first extraction.

  It scans each page with a set of regular expression patterns for each field.
  Patterns are written to match natural language. For example, the pattern
  for net income matches phrases like "net income of $4.1 billion" and
  "we reported $4.1 billion in net income".
  Per-share and percentage fields are excluded from scale inference to prevent
  a number like $1.96 from being incorrectly labeled as $1.96 billion just
  because the word billion appears nearby in the sentence.
  The extractor includes bank-specific patterns. Banks use "non-interest
  expense" instead of "operating expenses" and "net interest margin" instead
  of "gross margin". These patterns are included so the same extractor works
  for both types of companies.
  After the regex pass, gross margin is derived from gross profit and total
  revenue if both were found but the margin percentage was not stated.


Step 5 - LLM Verification

If an OpenAI API key is configured, llm_verify.py is called for any standard
field that is still missing or ambiguous after deterministic extraction.

The function builds a context string from the most relevant pages of the
document. Pages are scored by counting how many keywords related to the
missing fields appear in each page. The highest-scoring pages are sent first
up to a character limit.

The prompt lists only the missing fields and asks the model to find them in
the provided text. The model is instructed to prefer GAAP values, to use
exact numbers from the document, and to include a verbatim quote as evidence
for each value it returns.

LLM-sourced values receive a confidence of at most 0.80, which is below the
deterministic range. This ensures that deterministic results always take
priority over AI results for the same field.


Step 5.5 - Dynamic LLM Pass

After the standard fields are verified, llm_supplemental.py runs a second
AI pass to extract company-type-specific metrics that are not in the standard
schema.

The model is given the sector tag, the list of standard fields already
extracted, and the most relevant document pages. It is told which fields were
already found so it does not duplicate them. It is instructed to return only
fields where it found an actual value in the document. Fields with no value
are omitted from the response entirely.

For a financial sector document, the model is guided toward metrics like
return on tangible common equity, efficiency ratio, net interest margin, and
CET1 ratio. For a technology document, it is guided toward cloud revenue,
annual recurring revenue, and research and development expense. For energy,
it is guided toward production volumes, capital expenditures, and EBITDA.

The confidence cap for these fields is also 0.80.

The fields returned by this pass are merged directly into the main extraction
list alongside the standard fields. There is no separate category. Every
field in the output is a regular field regardless of which step found it.

The unit for each dynamic field is determined from the raw string: a value
containing "%" is a percent, a value containing "$" or a scale word is a
dollar amount, and a field name containing "per_share" is a per-share value.
This unit tag drives the formatting so that dollar amounts display with B/M/K
suffixes and percentages display with a % sign.


Step 6 - Investor Score

scoring.py computes the investor score using only rules and the extracted
numbers. No AI is involved in this step.

The scoring checks signals in order:

  Explicit management phrases. High-signal phrases like "it was a strong
  quarter" or "positive operating leverage" are detected first and carry
  the most weight.

  Year-over-year changes. The system looks for phrases like "revenue up 12%"
  or "income decreased 5%" and counts up versus down signals.

  Management tone. If positive words significantly outnumber negative words
  and no explicit phrase fired, a small tone signal is added.

  Guidance. Raised guidance adds a point. Lowered or cautious guidance
  subtracts a point.

  Margin levels. For general companies, gross margin above 25% or operating
  margin above 15% adds a point. For financial companies, return on tangible
  common equity above 12% and efficiency ratio below 60% are the equivalent
  signals.

  Dynamic field signals. When company-type-specific fields are available,
  the scorer uses them. For banks, CET1 ratio above 13% is a positive capital
  signal.

The internal signal score maps to a label and a 0-100 numeric value:
Strong (85), Positive (65), Neutral (50), Negative (35), Weak (15).


Step 7 - Export

registry_service.py writes four files to disk. The columns in the Excel and
CSV files are built dynamically from whatever was actually extracted. No
empty columns appear. All fields are formatted uniformly regardless of origin.

  doc_N_metrics.xlsx     Excel workbook with a Report sheet and a Field
                         Details sheet. The Report sheet contains one row
                         with all extracted fields. All field columns use
                         the same header color. The Field Details sheet
                         shows every field with its confidence, method, and
                         source quote for audit purposes.

  doc_N_metrics.csv      Flat CSV row. Columns are dynamic and contain only
                         the fields that were extracted from this document.

  doc_N_evidence.json    Full extraction detail including normalized values,
                         evidence quotes, page references, and confidence
                         values for every extracted field.

  doc_N_review_flags.csv Fields that have low confidence, formatted for a
                         human reviewer.


How numeric precision is preserved
------------------------------------

The original document is the source of truth. If a document states a value
as 16.661, the output must show 16.661. Rounding it to 16.7 changes the
number and introduces an error that was not in the source.

The normalize.py formatting functions split each scaled value into its integer
and fractional parts. The integer part receives a thousands separator and the
fractional part is preserved at up to six decimal places with trailing zeros
stripped. This means:

  22,496 million  displays as  $22.496B
  16,661 thousand displays as  $16.661M
  1,688 billion   displays as  $1,688B    (thousands separator, not $1.7B)
  3,401 billion   displays as  $3.401B    (not $3.4B)
  923 million     displays as  $923M
  146 million     displays as  $146M

Percentage values use up to four decimal places with trailing zeros stripped:

  17.20%   displays as  17.2%
  9.40%    displays as  9.4%
  17.23%   displays as  17.23%
  16.6612% displays as  16.6612%

The raw normalized value stored in the document store is always the
full-precision float parsed from the document. The formatted string is
generated only for display and export. This means the raw value can always
be used for calculations without any precision loss from formatting.


How confidence works
---------------------

Confidence is a number between 0.0 and 1.0 that represents how reliable the
extraction method was, not how closely the value matches some ground truth.
The system has no ground truth to compare against at extraction time.

The tiers are:

  1.00  GAAP-labeled table row, most specific alias
  0.95  Table row with generic alias, or text-line match
  0.90  Regex pattern match in transcript text
  0.85  Derived by calculation, or non-GAAP labeled row
  0.80  LLM verified (both standard and dynamic passes)
  0.00  Not found

The primary purpose of these tiers is to resolve conflicts. If a table match
and a regex match both find values for the same field, the table match wins
because it has higher confidence. The tiers are not a statement about whether
the extracted value is correct.

Overall Method Confidence shown in the UI is the average confidence across
all fields that were actually extracted, including both standard and
company-type-specific fields. Fields that were not found are absent from the
output and do not affect the calculation.

To verify that extracted values are correct, use the Accuracy vs Source tab
on the document detail page. Enter the known correct values from the original
document and the system will compare them against what was extracted, reporting
the percentage of fields that match within a 2% tolerance.


The dynamic output schema
--------------------------

Each document produces a unique set of output columns. The columns are built
from all fields that were successfully extracted, regardless of which pipeline
step found them.

The registry_service builds the column list at export time by iterating over
the extraction list in order. The Excel header row and the CSV fieldnames list
are both built from this dynamic column list. All columns use the same
formatting and styling.

This design means the client always receives a clean spreadsheet with exactly
the data that exists in the document, with no empty placeholders and no
artificial distinction between field types.


The document store
-------------------

document_store.py holds all document data in a Python dictionary in memory.
It uses a threading lock so that background pipeline tasks and API request
handlers can access the store at the same time without corrupting data.

Documents are also written to a JSON file on disk after each update so that
if the process restarts, the export files on disk still exist even though the
in-memory store is empty. The JSON file is read back on startup to restore
the document list.

This is intentionally simple. A production system would use a database.


API design
-----------

All endpoints are under /documents to reflect that the core entity is a
document, not a job or a task.

  GET  /health                          Backend and OpenAI status
  POST /documents                       Upload a file
  GET  /documents                       List all documents
  GET  /documents/{id}                  Full document detail with extractions
  POST /documents/{id}/review           Submit human corrections
  GET  /documents/{id}/export           Download output files
  POST /documents/{id}/evaluate         Measure accuracy against known values

The export endpoint regenerates the output files on every call so that if a
document was reviewed after initial processing, the downloaded files always
reflect the latest state.

The evaluate endpoint accepts a list of field names and expected numeric
values. It compares each expected value against the extracted value using a
relative error check for large numbers and a mixed absolute/relative check
for small numbers like EPS. This lets you measure extraction accuracy against
a known-correct spreadsheet.


Frontend architecture
----------------------

The frontend is a Next.js application using the App Router. Most pages are
server components that fetch data directly from the backend at render time.
The upload page and document detail page are client components because they
need browser-side state for the progress bar, tab switching, and form inputs.

The upload flow works as follows:

  The user selects a file and clicks Upload and extract.
  The frontend posts the file to the backend and receives a document ID.
  The frontend polls the document status endpoint every two seconds.
  Each poll updates the progress bar and step label.
  When the pipeline completes, the frontend triggers an Excel download and
  then navigates to the document detail page.

The document detail page displays all extracted fields in a single unified
table. All fields appear in one list regardless of how they were found. Only
fields with a status of "extracted" are shown. Fields that were not found do
not appear. Dynamic fields carry a human-readable label set by the AI (for
example, "Return on Tangible Common Equity") which is used as the column
header in place of the snake_case field name.

The page has three tabs:

  Metrics          Shows all extracted fields with values, Method Confidence,
                   method, and source evidence quotes.

  Review           Lets the user edit any field value and save corrections.

  Accuracy vs Source  Lets the user enter known correct values from the
                      original document and measures extraction accuracy.
                      This is the correct tool for verifying whether the
                      system met the 90% accuracy target.

Browsers block multiple programmatic file downloads triggered without a
direct user interaction. For this reason only the Excel file downloads
automatically. The CSV, JSON, and review flags files are available as buttons
on the document detail page.


Technology choices
-------------------

FastAPI was chosen for the backend because it is fast, has built-in async
support for background tasks, and generates automatic API documentation.

pdfplumber was chosen over pypdf for the main extraction because it provides
structured table data in addition to raw text. pypdf is faster but only
provides text. The table data is essential for the prepared report extractor.

Next.js was chosen for the frontend because it supports both server-side
rendering and client-side interactivity in the same codebase. Server
components handle data fetching. Client components handle user interaction.

openpyxl was chosen for Excel generation because it provides full control
over cell formatting, colors, and column widths without requiring Excel to
be installed.

The in-memory store was chosen over a database to eliminate setup friction.
The application works immediately after installing Python and Node dependencies
without any database configuration.

The dev script uses webpack instead of Turbopack because Turbopack has a
known panic bug on Windows that causes the development server to crash
repeatedly. Webpack is stable on all platforms.


Accuracy approach
------------------

The 90% accuracy target is met through a combination of strategies.

For prepared reports, the table extractor with GAAP alias matching achieves
high accuracy because the data is in structured tables with labeled rows. The
main risk is selecting the wrong column in a multi-period table, which is
addressed by the column header date parsing logic.

For transcripts, the regex patterns are written to cover the natural language
variations that executives actually use. Bank-specific terminology is handled
with separate pattern sets. Per-share and percentage fields are excluded from
scale inference to prevent incorrect scaling.

The LLM verification pass improves coverage for fields that the deterministic
methods miss. The evidence quote requirement in the LLM prompt reduces
hallucination because the model must point to specific text in the document.

The dynamic LLM pass extends coverage to company-type-specific metrics that
the fixed alias lists cannot anticipate. The sector tag guides the model
toward the right metrics for each type of company.

Numeric precision is preserved throughout the pipeline. Values are stored as
full-precision floats and formatted for display only at the output stage. The
formatter splits each value into integer and fractional parts so that a value
like 1,688 billion is displayed as $1,688B rather than being divided and
rounded to $1.7B.

The evaluate endpoint allows accuracy to be measured against a known-correct
spreadsheet by uploading a document and then posting the expected values. The
system reports field-level accuracy and whether the 90% target is met.
