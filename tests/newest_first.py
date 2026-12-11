"""The approved newest-first year presentation (client requirement, 10 December 2026; MASTER_EXECUTION_PLAN §9.10) as
exact text edits to the 6e99148 baseline. The kill-switch identity tests compare against the baseline WITH these edits
and nothing else, so any other change to the rendered pages or static assets still fails them. Every edit must apply
exactly once."""
from pathlib import Path

HELPER = (
    "  // Client requirement (10 December 2026): every table lists years newest first; rows without a year (Total, Date\n"
    "  // exceptions, Pooled) keep their order after them. Display order only: calculations and payloads stay chronological.\n"
    "  const yearOf = (v) => { const m = String(v == null ? \"\" : v).match(/^(?:FY\\s?)?((?:19|20)\\d\\d)/); return m ? +m[1] : null; };\n"
    "  const newestFirst = (rows, key) => rows.filter((r) => yearOf(key(r)) !== null).sort((a, b) => yearOf(key(b)) - yearOf(key(a)))\n"
    "    .concat(rows.filter((r) => yearOf(key(r)) === null));\n")

EDITS = {
    "templates/dashboard.html": [
        ("  function table(head, rows, cls) {", HELPER + "  function table(head, rows, cls) {"),
        ("      Z.bands.map((b) => ({cells: [esc(b.label),", "      Z.bands.slice().reverse().map((b) => ({cells: [esc(b.label),"),
        ("      V.map((v) => ({cells: [yl(v.year)", "      newestFirst(V, (v) => v.year).map((v) => ({cells: [yl(v.year)"),
        ("const rows = shown.map((r) => { const s = sv[r.year] || {};",
         "const rows = newestFirst(shown, (r) => r.year).map((r) => { const s = sv[r.year] || {};"),
        (".concat(yrs.map((y) => String(yl(y))));",
         ".concat(yrs.map((y) => String(yl(y))).reverse());   // year columns newest first"),
        (".concat(extra).concat([pct(cum)]).concat(vals.slice(off).map(cell))});",
         ".concat(extra).concat([pct(cum)]).concat(vals.slice(off).map(cell).reverse())});"),
    ],
    "templates/compare.html": [
        ("  function tbl(years, cols) {\n",
         "  function tbl(years, cols) {                         "
         "// rows: years newest first (client requirement 10 December 2026; display only)\n"),
        ("      years.map((y) => `<tr><td>", "      years.slice().sort((a, b) => b - a).map((y) => `<tr><td>"),
    ],
    "static/activity.js": [
        ("m.period === y && m.loans));\n",
         "m.period === y && m.loans))\n      .slice().sort((a, b) => b - a);                      "
         "// client requirement 2026-12-10: year columns newest first (display only)\n"),
    ],
}


def apply(name, text):
    """`text` (a 6e99148 file under webapp/, e.g. 'templates/dashboard.html') with the approved edits applied."""
    for old, new in EDITS.get(name, []):
        assert text.count(old) == 1, (name, old)
        text = text.replace(old, new)
    return text


def apply_tree(root):
    """Apply the edits in place to a 6e99148 checkout (git archive) at `root`."""
    for name in EDITS:
        p = Path(root) / "webapp" / name
        p.write_text(apply(name, p.read_text()))
