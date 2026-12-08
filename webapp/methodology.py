"""Methodology status of the 8 December 2026 release: which sections are shown, with what wording.

The two switches are defined once, in webapp/settings.py (APPROVED_METHODOLOGY, ENABLE_PENDING_METHODOLOGY); this
module only reads them (at call time, so a test can set them) and holds the wording.

Client decisions received 8 December 2026 (FalconBridge):
  1. N/A and missing NAICS excluded from industry analysis and from SBA industry comparisons; industry percentages over
     classified loans                                        -> webapp/naics_exclusion.py (APPROVED_SETTINGS)
  2. cumulative loan-age methodology (Stream B) approved as is -> webapp/loan_age.py (SETTINGS, shared by bank and SBA)
  3. SBA benchmark triangles cover the lender's industries; SBA prepayment and charge-off triangles and SBA loan-age
     curves approved                                          -> webapp/benchmark_analysis.py
  4. liquidation / charge-off clarification OUTSTANDING (Q-4) -> SBA liquidation % / gross charge-off % / loss severity
     by vintage and its liquidation measure: pending switch only
  5. CRE = term > 120 months                                  -> settings.CRE_TERM_APPROVED, analysis._extend_cre
  6. Excel ordering preserved                                 -> generated workbooks unchanged

Not changed by this release (open confirmation points): the confirmed "All SBA 7(a)" industry-matched benchmark of the
Benchmark tab and Executive scorecard (and its Non-CRE / CRE groups) still includes the N/A industry, as the Excel
workbook reproduces it; saved analyses store the confirmed payload only.
"""
import os
import sys

from . import settings

APPROVED_LABEL = "Methodology confirmed by FalconBridge, 8 December 2026"
PENDING_LABEL = "Provisional — pending client confirmation"
EXPLORATORY_LABEL = "Provisional — exploratory settings, not the confirmed methodology"
OVERRIDE_ENV = ("FBX_LOAN_AGE_SETTINGS", "FBX_BENCHMARK_TRIANGLE_SETTINGS", "FBX_CRE_TERM_MONTHS", "FBX_NAICS_SETTINGS")
SAVED_NOTE = ("The N/A-NAICS exclusion, the bank CRE / Non-CRE split and the SBA benchmark triangles (methodology "
              "confirmed by FalconBridge, 8 December 2026) are shown on live dashboards; they are not yet stored in "
              "saved analyses, so this saved analysis shows its figures as saved (industry views include the N/A "
              "industry).")
BENCHMARK_NA_NOTE = ("The All SBA 7(a) industry-matched benchmark groups (All loans, Standard, Small, Non-CRE, CRE) and "
                     "the bank's portfolio totals still include the N/A industry: this is the confirmed benchmark "
                     "population that the Excel workbook reproduces. Applying the N/A exclusion to it awaits "
                     "FalconBridge's confirmation.")


def approved():
    """The approved sections are shown (live dashboards; saved pages only where derivable from frozen figures)."""
    return bool(settings.APPROVED_METHODOLOGY)


def pending():
    """The Q-4 parts are shown: pending switch on and the kill switch not used."""
    return bool(settings.APPROVED_METHODOLOGY and settings.ENABLE_PENDING_METHODOLOGY)


def env_override(name, environ=None):
    """The value of an exploratory settings override, or "" when overrides are not honoured (pending switch off)."""
    if not settings.ENABLE_PENDING_METHODOLOGY:
        return ""
    return (os.environ if environ is None else environ).get(name, "")


def label(is_approved_settings):
    return APPROVED_LABEL if is_approved_settings else EXPLORATORY_LABEL


def startup_line(environ=None):
    """One line describing the methodology state at start-up (printed once by webapp.app)."""
    env = os.environ if environ is None else environ
    set_ = [n for n in OVERRIDE_ENV if env.get(n, "").strip()]
    a = "ON" if settings.APPROVED_METHODOLOGY else "OFF (FBX_APPROVED_METHODOLOGY kill switch: confirmed outputs only)"
    p = "ON" if settings.ENABLE_PENDING_METHODOLOGY else "OFF"
    line = f"Methodology: approved sections (8 December 2026) {a}; pending Q-4 parts and settings overrides {p}"
    if set_ and not settings.ENABLE_PENDING_METHODOLOGY:
        line += f"; {', '.join(set_)} set but IGNORED (FBX_ENABLE_PENDING_METHODOLOGY is off; approved settings apply)"
    elif set_:
        line += f"; exploratory overrides in effect: {', '.join(set_)}"
    return line + "."


def validate_overrides():
    """Pending switch on: every override is checked at start-up and an invalid one stops the start-up with its reason.
    Pending switch off: nothing is read."""
    if not settings.ENABLE_PENDING_METHODOLOGY:
        return
    from . import benchmark_analysis as BA
    from . import loan_age as LA
    from . import naics_exclusion as NX
    for name, check in ((LA.SETTINGS_ENV, LA.effective_settings), (BA.ENV_VAR, BA.effective_settings),
                        ("FBX_NAICS_SETTINGS", NX.effective_settings)):
        try:
            check()
        except ValueError as e:
            raise SystemExit(f"{name} is not valid: {e}. The application was not started.") from None


def report(stream=None):
    print(startup_line(), file=stream or sys.stderr, flush=True)
