Earnings Extractor
==================

A full-stack application that reads earnings call transcripts and prepared
financial reports, extracts every financial metric present in the document,
scores the results, and exports everything to Excel, CSV, and JSON.

No database is required. The application runs entirely on your local machine
with two terminal windows.


What it does
------------

You upload a PDF. The system reads it, identifies the document type and the
company's industry sector, and then extracts every financial metric that
actually exists in that document. The output columns are different for every
document because they reflect what the document actually contains.

For a technology company prepared report, you might get:

  Total Revenue, Gross Profit, Net Income, EPS, Operating Income,
  Operating Margin, Gross Margin, Operating Expenses, Operating Cash Flow,
  Free Cash Flow

For a bank earnings call transcript, you might get:

  Total Revenue, Net Income, EPS, Operating Expenses,
  Return on Tangible Common Equity, Net Interest Margin, Efficiency Ratio,
  CET1 Ratio, Tangible Book Value Per Share

No empty rows. No "Not found" placeholders. If a field does not exist in the
document, it is simply not included in the output. All extracted fields are
treated equally regardless of whether they came from the deterministic
extractor, the LLM verification pass, or the AI dynamic-schema pass.

All numeric values are preserved at full precision. A value of 16.661 is
displayed as $16.661M, not rounded to $16.7M. A value of 1,688 in a billions
table is displayed as $1,688B, not $1.7B.

The system also computes an Investor Score (Strong, Positive, Neutral,
Negative, or Weak) with a 0-100 numeric value and a plain-language rationale.
For financial sector companies the score uses sector-specific signals such as
Return on Tangible Common Equity and efficiency ratio rather than the generic
gross margin thresholds used for other industries.

When extraction is complete, the application automatically downloads an Excel
file. You can also download a CSV, a JSON evidence file with source quotes,
and a review flags CSV from the document detail page.


Requirements
------------

  Python 3.10 or higher
  Node.js 18 or higher
  An OpenAI API key (optional but strongly recommended)

Without an OpenAI key, the system uses deterministic extraction only. Fields
that cannot be found by pattern matching are left out of the output. With a
key, an AI verification pass fills in missing standard fields, and a second
AI pass extracts company-type-specific metrics that vary by industry.


How to run
----------

Open two terminal windows. One runs the backend, the other runs the frontend.


Terminal 1 - Backend
--------------------

Navigate to the backend folder:

  cd "New folder/Backend/Backend"

Create a virtual environment (first time only):

  python -m venv .venv

Activate it:

  Windows:   .venv\Scripts\activate
  Mac/Linux: source .venv/bin/activate

Install dependencies (first time only):

  pip install -r requirements.txt

Copy the example environment file (first time only):

  Windows:   copy .env.example .env
  Mac/Linux: cp .env.example .env

Open the .env file and add your OpenAI API key if you have one:

  OPENAI_API_KEY=sk-...

Start the backend:

  python run_server.py

You should see:

  Uvicorn running on http://localhost:8000


Terminal 2 - Frontend
---------------------

Navigate to the frontend folder:

  cd "New folder/Frontend"

Install dependencies (first time only):

  npm install

Copy the example environment file (first time only):

  Windows:   copy .env.example .env.local
  Mac/Linux: cp .env.example .env.local

Start the frontend:

  npm run dev

You should see:

  Ready on http://localhost:3000

Open http://localhost:3000 in your browser.


Using the application
---------------------

1. Click Upload in the top navigation bar.
2. Drop a PDF file onto the upload area or click to browse.
3. Click Upload and extract.
4. A progress bar shows each pipeline step as it runs.
5. When processing is complete, the Excel file downloads automatically.
6. The browser navigates to the document detail page where you can:
   - Review all extracted fields with their source quotes
   - Edit any value in the Review tab
   - Run an accuracy check in the Accuracy vs Source tab
   - Download CSV, Evidence JSON, or Review Flags CSV


Output files
------------

Four files are written to Backend/data/registry/exports/ for each document:

  doc_N_metrics.xlsx      Formatted Excel workbook. The Report sheet contains
                          one row with only the fields actually extracted from
                          this document. The Field Details sheet shows every
                          field with its confidence, method, and source quote.

  doc_N_metrics.csv       Flat CSV row. Columns are dynamic and contain only
                          the fields that were extracted from this document.

  doc_N_evidence.json     Full extraction detail with normalized values,
                          evidence quotes, page references, and confidence
                          values for every extracted field.

  doc_N_review_flags.csv  Fields that have low confidence, formatted for a
                          human reviewer.


Supported file types
--------------------

  PDF (.pdf)
  Word document (.docx)
  Plain text (.txt)
  Markdown (.md)

Scanned PDFs that contain only images and no embedded text cannot be
processed. The system detects this and returns a clear error message.


Notes on accuracy
-----------------

The system targets 90% accuracy on the standard headline metrics. For prepared
reports with structured financial tables, accuracy is typically 95% or higher.
For earnings call transcripts, accuracy depends on how explicitly the speaker
states each metric.

All numeric values are extracted and displayed at full precision. The system
does not round extracted values. A number that appears as 16.661 in the
document will be stored as 16.661 and displayed as $16.661M. A bare number
like 1,688 in a table marked "(in billions)" will be displayed as $1,688B.

GAAP values are always preferred over non-GAAP or adjusted figures when both
appear in the same document.

The investor score is based on language patterns and extracted numbers, not on
analyst consensus estimates. It reflects whether the company described its own
results positively and whether key metrics moved in the right direction.

Method Confidence shown in the UI reflects how the value was found (table
match, regex, or AI), not whether it is correct. To verify correctness against
the original document, use the Accuracy vs Source tab on the document detail
page.


Stopping the application
------------------------

Press Ctrl+C in each terminal window.
