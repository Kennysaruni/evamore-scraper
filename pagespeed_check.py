#!/usr/bin/env python3
"""
pagespeed_check.py: runs local Lighthouse (mobile performance, SEO, best-practices)
audits on a leads CSV, checks WAF-blocked SMBs in real headless Chrome, and filters
out well-functioning sites so only high-intent prospects remain.

Setup (once)
  npm install -g lighthouse   (requires Node.js and Google Chrome)

Run
  python pagespeed_check.py leads.csv --out leads_with_speed.csv
"""
import argparse, csv, glob, json, os, re, shutil, subprocess, sys, time
from datetime import date
from urllib.parse import quote, urlparse
from bs4 import BeautifulSoup

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from scraper import (
    COPYRIGHT_RE,
    EMAIL_RE,
    NO_SOLICIT,
    classify_contact_type,
    extract_emails_from_text,
    is_disqualified_url,
    is_valid_email,
    normalize_email,
)

DEFAULT_CHROME = "/home/kenny/.cache/puppeteer/chrome/linux-158.0.8127.36/chrome-linux64/chrome"
NO_SITE_CATEGORIES = {"No Website", "Social-Only"}
PASS_THROUGH_CATEGORIES = {"No Website", "Social-Only", "Broken-Parked"}
HIGH_SEVERITY_HINTS = (
    "not served over https",
    "'not secure' warning",
    "no mobile viewport",
    "isn't formatted for phones",
    "outdated copyright",
    "copyright and dated look",
    "free/starter builder",
    "free builder web address",
    "very thin or legacy html",
    "looks bare or broken",
    "parked or under construction",
    "parked or under-construction",
    "isn't connected to a live website",
)
IMPORTANT_AUDITS = (
    "is-on-https",
    "viewport",
    "document-title",
    "meta-description",
    "uses-optimized-images",
    "render-blocking-resources",
    "errors-in-console",
    "tap-targets",
    "font-size",
)


def cleanup_temp_dirs():
    for tmp_dir in glob.glob("C:\\Users\\*"):
        shutil.rmtree(tmp_dir, ignore_errors=True)


def dump_dom_extract(url):
    """Render a WAF-blocked URL in real headless Chrome to extract email, consent, and basic HTML gaps."""
    chrome_bin = os.environ.get("CHROME_PATH") or shutil.which("google-chrome") or shutil.which("chromium") or DEFAULT_CHROME
    if not os.path.exists(chrome_bin):
        return {"email": "", "consent": "", "gaps": [], "ok": False}

    cmd = [
        chrome_bin,
        "--headless",
        "--no-sandbox",
        "--disable-gpu",
        "--dump-dom",
        "--virtual-time-budget=5000",
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError):
        return {"email": "", "consent": "", "gaps": [], "ok": False}
    finally:
        cleanup_temp_dirs()

    if proc.returncode != 0 or not proc.stdout.strip():
        return {"email": "", "consent": "", "gaps": [], "ok": False}

    soup = BeautifulSoup(proc.stdout, "html.parser")
    text = soup.get_text(" ", strip=True)
    if NO_SOLICIT.search(text):
        return {"email": "", "consent": "No", "gaps": [], "ok": True}

    email = ""
    for a in soup.select('a[href^="mailto:"]'):
        m = EMAIL_RE.search(a["href"].replace("mailto:", "", 1))
        if m:
            em = normalize_email(m.group(0))
            if is_valid_email(em):
                email = em
                break
    if not email:
        extracted = extract_emails_from_text(text)
        if extracted:
            email = extracted[0]

    gaps = []
    if not url.lower().startswith("https"):
        gaps.append("Your site opens with a browser 'Not Secure' warning, which makes homeowners hesitate before calling or requesting a quote")
    if not soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)}):
        gaps.append("Your website isn't formatted for phones, forcing mobile visitors to pinch and zoom just to read your services or call you")
    years = [int(y) for y in COPYRIGHT_RE.findall(text)]
    if years and max(years) <= date.today().year - 4:
        gaps.append(
            f"Your website still shows a {max(years)} copyright and dated look, which can make homeowners wonder if the business is still active"
        )

    return {"email": email, "consent": "Unverified", "gaps": gaps, "ok": True}


