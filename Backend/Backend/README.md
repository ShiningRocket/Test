Earnings Extractor - Backend
=============================

This is the API and extraction engine for the Earnings Extractor. It is a
Python application built with FastAPI that receives uploaded earnings documents,
runs a multi-step extraction pipeline in the background, stores the results,
and serves them through a REST API.

No database is required. All document data is held in memory while the process
is running and written to JSON and CSV files on disk.


Technology
----------

  Python 3.10 or higher
  FastAPI
  pdfplumber (PDF text and table extraction)
  python-docx (Word document support)
  openpyxl (Excel file generation)
  OpenAI Python SDK (optional, for LLM passes)
  pydantic-settings (configuration from .env file)
  uvicorn (ASGI server)


Requirements
------------

  Python 3.10 or higher


Setup (first time only)
------------------------

Navigate to this folder:

  cd Backend/Backend

Create a virtual environment:

  python -m venv .venv

Activate it:

  Windows:   .venv\Scripts\activate
  Mac/Linux: source .venv/bin/activate

Install dependencies:

  pip install -r requirements.txt

Copy the environment file:

  Windows:   copy .env.example .env
  Mac/Linux: cp .env.example .env

Open the .env file. If you have an OpenAI API key, add it:

  OPENAI_API_KEY=sk-...
  OPENAI_MODEL=gpt-4o-mini

The application works without a key. Fields that cannot be found by pattern
matching will be absent from the output rather than being filled by the AI.


Starting the server
--------------------

  python run_server.py

The server starts on http://localhost:8000 with auto-reload enabled.
You should see:

  INFO     uvicorn.error Application startup complete.

To change the host or port, edit these lines in .env:

  BACKEND_HOST=localhost
  BACKEND_PORT=8000


API endpoints
-------------

  GET  /health
       Returns backend status, whether OpenAI is configured, and the model
       name. Does not expose the API key.

  POST /documents
       Upload a document. Accepts multipart/form-data with a "file" field.
       Returns the document ID immediately. Extraction runs in the background.

  GET  /documents
       Returns a list of all documents with summary information.

  GET  /documents/{id}
       Returns full detail for one document including all extracted fields,
       confidence values, evidence quotes, and the investor score.

  POST /documents/{id}/review
       Submit corrected field values. Regenerates the output files.

  GET  /documents/{id}/export?format=xlsx|csv|json|review
       Download an output file. Regenerates the file before serving it so
       the download always reflects the latest state including any corrections.

       xlsx    Formatted Excel workbook
       csv     Flat CSV row with dynamic columns
       json    Full evidence JSON with source quotes per field
       review  CSV of fields that need human review

  POST /documents/{id}/evaluate
       Measure extraction accuracy against known correct values. Send a list
       of field names and expected numeric values. Returns field-level results
       and whether the 90% accuracy target is met.


Extraction pipeline
--------------------

When a document is uploaded, the pipeline runs these steps in order:

  1  Ingestion
     pdfplumber reads the PDF and extracts text and table data per page.
     python-docx handles Word documents.

  2  Classification
     A keyword-based heuristic decides whether the document is a prepared
     report or an earnings call transcript. This determines which extractor
     runs next.

  3  Sector Detection
     A keyword-based heuristic scans the first ten pages and assigns a sector
     tag: financial, technology, energy, or general. This guides the dynamic
     LLM pass and adjusts the investor score thresholds.

  4  Deterministic extraction
     Prepared reports: table-first. Scans financial tables, identifies the
     most recent reporting column by parsing date headers, and matches row
     labels against known field aliases. GAAP-labeled rows take priority.

     Transcripts: regex-first. Scans page text with patterns written to match
     natural language. Bank-specific terminology is handled with separate
     patterns. Gross margin and operating margin are derived from other
     extracted fields when not stated explicitly.

  5  LLM verification
     If OPENAI_API_KEY is set, any standard field still missing after
     deterministic extraction is sent to the OpenAI API with the most relevant
     document pages as context. The model is instructed to prefer GAAP values
     and provide verbatim evidence quotes. Confidence cap: 0.80.

  5.5  Dynamic LLM pass
     A second AI pass extracts company-type-specific fields that are not in
     the standard schema. For a bank this might include return on tangible
     common equity, efficiency ratio, and CET1 ratio. For a technology company
     it might include cloud revenue and annual recurring revenue. The model
     returns only fields where it found an actual value. These fields are
     merged into the main extraction list as regular fields. Confidence cap: 0.80.

  6  Investor score
     A rule-based score is computed from management language, year-over-year
     signals, guidance statements, margin levels, and any available
     company-type-specific fields. No AI is used here.
     Output: Strong, Positive, Neutral, Negative, or Weak, plus a 0-100 number.

  7  Export
     Four files are written to data/registry/exports/:
       doc_N_metrics.xlsx
       doc_N_metrics.csv
       doc_N_evidence.json
       doc_N_review_flags.csv


