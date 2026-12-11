"""The report is an offline presentation of saved results; input files and metric values stay untouched."""
import json
from html.parser import HTMLParser

from quantlab.engine import report


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids = []
        self.payload = ""
        self.in_payload = False
        self.external_assets = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "script" and attrs.get("id") == "report-data":
            self.in_payload = True
        if (tag == "script" and "src" in attrs) or (tag == "link" and "href" in attrs):
            self.external_assets.append(attrs)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_payload = False

    def handle_data(self, value):
        if self.in_payload:
            self.payload += value


def saved_run(tmp_path, *, benchmark=True):
    (tmp_path / "charts").mkdir()
    (tmp_path / "run.json").write_text(json.dumps({"name": "test", "status": "completed", "statistics": {
        "Total Return": "32.00%", "Annual Return": "17.89%", "Max Drawdown": "-25.00%"}}))
    equity = {"Strategy": [["2023-12-29", 1.2], ["2024-01-02", .9], ["2024-12-31", 1.32]]}
    if benchmark:
        equity["Benchmark"] = [["2023-12-29", 1.1], ["2024-01-02", 1.0], ["2024-12-31", 1.21]]
    (tmp_path / "charts" / "Equity.json").write_text(json.dumps({"series": equity}))
    (tmp_path / "charts" / "Drawdown.json").write_text(json.dumps({"series": {
        "Strategy": [["2023-12-29", 0], ["2024-01-02", -.25], ["2024-12-31", 0]]}}))
    return equity


def test_report_keeps_saved_numbers_and_a_year_end_base(tmp_path):
    equity = saved_run(tmp_path)
    files = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    page = report.write(tmp_path).read_text()
    parsed = Page(page)
    payload = json.loads(parsed.payload)
    assert payload["charts"][0]["series"] == equity
    assert payload["year"] == "2024" and "Latest year · 2024" in page
    assert "32.00%" in page and "17.89%" in page and "-25.00%" in page
    assert all(p.read_bytes() == value for p, value in files.items())
    assert len(parsed.ids) == len(set(parsed.ids)) and not parsed.external_assets
    assert "Full-run summary" in page and "even when a chart is zoomed" in page
    assert "peak since the run began" in page and "Growth of $10,000" in page
    # 2024 is 1.32 / 1.20 - 1, not 1.32 / 0.90 - 1: include the first trading day's loss.
    annual = report._annual_returns(equity)
    assert "+10.00%" in annual and "+46.67%" not in annual


def test_report_does_not_assume_a_benchmark_or_multiple_dates(tmp_path):
    saved_run(tmp_path, benchmark=False)
    curve = {"series": {"Strategy": [["2024-01-02", 1.03], ["2024-01-03", None], ["2024-01-04", float("nan")]]}}
    (tmp_path / "charts" / "Equity.json").write_text(json.dumps(curve))
    (tmp_path / "charts" / "Drawdown.json").unlink()
    page = report.write(tmp_path).read_text()
    payload = json.loads(Page(page).payload)
    assert payload["charts"][0]["series"] == {"Strategy": [["2024-01-02", 1.03]]}
    assert "drawdown-chart" not in page and 'data-period="latest"' not in page
    assert "$10,300" in page and "+3.00%" in page


def test_labels_cannot_close_the_inline_data_script(tmp_path):
    saved_run(tmp_path)
    label = '</script><script>alert("chart label")</script>'
    (tmp_path / "charts" / "Drawdown.json").write_text(json.dumps({"series": {
        label: [["2024-01-02", 0], ["2024-01-03", -.1]]}}))
    page = report.write(tmp_path).read_text()
    parsed = Page(page)
    payload = json.loads(parsed.payload)
    assert label in payload["charts"][1]["series"]
    assert label not in page and "\\u003c/script\\u003e" in page
    assert not parsed.external_assets


def test_failed_run_and_position_snapshot_have_readable_fallbacks(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"status": "failed", "error": "Missing <model>"}))
    (tmp_path / "positions.json").write_text(json.dumps({"day": "2024-01-02", "positions": [
        {"symbol": "AAA", "quantity": 2, "price": 10, "value": 20}]}))
    page = report.write(tmp_path).read_text()
    assert "Missing &lt;model&gt;" in page and "Positions at the end (1)" in page and "AAA" in page
    assert "<script" not in page and "<svg" not in page


def test_report_exposes_cash_and_ruler_results_without_recomputing_them(tmp_path):
    saved_run(tmp_path)
    (tmp_path / "equity.csv").write_text("day,equity,holdings\n2024-01-02,1000,800\n2024-01-03,1000,1250\n")
    (tmp_path / "evaluation.json").write_text(json.dumps({"horizon": 1, "summary": {
        "main": .52, "main_t": .42, "coverage": 10.0, "passed": False}}))
    page = report.write(tmp_path).read_text()
    payload = json.loads(Page(page).payload)
    exposure = next(c for c in payload["charts"] if c["kind"] == "exposure")
    assert exposure["series"] == {"Strategy": [["2024-01-02", .8], ["2024-01-03", 1.25]]}
    assert "Did not pass" in page and "0.52" in page and "0.42" in page
    assert "percentage points" in page and "not just the chart’s latest-year view" in page
