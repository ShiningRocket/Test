Problem Solving Notes
=====================

This file explains the decisions made during development and the reasoning
behind the key design choices.


The core problem
----------------

The client receives two types of earnings documents as PDFs: prepared
quarterly reports and earnings call transcripts. They want financial metrics
extracted from each document into a spreadsheet, with at least 90% accuracy.
They also want a score that tells investors at a glance whether the company
had a strong or weak quarter.

The two document types are structurally very different. A prepared report
contains formatted financial tables with labeled rows and columns. A
transcript is a spoken conversation that has been typed up, where numbers
appear inside sentences rather than in tables. The extraction approach has
to be different for each.

A further complication is that different companies report different metrics.
A technology company reports gross profit and gross margin. A bank reports
net interest margin, return on tangible common equity, and an efficiency
ratio. Using a fixed schema that lists the same columns for every document
produces empty rows for metrics that simply do not exist in that document.
The solution is a dynamic schema: extract whatever is actually present, and
include only those fields in the output.


Why deterministic extraction comes first
-----------------------------------------

The first instinct when seeing an extraction problem is to send the document
to an AI and ask it to pull out the numbers. That works, but it has problems.
AI models can hallucinate. They can pick up a prior-year comparison figure
instead of the current quarter. They can confuse non-GAAP adjusted numbers
with GAAP numbers. And every call costs money and takes time.

Pattern matching and table scanning do not hallucinate. If a regex matches
the sentence "net income of $4.1 billion", you know exactly what was matched
and where. If a table row labeled "Net income (GAAP)" contains the value
22,496, you know exactly which row and column it came from. The evidence is
auditable.

So the system uses deterministic methods first and only calls the AI for
fields that the deterministic methods could not find. This keeps costs low,
keeps latency low, and makes the results easier to verify.


How prepared reports are extracted
------------------------------------

Prepared reports are processed with a table-first approach.

The extractor uses pdfplumber to pull structured table data from each page.
For each table, it looks at the column headers to find which column represents
the most recent reporting period. Financial tables often show multiple quarters
side by side, so picking the right column matters. The extractor parses column
headers like "Q2-2025", "June 30, 2025", and "FY 2025" and selects the column
with the most recent date.

For each row in the table, the extractor checks the row label against a list
of known aliases for each field. For example, "Net income attributable to
common stockholders (GAAP)" and "Net income" and "Net earnings" all map to
the net_income field. GAAP-labeled aliases are checked first so that when
both a GAAP row and a non-GAAP row exist, the GAAP value wins.

If a field is not found in any table, the extractor falls back to scanning
the page text line by line. Some PDF generators write certain rows as plain
text rather than table cells, so this catches those cases.

Confidence for a GAAP table match is 1.00. For a generic alias table match
it is 0.95. For a text-line match it is also 0.95. For a non-GAAP row it is
0.85.


How transcripts are extracted
-------------------------------

Transcripts are processed with a regex-first approach.

The extractor scans each page of text with a set of regular expression
patterns for each field. The patterns are written to match the natural
language that executives use when speaking. For example:

  "net income of $4.1 billion"
  "we reported $4.1 billion in net income"
  "EPS of $1.96 on $21.6 billion of revenues"

One important detail: when a sentence contains multiple numbers, the scale
word (billion, million) from one number must not be applied to a different
number in the same sentence. For example, in "EPS of $1.96 on $21.6 billion
of revenues", the word billion belongs to revenues, not to EPS. The extractor
handles this by excluding per-share and percentage fields from scale inference.

The extractor also includes patterns for bank-specific terminology. Banks do
not use the same vocabulary as technology or manufacturing companies. For
example, banks use "non-interest expense" instead of "operating expenses", and
"net interest margin" instead of "gross margin". These bank-specific patterns
are included so that the same extractor works for both types of companies.

After the regex pass, the extractor attempts to derive gross margin from gross
profit and total revenue if both were found but the margin percentage was not
stated. The pipeline similarly derives operating margin from operating income
and total revenue.

Confidence for a regex match is 0.90. For a derived value it is approximately
0.85. For a prose fallback (no dollar amount, just a text summary) it is 0.80.


Sector detection
-----------------

Before extraction runs, the system scans the first ten pages for
industry-specific keywords. If it finds enough signals for a known sector,
it assigns a sector tag: financial, technology, energy, or general.

This tag is used in two places. First, it guides the supplemental LLM pass
toward the metrics that matter for that type of company. Second, it adjusts
the investor score thresholds. For a financial company, return on tangible
common equity above 12% is a healthy signal. For a general company, gross
margin above 25% is the equivalent signal. Using the same threshold for both
would produce misleading scores.


How the LLM is used
--------------------

After deterministic extraction, the AI is used in two separate passes.

The first pass fills in any standard fields that are still missing or
ambiguous. The prompt lists only the missing fields and provides the most
relevant pages of the document as context. Pages are scored by keyword
relevance so the most useful text is sent first. The model is instructed to
prefer GAAP values, to use exact numbers from the document rather than
calculating, and to include a verbatim evidence quote for every value it
returns. The confidence cap for this pass is 0.80.

The second pass extracts company-type-specific fields that are not in the
standard schema. For a bank, this might be return on tangible common equity,
efficiency ratio, net interest margin, and CET1 ratio. For a technology
company, it might be cloud revenue, annual recurring revenue, and research
and development expense. The model is told which fields were already extracted
and instructed to return only fields where it found an actual value. Fields
with no value are omitted from the response entirely.