Confidence tiers
-----------------

Confidence represents how reliable the extraction method was. It is used
to resolve conflicts when multiple methods find different values for the
same field. Higher confidence always wins.

  1.00   GAAP-labeled table row, most specific alias
  0.95   Table row with generic alias, or text-line match
  0.90   Regex pattern match in transcript text
  0.85   Derived by calculation, or non-GAAP labeled row
  0.80   LLM verified (both standard and dynamic passes)
  0.00   Not found

Overall Method Confidence is the average across all fields that were actually
extracted, including both standard and company-type-specific fields. Fields
that were not found are absent from the output and do not affect the average.


Field statuses
--------------

  extracted      A value was found and is included in the output.
  ambiguous      A value was found but the system is uncertain about it.
  None           The field was expected but could not be found.
  not_disclosed  The field is not expected in this document type.
  needs_review   Extracted but confidence is below the review threshold.

Only fields with status "extracted" appear in the output files and the UI.
All other statuses are used internally for routing and review flagging.


File structure
--------------

  app/
    main.py                    All API routes
    config.py                  Settings loaded from .env
    run_server.py              Entry point, starts uvicorn
    schemas/
      documents.py             API response shapes
      upload.py                Upload response
      review.py                Review request shape
    services/
      pdf_service.py           Reads files into structured page objects
      classify_service.py      Keyword-based document type classifier
      sector_service.py        Keyword-based industry sector detector
      normalize.py             Number parsing and human-readable formatting
      scoring.py               Rule-based investor score
      openai_service.py        OpenAI client initialization
      pipeline_service.py      Full pipeline orchestration
      registry_service.py      Writes Excel, CSV, and JSON output files
      validate_extractions.py  Sanity checks on extracted values
    extractors/
      prepared_report.py       Table-first extractor
      transcript.py            Regex-first extractor
      llm_verify.py            LLM fallback for missing standard fields
      llm_supplemental.py      Dynamic LLM pass for company-type-specific fields
    store/
      document_store.py        In-memory document store with disk persistence
  data/
    uploads/                   Uploaded files (created automatically)
    registry/
      exports/                 Output files (created automatically)
      document_store.json      Persisted document records


Configuration reference
------------------------

All settings are loaded from the .env file in this directory.

  OPENAI_API_KEY        Your OpenAI API key. Leave blank to disable LLM.
  OPENAI_MODEL          Model to use. Default: gpt-4o-mini
  OPENAI_CHUNK_CHARS    Max characters sent to the LLM per call. Default: 30000
  UPLOAD_DIR            Where uploaded files are stored. Default: ./data/uploads
  REGISTRY_DIR          Where output files are stored. Default: ./data/registry
  BACKEND_HOST          Host to bind the server to. Default: localhost
  BACKEND_PORT          Port to listen on. Default: 8000


Supported file types
---------------------

  .pdf     PDF documents (text-based, not scanned images)
  .docx    Microsoft Word documents
  .txt     Plain text files
  .md      Markdown files

Scanned PDFs that contain only images and no embedded text are not supported.
The pipeline detects this case and returns a clear error message.


Data persistence
-----------------

Document records are stored in memory while the process is running. They are
also written to data/registry/document_store.json after each update. If the
process restarts, the JSON file is read back on startup so that previously
processed document records are restored.

The export files (xlsx, csv, json, review csv) are written to disk and persist
across restarts. The document list in the frontend will be empty after a
restart until the store is reloaded from the JSON file.
