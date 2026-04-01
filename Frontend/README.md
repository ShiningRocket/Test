Earnings Extractor - Frontend
==============================

This is the user interface for the Earnings Extractor. It is a Next.js
application that lets you upload earnings documents, watch the extraction
pipeline run in real time, review the extracted financial data, and download
the results.

The frontend communicates with the Python backend over HTTP. The backend must
be running before you use the frontend.


Technology
----------

  Next.js 16 with the App Router
  React 19
  TypeScript
  Tailwind CSS v4
  Geist font (loaded automatically from Google Fonts)


Requirements
------------

  Node.js 18 or higher
  npm


Setup (first time only)
------------------------

Navigate to this folder:

  cd Frontend

Install dependencies:

  npm install

Copy the environment file:

  Windows:   copy .env.example .env.local
  Mac/Linux: cp .env.example .env.local

The .env.local file contains two variables. Both should point to the backend
address. The defaults work if you are running everything locally:

  NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
  INTERNAL_API_BASE_URL=http://localhost:8000

NEXT_PUBLIC_API_BASE_URL is used by the browser when making API calls from
client components. INTERNAL_API_BASE_URL is used by the Next.js server when
making API calls from server components during server-side rendering.


Starting the development server
---------------------------------

  npm run dev

The application will be available at http://localhost:3000.

Note: The dev script uses --webpack instead of the default Turbopack bundler.
This is intentional. Turbopack has a known panic bug on Windows that causes
the server to crash repeatedly during development. Webpack is stable.


Available scripts
-----------------

  npm run dev      Start the development server (uses webpack)
  npm run build    Build for production
  npm run start    Start the production server (run build first)
  npm run lint     Run ESLint


Pages
-----

  /              Home page. Shows the extraction pipeline steps, output
                 field categories, and confidence level reference. Also
                 shows whether the backend is reachable and whether OpenAI
                 is configured.

  /upload        Upload a PDF, DOCX, TXT, or MD file. Shows a progress bar
                 as the pipeline runs. Downloads the Excel file automatically
                 when extraction is complete, then navigates to the document
                 detail page.

  /documents     List of all processed documents with company name, quarter,
                 document type, investor score, extraction confidence, and
                 status.

  /documents/[id]  Detail page for a single document. Shows all extracted
                   fields in a single unified table. All fields appear in one
                   list regardless of how they were found. Only fields that
                   were actually found in the document are shown. Fields that
                   were not found do not appear at all. Dynamic fields carry
                   a human-readable label set by the AI.

                   The page has three tabs:

                   Metrics           - The full extraction table with values,
                                       Method Confidence, method, and source
                                       evidence quotes.

                   Review            - Edit any field value and save corrections.

                   Accuracy vs Source - Enter known correct values from the
                                        original document to measure extraction
                                        accuracy against the 90% target.


What the output looks like
---------------------------

The extracted fields shown on the detail page and written to the output files
are different for every document because they reflect what the document
actually contains. All fields are treated equally regardless of how they
were found.

For a technology company prepared report, you might see:

  Total Revenue, Gross Profit, Net Income, EPS, Operating Income,
  Operating Margin, Gross Margin, Operating Expenses, Operating Cash Flow,
  Free Cash Flow

For a bank earnings call transcript, you might see:

  Total Revenue, Net Income, EPS, Operating Expenses, Return on Tangible
  Common Equity, Net Interest Margin, Efficiency Ratio, CET1 Ratio,
  Tangible Book Value Per Share

No empty rows appear. If a field does not exist in the document, it is not
included in the display or in any output file.

All numeric values are shown at full precision. A value of 16.661 is
displayed as $16.661M, not rounded to $16.7M. A value of 1,688 in a billions
table is displayed as $1,688B, not $1.7B.


Method Confidence versus accuracy
-----------------------------------

The Method Confidence percentage shown in the table and in the stat card
reflects how the value was found, not whether it is correct.

  100%  GAAP-labeled table row
   95%  Generic alias table match or text-line match
   90%  Regex pattern match in a transcript
   85%  Derived by calculation
   80%  Found by the AI

To verify that extracted values are correct, use the Accuracy vs Source tab.
Enter the known correct values from the original document and the system will
compare them against what was extracted, reporting the percentage of fields
that match within a 2% tolerance.


File structure
--------------

  app/
    layout.tsx           Global layout. Renders the navigation header and
                         wraps all pages in the dark background.
    globals.css          Global styles. Sets dark mode and font.
    page.tsx             Home page with pipeline overview and output fields.
    upload/
      page.tsx           Upload form with drag-and-drop and progress tracking.
    documents/
      page.tsx           Document list (server component, fetches on render).
      [id]/
        page.tsx         Document detail (client component, polls for progress).
  components/
    SiteHeader.tsx       Navigation header with links and Upload button.
  lib/
    api.ts               All backend API calls and TypeScript types.


API calls
---------

All communication with the backend goes through lib/api.ts. The functions are:

  getHealth()                    Check backend status and OpenAI configuration
  getDocuments()                 Fetch the document list
  getDocument(id)                Fetch a single document with all extractions
  uploadDocument(formData)       Upload a file
  reviewDocument(id, fields)     Submit corrected field values
  exportUrl(id, format)          Build the URL for a file download
  evaluateDocument(id, payload)  Run an accuracy check against known values


Environment variables
---------------------

  NEXT_PUBLIC_API_BASE_URL    Backend URL used by browser-side code.
                              Must start with NEXT_PUBLIC_ to be accessible
                              in client components.

  INTERNAL_API_BASE_URL       Backend URL used by server-side code during
                              server-side rendering. Can be a private network
                              address if the backend is not publicly exposed.
