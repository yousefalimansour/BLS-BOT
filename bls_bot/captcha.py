"""Intentionally unimplemented: CAPTCHA / anti-bot challenge solving.

If the portal serves a CAPTCHA or challenge, the poller backs off with
exponential delay and alerts a human (see poller.py / bls_site.py). No
solver service (2Captcha/CapSolver/...) is integrated here by design:
defeating another site's challenges without authorization is outside this
repo's scope. RECON-CHECKLIST.md step 5 documents how to record what the
site actually serves, so the client conversation happens with facts.
"""

from __future__ import annotations


async def solve_challenge(page) -> bool:
    """Return True if the challenge was resolved. Deliberately not implemented."""
    raise NotImplementedError(
        "CAPTCHA solving is intentionally not implemented in this repo. "
        "See captcha.py module docstring and README 'Scope line'."
    )
