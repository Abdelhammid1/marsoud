"""MARSOUD-DEFAULT-LAST-COMPANY-01 (Abdelhamid 2026-12-19).

Per-user company preference: a chosen «شركة افتراضية»
(``users.default_company_id``) plus the last company the user
actually opened (``users.last_company_id``), stored on the server
so web and mobile stay in sync and both survive logout/login.

Entry-company order (login, session restore, API requests without
an explicit company):

    1. last company   — if still an active member of it
    2. default company — if still an active member of it
    3. first company

«Active member» = a ``user_companies`` row exists, the company is
not SUSPENDED and not soft-deleted. A stored value that no longer
qualifies is cleared (self-healing) instead of ever opening a
company the user left or that was suspended.

Every switch (web or mobile) calls :func:`record_last_company`
immediately; setting the default goes through
:func:`set_default_company`. Both validate membership, so a user
can only ever point at their own companies — no cross-user leak
is possible because the columns live on the user row itself.
"""
from app import db


def is_eligible(company):
    """A company the user may actually open right now."""
    return (
        company is not None
        and (getattr(company, "status", None) or "ACTIVE") != "SUSPENDED"
        and getattr(company, "deleted_at", None) is None
    )


def eligible_companies(user, companies=None):
    """The user's openable companies, in membership order."""
    pool = list(user.companies) if companies is None else list(companies)
    return [c for c in pool if is_eligible(c)]


def _clean_stale(user, eligible_ids):
    """Clear stored ids that no longer qualify. Returns True if
    anything changed (caller decides whether to commit)."""
    changed = False
    for attr in ("last_company_id", "default_company_id"):
        value = getattr(user, attr, None)
        if value is not None and value not in eligible_ids:
            setattr(user, attr, None)
            changed = True
    return changed


def resolve_entry_company(user, companies=None, commit=True):
    """The company to open on entry, per the order above.

    Cleans stale stored values as a side effect. Returns the
    Company or None when the user has no openable company.
    """
    eligible = eligible_companies(user, companies)
    eligible_ids = {c.id for c in eligible}
    if _clean_stale(user, eligible_ids) and commit:
        db.session.commit()
    by_id = {c.id: c for c in eligible}
    for candidate in (getattr(user, "last_company_id", None),
                      getattr(user, "default_company_id", None)):
        if candidate in by_id:
            return by_id[candidate]
    return eligible[0] if eligible else None


def record_last_company(user, company_id, companies=None, commit=True):
    """Remember ``company_id`` as the last opened company.

    Returns True when stored; False (nothing written) when the
    company is not one of the user's openable companies.
    """
    eligible_ids = {c.id for c in eligible_companies(user, companies)}
    if company_id not in eligible_ids:
        return False
    if getattr(user, "last_company_id", None) != company_id:
        user.last_company_id = company_id
        if commit:
            db.session.commit()
    return True


def set_default_company(user, company_id, companies=None, commit=True):
    """Set (or clear, with ``company_id=None``) the user's default.

    Returns True when applied; False (nothing written) when the
    company is not one of the user's openable companies.
    """
    if company_id is not None:
        eligible_ids = {c.id for c in eligible_companies(user, companies)}
        if company_id not in eligible_ids:
            return False
    if getattr(user, "default_company_id", None) != company_id:
        user.default_company_id = company_id
        if commit:
            db.session.commit()
    return True


def preference_payload(user, companies=None):
    """JSON-ready preference block shared by login / me / the
    preference endpoints.

    ``default_company_id`` keeps its historical API meaning —
    «the company to open on» (= entry company) — so already
    shipped mobile builds keep opening on the right company.
    The user-chosen default is ``preferred_default_company_id``.
    """
    entry = resolve_entry_company(user, companies)
    entry_id = entry.id if entry else None
    return {
        "preferred_default_company_id": getattr(
            user, "default_company_id", None),
        "last_company_id": getattr(user, "last_company_id", None),
        "entry_company_id": entry_id,
        "default_company_id": entry_id,
    }
