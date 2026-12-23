"""Conservative literal checks (compatibility façade over Personal Agent verification contract)."""
from __future__ import annotations

from .personal_agent.verification import (
    EvidenceWindow,
    StructuredClaim,
    VerificationIssue,
    check_document_status_upgrade,
    check_literal_support,
    compact,
    extract_quotes,
    normalize,
    numbers,
    parse_structured_claims,
    quantities,
    verify_citation_windows,
    verify_structured_claims,
)

__all__ = [
    "EvidenceWindow",
    "StructuredClaim",
    "VerificationIssue",
    "check_citations",
    "check_document_status_upgrade",
    "check_literal_support",
    "compact",
    "extract_quotes",
    "normalize",
    "numbers",
    "parse_structured_claims",
    "quantities",
    "verify_citation_windows",
    "verify_structured_claims",
]


def check_citations(sections, windows: list[dict]) -> list[dict]:
    """Check against the actual cited windows before renumbering, never the whole file."""
    issues = verify_citation_windows(sections, windows, check_doc_status=True)
    return [issue.to_dict() for issue in issues]
