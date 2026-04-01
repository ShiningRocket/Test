"""Quick smoke tests for the five accuracy fixes."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.services.meta_inference import infer_company, infer_quarter
from app.services.scoring import compute_score, _detect_explicit_tone
from app.extractors.prepared_report import _row_match_alias_idx, FIELD_ALIASES

# ── Company / Quarter inference ───────────────────────────────────────────────
pages_tesla_legal = [
    {'page_num': 1, 'text': 'Q2 2025 Update\nTSLA Q2 2025'},
    {'page_num': 2, 'text': 'Tesla, Inc. reported revenue of 22.5 billion'},
]
assert infer_company(pages_tesla_legal) == 'Tesla, Inc.', f'Got: {infer_company(pages_tesla_legal)}'
assert infer_quarter(pages_tesla_legal) == 'Q2 2025'
print('Tesla (legal name): OK')

pages_ticker = [{'page_num': 1, 'text': 'Stock: (TSLA) Q2 2025 earnings'}]
assert infer_company(pages_ticker) == 'Tesla, Inc.', f'Ticker: {infer_company(pages_ticker)}'
print('Ticker lookup (TSLA): OK')

pages_citi = [
    {'page_num': 1, 'text': 'Citigroup Inc. Q1 2025 Earnings Call Transcript\nFirst Quarter 2025'},
]
assert infer_company(pages_citi) == 'Citigroup Inc.', f'Citi: {infer_company(pages_citi)}'
assert infer_quarter(pages_citi) == 'Q1 2025'
print('Citi (legal name + quarter): OK')

pages_brand = [{'page_num': 1, 'text': 'Tesla Q2 2025 Financial Results'}]
result = infer_company(pages_brand)
assert result is not None and 'Tesla' in result, f'Brand fallback: {result}'
print(f'Tesla (brand-before-quarter fallback): "{result}" OK')

# ── Alias index tiebreaker ────────────────────────────────────────────────────
idx_specific = _row_match_alias_idx(
    'net income attributable to common stockholders (gaap)', FIELD_ALIASES['net_income']
)
idx_generic = _row_match_alias_idx('net income', FIELD_ALIASES['net_income'])
assert idx_specific == 0, f'Most-specific alias should be idx 0, got {idx_specific}'
assert idx_generic > 0, f'Generic alias should be idx > 0, got {idx_generic}'
assert idx_specific < idx_generic, 'Specific alias must beat generic in max() call'
print(f'Net income alias tiebreaker: specific_idx={idx_specific} < generic_idx={idx_generic}: OK')

# ── Scoring ───────────────────────────────────────────────────────────────────
citi_text = (
    'it was a strong quarter. '
    'Expenses declined 5 percent year over year. '
    'Positive operating leverage across all five businesses.'
)
delta, reasons = _detect_explicit_tone(citi_text)
assert delta > 0, f'Citi explicit tone should be positive, got delta={delta}'
score, rationale = compute_score(citi_text, [])
assert score in ('Positive', 'Strong'), f'Expected Positive/Strong for Citi, got {score}'
print(f'Citi score={score}, explicit_delta={delta}: OK')

tesla_text = (
    'Total revenues declined 11 percent year over year. '
    'Operating income down 43 percent year over year.'
)
score_t, _ = compute_score(tesla_text, [{'field_name': 'gross_margin', 'normalized_value': 17.2}])
assert score_t in ('Negative', 'Weak'), f'Expected Negative/Weak for Tesla, got {score_t}'
print(f'Tesla score={score_t}: OK')

print()
print('All 5-fix smoke tests passed.')
