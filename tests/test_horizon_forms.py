"""Hotfix regression: the analysis-horizon controls submitted EXACTLY as a browser submits them.

A browser sends every enabled, named field of the form that contains the clicked button (hidden or not), plus that
button's own name / value. Earlier tests built clean requests directly, so the stale date fields that the preset form
carried went unnoticed. These tests read the forms from the rendered page and serialise them by those rules."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from webapp import app as A

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
client = TestClient(A.app)
GH = {"period": P, "name": "Grasshopper Bank National Association", "state": "NY", "cert": "59113", "threshold": "350000"}
PRESETS = ("5y", "10y", "20y", "fy2000", "full")


class Forms(HTMLParser):
    """Forms of a page: fields (name, value, disabled, type) and submit buttons, in document order."""
    def __init__(self, text):
        super().__init__()
        self.forms, self.cur, self.select = [], None, None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.cur = {"attrs": a, "fields": [], "buttons": []}
            self.forms.append(self.cur)
        elif self.cur is None:
            return
        elif tag == "input" and a.get("name"):
            if a.get("type") == "submit":
                self.cur["buttons"].append(a)
            else:
                self.cur["fields"].append((a["name"], a.get("value", ""), "disabled" in a))
        elif tag == "button" and a.get("type", "submit") == "submit":
            self.cur["buttons"].append(a)
        elif tag == "select" and a.get("name"):
            self.select = [a["name"], None, "disabled" in a]
            self.cur["fields"].append(self.select)
        elif tag == "option" and self.select is not None and ("selected" in a or self.select[1] is None):
            self.select[1] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.cur = None
        elif tag == "select":
            self.select = None


def form(page, **match):
    f = [x for x in Forms(page).forms if all(x["attrs"].get(k) == v for k, v in match.items())]
    assert len(f) == 1, (match, [x["attrs"] for x in Forms(page).forms])
    return f[0]


def submit(f, button=None, set_=None):
    """The browser's GET request for form f, clicking the submit button whose value is `button`."""
    data = [(n, (set_ or {}).get(n, v)) for n, v, disabled in (tuple(x) for x in f["fields"]) if not disabled]
    if button is not None:
        b = [x for x in f["buttons"] if x.get("value") == button]
        assert len(b) == 1, (button, f["buttons"])
        if b[0].get("name"):
            data.append((b[0]["name"], b[0]["value"]))
    return client.get(f["attrs"]["action"] + "?" + urlencode(data))


def applied(r):
    return r.status_code == 200 and 'id="herr"' not in r.text


def test_every_preset_chip_works_from_a_fresh_page_and_from_each_other():
    fresh = client.get("/dashboard", params=GH).text
    for k in PRESETS:
        r = submit(form(fresh, id="hform"), k)
        assert applied(r), (k, r.text[r.text.find('id="herr"'):][:200])
        for k2 in PRESETS:                                     # preset -> preset, by clicking on the new page
            assert applied(submit(form(r.text, id="hform"), k2)), (k, k2)


def test_custom_range_and_transitions_back_to_presets_and_full_history():
    fresh = client.get("/dashboard", params=GH).text
    r = submit(form(fresh, id="hcustom"), set_={"hstart": "2019-01-01"})          # Apply in the custom form
    assert applied(r) and "loans approved 2019-01-01 to 2026-09-30" in r.text
    for k in PRESETS:                                          # custom -> every preset (stale dates never sent)
        assert applied(submit(form(r.text, id="hform"), k)), k
    back = submit(form(r.text, id="hform"), "full")
    assert applied(back) and 'value="full" class="chip on"' in back.text
    r5 = submit(form(fresh, id="hform"), "5y")
    r2 = submit(form(r5.text, id="hcustom"), set_={"hstart": "2010-01-01", "hend": "2015-12-31"})   # preset -> custom
    assert applied(r2) and "loans approved 2010-01-01 to 2015-12-31" in r2.text
    assert not applied(submit(form(fresh, id="hcustom")))      # custom without a start date: still refused (validation kept)


def test_threshold_change_keeps_the_selected_horizon():
    r5 = submit(form(client.get("/dashboard", params=GH).text, id="hform"), "10y")
    tf = [f for f in Forms(r5.text).forms if f["attrs"].get("class") == "tform" and "id" not in f["attrs"]][0]
    r = submit(tf, "1000000")                                  # the $1M threshold chip
    assert applied(r) and "Last 10 years" in r.text and "$1,000,000" in r.text


def test_save_and_excel_forms_under_a_preset_send_only_the_horizon_and_its_pin():
    r5 = submit(form(client.get("/dashboard", params=GH).text, id="hform"), "5y")
    for action in ("/analyses", "/jobs"):                     # rendered twice (header and Reports tab): check every copy
        fs = [f for f in Forms(r5.text).forms if f["attrs"].get("action") == action]
        assert fs
        for f in fs:
            names = {n for n, v, d in (tuple(x) for x in f["fields"]) if not d}
            assert {"horizon", "hpin"} <= names and not {"hstart", "hend"} & names, (action, names)


def test_compare_page_date_fields_are_disabled_unless_custom():
    for h, disabled in (("full", True), ("5y", True), ("custom", False)):
        params = [("period", P), ("horizon", h), ("l", "NY|59113|Grasshopper Bank National Association")]
        if h == "custom":
            params += [("hstart", "2019-01-01"), ("hend", "2026-09-30")]
        f = form(client.get("/compare", params=params).text, id="cmp")
        dates = [x for x in f["fields"] if x[0] in ("hstart", "hend")]
        assert dates and all(x[2] == disabled for x in dates), (h, dates)
