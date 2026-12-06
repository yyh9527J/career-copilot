"""公网零 Key 演示验收：部署后跑一遍，失败返回非 0。

用法：
    python scripts/check_public_demo.py
    python scripts/check_public_demo.py --base-url https://your-demo.example.com
"""

from __future__ import annotations

import argparse
import io
import sys

import pdfplumber
import requests

DEFAULT_BASE_URL = "https://career-copilot-auto-360766-7-1552142281.sh.run.tcloudbase.com"
PROFILE_FIELDS = {
    "name": "张三",
    "phone": "13800000000",
    "email": "zhang@example.com",
    "intended_role": "AI 应用开发实习生",
    "education": [
        {
            "school": "示例大学",
            "degree": "本科",
            "major": "计算机科学与技术",
            "period": "2024.09-2028.06",
        }
    ],
}


def _fail(message: str) -> None:
    print(f"FAIL  {message}")
    raise SystemExit(1)


def _ok(message: str) -> None:
    print(f"OK    {message}")


def _get(session: requests.Session, url: str, **kwargs) -> requests.Response:
    return session.get(url, timeout=kwargs.pop("timeout", 60), **kwargs)


def _post(session: requests.Session, url: str, **kwargs) -> requests.Response:
    return session.post(url, timeout=kwargs.pop("timeout", 180), **kwargs)


def check(base_url: str) -> None:
    base = base_url.rstrip("/")
    session = requests.Session()

    health = _get(session, f"{base}/health")
    if health.status_code != 200:
        _fail(f"/health -> {health.status_code}")
    health_data = health.json()
    if not health_data.get("demo_mode"):
        _fail(f"/health demo_mode != true: {health_data}")
    _ok(f"/health demo_mode=true model={health_data.get('model')}")

    search = _post(
        session,
        f"{base}/search",
        json={"description": "AI 应用开发 实习", "profile": "", "filter_city": "北京"},
    )
    if search.status_code != 200:
        _fail(f"/search -> {search.status_code}: {search.text[:200]}")
    search_data = search.json()
    search_scores = [int(match["score"]) for match in search_data.get("matches", [])]
    # demo scoring evolves with the matcher; assert shape and floor instead of exact values.
    if len(search_scores) != 3 or max(search_scores) < 77 or any(s < 60 for s in search_scores):
        _fail(f"/search scores expected 3 demo rows (top>=77, all>=60), got {search_scores}")
    _ok(f"/search scores={search_scores}")

    run = _post(
        session,
        f"{base}/run",
        json={
            "description": "AI 应用开发 实习",
            "profile": "",
            "profile_fields": PROFILE_FIELDS,
        },
    )
    if run.status_code != 200:
        _fail(f"/run -> {run.status_code}: {run.text[:300]}")
    run_data = run.json()
    if run_data.get("stage") != "done":
        _fail(f"/run stage={run_data.get('stage')}")
    scores = [int(package["match"]["score"]) for package in run_data.get("resumes", [])]
    if len(scores) != 3 or max(scores) < 77 or any(s < 60 for s in scores):
        _fail(f"/run scores expected 3 demo rows (top>=77, all>=60), got {scores}")
    _ok(f"/run scores={scores}")

    session_id = run_data["session_id"]
    pdf = _get(session, f"{base}/sessions/{session_id}/files/resume.pdf")
    if pdf.status_code != 200:
        _fail(f"PDF download -> {pdf.status_code}: {pdf.text[:200]}")
    if not pdf.content.startswith(b"%PDF"):
        _fail("PDF content-type is not a PDF")
    if len(pdf.content) < 50_000:
        _fail(f"PDF too small ({len(pdf.content)} bytes), likely missing CJK font")
    if pdf.content.count(b"/FontFile2") < 1 or pdf.content.count(b"/ToUnicode") < 1:
        _fail("PDF has no embedded font / ToUnicode")
    with pdfplumber.open(io.BytesIO(pdf.content)) as doc:
        text = doc.pages[0].extract_text() or ""
        fonts = {str(char.get("fontname")) for char in doc.pages[0].chars}
    if "张三" not in text or ("技能" not in text and "项目" not in text):
        _fail(f"PDF text is not Chinese: {text[:80]!r}")
    if not any("NotoSansSC" in font for font in fonts):
        _fail(f"PDF fonts not NotoSansSC: {fonts}")
    _ok(f"PDF {len(pdf.content)} bytes fonts={sorted(fonts)}")

    docx = _get(session, f"{base}/sessions/{session_id}/files/resume.docx")
    if docx.status_code != 200 or len(docx.content) < 10_000:
        _fail(f"DOCX download -> {docx.status_code}, {len(docx.content)} bytes")
    _ok(f"DOCX {len(docx.content)} bytes")

    metrics = _get(session, f"{base}/metrics")
    if metrics.status_code != 403:
        _fail(f"/metrics expected 403, got {metrics.status_code}")
    _ok("/metrics 403")

    settings_post = _post(session, f"{base}/settings", json={})
    if settings_post.status_code != 403:
        _fail(f"POST /settings expected 403, got {settings_post.status_code}")
    _ok("POST /settings 403")

    settings_get = _get(session, f"{base}/settings")
    if settings_get.status_code != 200:
        _fail(f"GET /settings -> {settings_get.status_code}")
    _ok("GET /settings 200")

    print("\nALL CHECKS PASSED")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = parser.parse_args()
    print(f"base_url={args.base_url.rstrip('/')}\n")
    try:
        check(args.base_url)
    except requests.RequestException as exc:
        print(f"FAIL  request error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