def check(url):
    lh_bin = shutil.which("lighthouse")
    if not lh_bin:
        sys.exit("Lighthouse CLI not found. Install it with: npm install -g lighthouse")

    cmd = [
        lh_bin,
        url,
        "--output=json",
        "--output-path=stdout",
        "--only-categories=performance,seo,best-practices",
        "--form-factor=mobile",
        "--throttling-method=simulate",
        "--chrome-flags=--headless --no-sandbox --disable-gpu",
        "--quiet",
    ]

    err = "Unknown error"
    for _ in range(2):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode == 0 and proc.stdout.strip():
                lh = json.loads(proc.stdout)
                a = lh.get("audits", {})
                cats = lh.get("categories", {})
                perf = cats.get("performance", {}).get("score")
                seo = cats.get("seo", {}).get("score")
                bp = cats.get("best-practices", {}).get("score")
                lcp_audit = a.get("largest-contentful-paint", {})
                top_issues = []
                for audit_id in IMPORTANT_AUDITS:
                    item = a.get(audit_id, {})
                    sc = item.get("score")
                    if sc is not None and sc < 0.9 and item.get("title"):
                        val = item.get("displayValue")
                        top_issues.append(f"{item['title']} ({val})" if val else item["title"])
                        if len(top_issues) >= 2:
                            break
                return {
                    "score": None if perf is None else round(perf * 100),
                    "seo": None if seo is None else round(seo * 100),
                    "best_practices": None if bp is None else round(bp * 100),
                    "fcp": a.get("first-contentful-paint", {}).get("displayValue", ""),
                    "lcp": lcp_audit.get("displayValue", ""),
                    "lcp_ms": lcp_audit.get("numericValue") or 0,
                    "tbt": a.get("total-blocking-time", {}).get("displayValue", ""),
                    "top_issues": top_issues,
                }, ""
            err = f"Exit {proc.returncode}"
        except subprocess.TimeoutExpired:
            err = "Timeout"
        except Exception as e:
            err = type(e).__name__
        finally:
            cleanup_temp_dirs()
        time.sleep(2)
    return None, err


def has_high_severity_gap(row):
    blob = f"{row.get('Gap observed', '')} {row.get('All Gaps', '')}".lower()
    return any(h in blob for h in HIGH_SEVERITY_HINTS)