Both passes use the same confidence cap of 0.80, which is below the
deterministic range. Deterministic results always take priority over AI
results for the same field.

All fields from both passes are merged into a single list. There is no
separate "supplemental" category in the output. Every extracted field is
a regular field regardless of how it was found.


Why numeric precision matters
-------------------------------

The original document is the source of truth. If a document states a value
as 16.661, the output must show 16.661. Rounding it to 16.7 changes the
number and introduces an error that was not in the source.

The formatting functions preserve every significant digit. The integer part
of a scaled value gets a thousands separator, and the fractional part is
preserved at up to six decimal places with trailing zeros stripped. This means:

  22,496 million  displays as  $22.496B
  16,661 thousand displays as  $16.661M
  1,688 billion   displays as  $1,688B    (thousands separator preserved)
  3,401 billion   displays as  $3.401B    (not $3.4B)
  923 million     displays as  $923M
  146 million     displays as  $146M

Percentage values use up to four decimal places with trailing zeros stripped:

  17.20%   displays as  17.2%
  9.40%    displays as  9.4%
  17.23%   displays as  17.23%
  16.6612% displays as  16.6612%

This approach preserves the precision of the source document without
displaying unnecessary trailing zeros.

The unit for each field is determined from the field name for standard fields
and from the raw string for dynamic fields. A value containing "%" is always
a percent. A value containing "$" or a scale word is always a dollar amount.
A field name containing "per_share" is always a per-share value. This prevents
a dollar amount from being formatted as a percentage or vice versa.


The dynamic output schema
--------------------------

Earlier versions of this system used a fixed schema: the same nine columns
appeared in every output file regardless of whether the document contained
those fields. This produced empty rows for fields that did not exist in the
document, which looked broken to the client.

The current system uses a dynamic schema. The output columns are built from
whatever was actually extracted from each specific document. A document that
contains ten extractable fields produces an output with ten data columns. A
document that contains six produces six. No empty rows appear in any output.

The Excel file, the CSV, and the frontend display all follow this principle.
The only fixed columns are the metadata columns (company name, quarter,
document type) and the score columns at the end.

All extracted fields are treated equally. Standard financial metrics and
company-type-specific metrics are merged into one list and appear in the
same table with the same formatting. There is no visual distinction between
them in the output.


Method Confidence versus accuracy
-----------------------------------

Method Confidence is a number between 0.0 and 1.0 that reflects how the
value was found, not whether it is correct.

  1.00  GAAP-labeled table row
  0.95  Generic alias table match or text-line match
  0.90  Regex pattern match in a transcript
  0.85  Derived by calculation
  0.80  Found by the AI

This is used to resolve conflicts. If two methods find different values for
the same field, the one with higher confidence wins. It is not a statement
about whether the extracted value matches the source document.

To verify that extracted values are correct, use the Accuracy vs Source tab
on the document detail page. Enter the known correct values from the original
document and the system will compare them against what was extracted, reporting
the percentage of fields that match within a 2% tolerance.

Overall Method Confidence shown in the UI is the average confidence across
all fields that were actually extracted, including both standard and
company-type-specific fields. Fields that were not found are absent from the
output and do not affect the calculation.


The investor score
-------------------

The investor score is computed entirely by rules, with no AI involved. This
keeps it fast, free, and explainable.

The scoring looks at several signals in order:

1. Explicit management phrases. Phrases like "it was a strong quarter" or
   "positive operating leverage" are high-confidence signals that are detected
   first. If the CEO explicitly says the quarter was strong, that matters more
   than word counts.

2. Year-over-year changes. The system looks for phrases like "revenue up 12%"
   or "income decreased 5%" and counts how many fields moved up versus down.

3. Management tone. If positive words significantly outnumber negative words
   and no explicit phrase fired, a small tone signal is added.

4. Guidance. If the company raised guidance, that adds a point. If guidance
   was lowered or the outlook was described as cautious, a point is subtracted.

5. Margin levels. For general companies, a gross margin above 25% or an
   operating margin above 15% adds a point. For financial companies, return
   on tangible common equity above 12% and an efficiency ratio below 60% are
   the equivalent signals.

6. Dynamic field signals. When company-type-specific fields are available,
   the scorer uses them. For banks, CET1 ratio above 13% adds a positive
   capital signal. For technology companies, the presence of cloud revenue
   and ARR is noted.

The internal signal score maps to labels and a 0-100 numeric:

  Strong   = 85
  Positive = 65
  Neutral  = 50
  Negative = 35
  Weak     = 15


Known limitations
-----------------

Scanned PDFs that contain only images and no embedded text cannot be
processed. The system detects this case and fails with a clear error message
rather than returning empty results.

The investor score is based on language patterns and extracted numbers, not
on analyst consensus estimates. It reflects whether the company described its
own results positively and whether key metrics moved in the right direction.
It does not compare against Wall Street expectations.

Segment-level income figures can be mistaken for consolidated figures in
transcripts. For example, if a bank transcript mentions "Wealth delivered
net income of $284 million" before mentioning the consolidated net income,
the regex extractor may capture the segment figure. The LLM verification
pass reduces this risk because the model is instructed to extract consolidated
company-level figures, but it is not eliminated entirely.

Document history resets when the backend process is restarted because the
store is in memory. The export files on disk persist, but the document list
in the UI will be empty after a restart until the JSON store file is reloaded
on startup.