def build_observation(res):
    parts = []
    if res["score"] is not None and res["score"] < 60:
        lcp_part = f" (LCP {res['lcp']})" if res["lcp"] else ""
        parts.append(f"Mobile Lighthouse scores {res['score']}/100 performance{lcp_part}")
    if res["seo"] is not None and res["seo"] < 80:
        parts.append(f"SEO {res['seo']}/100")
    if res["best_practices"] is not None and res["best_practices"] < 80:
        parts.append(f"Best Practices {res['best_practices']}/100")
    if res["top_issues"]:
        parts.append("issues: " + "; ".join(res["top_issues"]))
    return ", ".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv_in")
    ap.add_argument("--out", default="leads_with_speed.csv")
    ap.add_argument("--include-no-email", action="store_true", help="keep live/broken site leads even if no email is present")
    ap.add_argument("--include-warm", action="store_true", help="keep Warm (borderline speed/SEO) leads")
    ap.add_argument("--keep-all", action="store_true", help="keep healthy sites, franchises, and consent-No rows")
    a = ap.parse_args()

    with open(a.csv_in, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        sys.exit("Input CSV is empty.")

    existing = {}
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                key = ((row.get("Business") or "").strip(), (row.get("Website") or "").strip())
                if key[1] and row.get("Speed checked on"):
                    existing[key] = row

    new_cols = [
        "Mobile speed score (0-100)",
        "SEO score (0-100)",
        "Best practices score (0-100)",
        "FCP",
        "LCP",
        "Speed / UX observation",
        "Speed report link",
        "Speed checked on",
    ]
    base_fields = list(rows[0].keys())
    for extra in ("Contact Type", "Lead Category", "Priority Tier", "All Gaps"):
        if extra not in base_fields:
            base_fields.append(extra)
    fields = base_fields + [c for c in new_cols if c not in base_fields]

    counts = {
        "kept_hot": 0, "kept_warm": 0, "dropped_healthy": 0,
        "dropped_no_email": 0, "dropped_consent": 0, "dropped_franchise": 0, "dropped_dup": 0,
    }
    seen_emails = set()

    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        f.flush()

        for i, r in enumerate(rows, 1):
            for c in fields:
                r.setdefault(c, "")

            consent = (r.get("Consent OK? (Yes/No/Unverified)") or "").strip()
            if consent == "No" and not a.keep_all:
                counts["dropped_consent"] += 1
                continue

            url = (r.get("Website") or "").strip()
            if url and not a.keep_all and is_disqualified_url(url):
                counts["dropped_franchise"] += 1
                continue

            cat = (r.get("Lead Category") or "").strip()
            raw_email = r.get("Email") or ""
            cleaned_email = normalize_email(raw_email)
            if cleaned_email and is_valid_email(cleaned_email):
                email = cleaned_email
                r["Email"] = email
                if not r.get("Contact Type"):
                    r["Contact Type"] = classify_contact_type(email)
            else:
                email = ""
                r["Email"] = ""
                r["Contact Type"] = ""
                if raw_email.strip():
                    r["Email source URL"] = ""

            key = ((r.get("Business") or "").strip(), url)

            if cat in NO_SITE_CATEGORIES or not url:
                if email:
                    if email in seen_emails:
                        counts["dropped_dup"] += 1
                        continue
                    seen_emails.add(email)
                if not r.get("Priority Tier"):
                    r["Priority Tier"] = "Hot"
                counts["kept_hot" if r["Priority Tier"] == "Hot" else "kept_warm"] += 1
                w.writerow(r)
                f.flush()
                continue

            if cat in PASS_THROUGH_CATEGORIES:
                if not email and not a.include_no_email:
                    counts["dropped_no_email"] += 1
                    continue
                if email:
                    if email in seen_emails:
                        counts["dropped_dup"] += 1
                        continue
                    seen_emails.add(email)
                if not r.get("Priority Tier"):
                    r["Priority Tier"] = "Hot"
                counts["kept_hot" if r["Priority Tier"] == "Hot" else "kept_warm"] += 1
                w.writerow(r)
                f.flush()
                continue

            if cat == "WAF-Blocked (Check in Chrome)":
                print(f"[{i}/{len(rows)}] Chrome DOM check (WAF): {r.get('Business', '')} -> {url}")
                dom_res = dump_dom_extract(url)
                if dom_res["consent"] == "No":
                    if not a.keep_all:
                        counts["dropped_consent"] += 1
                        continue
                    r["Consent OK? (Yes/No/Unverified)"] = "No"
                if not email and dom_res["email"]:
                    email = dom_res["email"]
                    r["Email"] = email
                    r["Contact Type"] = classify_contact_type(email)
                    r["Email source URL"] = url
                if dom_res["gaps"]:
                    existing_gaps = [
                        g for g in (r.get("All Gaps") or "").split("; ")
                        if g and "WAF-blocked" not in g and "blocked automated check" not in g
                    ]
                    merged = existing_gaps + [g for g in dom_res["gaps"] if g not in existing_gaps]
                    r["All Gaps"] = "; ".join(merged)
                    r["Gap observed"] = merged[0]
                    r["Lead Category"] = "Redesign Needed"
                elif dom_res["ok"]:
                    r["Lead Category"] = "Check Speed/UX"

            if not email and not a.include_no_email:
                counts["dropped_no_email"] += 1
                print(f"[{i}/{len(rows)}] {r.get('Business', '')}: skipped (no valid email)")
                continue

            if email and email in seen_emails:
                counts["dropped_dup"] += 1
                print(f"[{i}/{len(rows)}] {r.get('Business', '')}: skipped (duplicate email)")
                continue

            if key in existing:
                row_out = existing[key]
                for c in fields:
                    row_out.setdefault(c, "")
                tier = (row_out.get("Priority Tier") or "Warm").strip()
                if tier != "Hot" and not a.include_warm and not a.keep_all:
                    counts["dropped_healthy"] += 1
                    continue
                if email:
                    seen_emails.add(email)
                counts["kept_hot" if tier == "Hot" else "kept_warm"] += 1
                w.writerow(row_out)
                f.flush()
                continue

            print(f"[{i}/{len(rows)}] {r.get('Business', '')}: {url}")
            res, err = check(url)

            if not res or res["score"] is None:
                r["Speed / UX observation"] = f"Could not test in Lighthouse ({err})"
                high_html = has_high_severity_gap(r)
                if not high_html and not a.include_warm and not a.keep_all:
                    counts["dropped_healthy"] += 1
                    print(f"  - dropped unverified/no-HTML-issue site ({err})")
                    continue
                r["Priority Tier"] = "Hot" if high_html else "Warm"
                if email:
                    seen_emails.add(email)
                counts["kept_hot" if r["Priority Tier"] == "Hot" else "kept_warm"] += 1
                w.writerow(r)
                f.flush()
                continue

            perf, seo, bp = res["score"], res["seo"], res["best_practices"]
            r["Mobile speed score (0-100)"] = perf
            r["SEO score (0-100)"] = "" if seo is None else seo
            r["Best practices score (0-100)"] = "" if bp is None else bp
            r["FCP"], r["LCP"] = res["fcp"], res["lcp"]
            r["Speed report link"] = f"https://pagespeed.web.dev/analysis?url={quote(url, safe='')}&form_factor=mobile"
            r["Speed checked on"] = date.today().isoformat()
            r["Speed / UX observation"] = build_observation(res)

            high_html = has_high_severity_gap(r)
            slow_mobile = perf < 45 and res["lcp_ms"] >= 5000
            is_hot = high_html or slow_mobile
            is_warm = (
                perf < 60
                or (seo is not None and seo < 80)
                or (bp is not None and bp < 80)
            )

            if not is_hot and (not is_warm or not a.include_warm) and not a.keep_all:
                counts["dropped_healthy"] += 1
                print(f"  - dropped site without urgent problem (Perf {perf}, LCP {res['lcp']}, SEO {seo}, BP {bp})")
                continue

            if is_hot:
                r["Priority Tier"] = "Hot"
                r["Lead Category"] = "Redesign Needed"
                if not high_html and slow_mobile:
                    secs = max(1, round(res["lcp_ms"] / 1000))
                    r["Gap observed"] = (
                        f"Your website takes about {secs} seconds to load on a phone, "
                        "so impatient homeowners back out and call the next roofer on Google"
                    )
                counts["kept_hot"] += 1
            else:
                r["Priority Tier"] = "Warm"
                if not r.get("Lead Category"):
                    r["Lead Category"] = "Check Speed/UX"
                counts["kept_warm"] += 1

            if email:
                seen_emails.add(email)
            w.writerow(r)
            f.flush()

    kept_total = counts["kept_hot"] + counts["kept_warm"]
    print(
        f"\nSaved {kept_total} leads to {a.out} "
        f"(Hot: {counts['kept_hot']}, Warm: {counts['kept_warm']}). "
        f"Dropped -> non-urgent/healthy: {counts['dropped_healthy']}, "
        f"franchise: {counts['dropped_franchise']}, dup email: {counts['dropped_dup']}, "
        f"no email: {counts['dropped_no_email']}, consent No: {counts['dropped_consent']}."
    )


if __name__ == "__main__":
    main()
