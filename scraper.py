#!/usr/bin/env python3
"""
Evamore Studio lead finder — Serper.dev Edition (Email-First SMB Qualification).

What it does
  1. Finds local businesses via Serper.dev's Google Maps API.
  2. Filters for SMBs likely to need a website and reply (default 5-150 reviews, 4.0+ rating, no franchises/UTM portals).
  3. Identifies No Website / Social-Only / Broken-Parked sites and searches public snippets for an email.
  4. Visits live sites politely with browser headers, passing WAF-blocked SMBs to Chrome/Lighthouse.
  5. Audits genuine redesign triggers and drops healthy, fast-loading sites by default.
  6. Saves qualified leads (email-only by default) with Phone, Lead Category, Priority Tier, and Score.
"""
import argparse, csv, os, re, sys, time
from datetime import date
from urllib.parse import unquote, urljoin, urlparse
import requests
from bs4 import BeautifulSoup

API = "https://google.serper.dev/maps"
SEARCH_API = "https://google.serper.dev/search"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
NO_SOLICIT = re.compile(
    r"no[\s-]*solicit|unsolicited|do not (?:email|contact)|no (?:spam|sales (?:calls|emails))|not accept(?:ing)? (?:solicit|sales)",
    re.I,
)
BAD_EMAIL_EXTS = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".css", ".js", ".woff", ".woff2", ".ttf", ".pdf", ".avif",
)
BAD_EMAIL_PARTS = (
    "example.", "domain.com", "email.com", "yourname", "yoursite", "company.com",
    "sentry.io", "sentry", "wixpress.com", "wixpress", "godaddy.com", "squarespace.com",
    "schema.org", "w3.org", "googleapis.com", "gstatic.com", "cloudflare.com",
    "wordpress.org", "gravatar.com", "facebook.com", "instagram.com", "twitter.com",
    "yelp.com", "google.com", "mysite.com", "placeholder", "noreply", "no-reply",
    "donotreply", "mailer-daemon", "postmaster@",
)
AGGREGATOR_EMAIL_DOMAINS = {
    "searchroofing.com", "chamberofcommerce.com", "expertise.com", "homeadvisor.com",
    "angi.com", "angieslist.com", "thumbtack.com", "yelp.com", "houzz.com",
    "bbb.org", "porch.com", "networx.com", "bark.com", "buildzoom.com",
    "manta.com", "mapquest.com", "yellowpages.com", "superpages.com",
    "nextdoor.com", "trustindex.io", "floridarooferhub.com",
}
SOCIAL_DOMAINS = {
    "facebook.com", "fb.com", "instagram.com", "yelp.com", "angi.com", "angieslist.com",
    "linktr.ee", "nextdoor.com", "business.site", "homeadvisor.com", "thumbtack.com",
    "bbb.org", "yellowpages.com", "homestars.com", "bark.com", "tiktok.com",
    "youtube.com", "linkedin.com", "x.com", "twitter.com", "google.com",
}
FRANCHISE_DOMAINS = {
    "mightydogroofing.com", "honestaberoofing.com", "honestabe.com", "roofmaxx.com",
    "eriehome.com", "leafguard.com", "leaffilter.com", "powerhrg.com", "mrroof.com",
    "bonedry.com", "bone-dry.com", "klausroofing.com", "klausroofingsystems.com",
    "bestchoiceroofing.com", "roofingannex.com", "roofdoctors.com", "centimark.com",
    "tectaamerica.com", "nationsroof.com", "bakerroofing.com", "stormguardrc.com",
    "roofsimple.com", "roofclaim.com", "1800hansons.com", "fhia.com",
    "fhiaremodeling.com", "westshorehome.com", "dabella.us", "longhome.com",
    "aspenexterior.com", "legacyusa.com",
    "davey.com", "bartlett.com", "savatree.com", "monstertreeservice.com",
    "monster-tree.com", "trugreen.com", "roto-rooter.com", "rotorooter.com",
    "mrrooter.com", "windriverenvironmental.com", "superiorfenceandrail.com",
    "fencebuilders.com", "angieslist.com", "homeadvisor.com", "thumbtack.com",
}
DISQUALIFY_URL_SUBSTRS = ("/location/", "/locations/", "/franchise", "utm_source=", "y_source=")
FREE_BUILDER_SUBDOMAINS = (
    "wixsite.com", "weebly.com", "godaddysites.com", "squarespace.com",
    "wordpress.com", "blogspot.com", "site123.me", "jimdofree.com",
    "yolasite.com", "webnode.com",
)
FORM_IFRAME_HINTS = (
    "jotform", "hubspot", "hsforms", "typeform", "wufoo", "gravity",
    "leadconnector", "gohighlevel", "calendly", "jobber", "housecallpro",
    "servicetitan", "podium", "tally.so", "cognitoforms", "docs.google.com/forms",
)
PARKED_RE = re.compile(
    r"domain is for sale|buy this domain|sedoparking|parked free|domain has expired|"
    r"account suspended|cgi-sys/suspendedpage|godaddy.*parked|hugedomains|dan\.com",
    re.I,
)
DISCONNECTED_RE = re.compile(
    r"looks like this domain isn['’]t connected|domain isn['’]t connected to a website|"
    r"this website has expired|website expired|no site exists at this address|"
    r"sorry, this shop is currently unavailable|future home of something quite cool|"
    r"this site is currently unavailable|there isn['’]t a github pages site here|"
    r"deployment_not_found|error\.wix\.com",
    re.I,
)
PARKED_REDIRECT_DOMAINS = (
    "error.wix.com",
    "parkingcrew.net",
    "sedoparking.com",
    "hugedomains.com",
    "dan.com",
    "afternic.com",
)
FB_EXCLUDE_PARTS = ("/sharer", "/share", "/login", "/help", "/policies", "/plugins", "/tr?", "/tr/", "/groups/")
GLUED_EMAIL_RE = re.compile(
    r"^email((?:info|sales|contact|office|admin|support|hello|service|services|estimates|estimate|quotes|quote)@.+)$",
    re.I,
)
GENERIC_BIZ_WORDS = {
    "roofing", "roof", "roofs", "roofers", "roofer", "contractor", "contractors",
    "company", "inc", "llc", "corp", "services", "service", "repair", "repairs",
    "construction", "solar", "exteriors", "exterior", "florida", "fl", "the", "and",
    "sons", "son", "of", "co", "home", "homes", "local", "pro", "best", "all", "usa",
    "tree", "trees", "removal", "concrete", "paver", "pavers", "sealing", "fence",
    "fencing", "septic", "plumbing", "landscaping", "lawn", "care", "outdoor",
    "solutions", "group", "enterprises", "brothers", "bros", "family", "quality",
    "premier", "elite", "custom", "express", "affordable", "certified", "master",
    "masters", "plus", "pros",
}
CA_PROVINCES = {"ON", "BC", "AB", "QC", "MB", "SK", "NS", "NB", "NL", "PE", "NT", "YT", "NU"}
US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV",
    "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN",
    "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}
WAF_RE = re.compile(
    r"just a moment\.\.\.|cf-browser-verification|attention required!\s*\|\s*cloudflare|"
    r"enable javascript and cookies to continue|sucuri website firewall|incapsula incident",
    re.I,
)
PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com",
    "icloud.com", "live.com", "me.com", "msn.com", "comcast.net", "verizon.net", "att.net",
}
GENERIC_LOCAL_PARTS = {
    "info", "sales", "support", "admin", "office", "contact", "hello", "service",
    "services", "estimates", "estimate", "quotes", "quote", "billing", "help",
    "team", "inquiries", "reception", "frontdesk", "general", "marketing",
    "careers", "jobs", "hr", "mail",
}
CONTACT_PATHS = ["/contact", "/contact-us", "/contact-us/", "/contact/"]
CONTACT_LINK_RE = re.compile(r"contact|about|estimate|quote|reach", re.I)
COPYRIGHT_RE = re.compile(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(20\d{2})", re.I)


def normalize_email(raw):
    """URL-decode, strip whitespace/brackets, lowercase, and fix glued 'Email' prefixes."""
    e = unquote(raw or "").strip().strip("<>.,;:").strip().lower()
    if not e:
        return ""
    glued = GLUED_EMAIL_RE.match(e)
    if glued:
        e = glued.group(1).lower()
    return e


def is_valid_email(email):
    """Filter out asset filenames, aggregator/platform junk domains, and malformed addresses."""
    e = normalize_email(email)
    if not e or "@" not in e or e.count("@") != 1:
        return False
    if any(c.isspace() for c in e):
        return False
    if any(e.endswith(ext) for ext in BAD_EMAIL_EXTS):
        return False
    if any(bad in e for bad in BAD_EMAIL_PARTS):
        return False
    local, dom = e.split("@", 1)
    if not local or not dom or "." not in dom:
        return False
    if local[0] in ".-_" or local[-1] in ".-_" or dom[0] in ".-" or dom[-1] in ".-":
        return False
    if any(dom == agg or dom.endswith("." + agg) for agg in AGGREGATOR_EMAIL_DOMAINS):
        return False
    tld = dom.rsplit(".", 1)[-1]
    if not tld.isalpha() or not (2 <= len(tld) <= 10):
        return False
    return True


def classify_contact_type(email):
    """Distinguish likely owner/direct inboxes from generic role inboxes."""
    e = normalize_email(email)
    if not e or "@" not in e:
        return ""
    local, dom = e.split("@", 1)
    if dom in PERSONAL_EMAIL_DOMAINS or local not in GENERIC_LOCAL_PARTS:
        return "Direct/Owner"
    return "Generic"


def extract_emails_from_text(text):
    """Extract valid, URL-decoded emails from text."""
    found = []
    decoded = unquote(text or "")
    for m in EMAIL_RE.finditer(decoded):
        em = normalize_email(m.group(0))
        if is_valid_email(em) and em not in found:
            found.append(em)
    return found


def is_facebook_page(url):
    """Return True if url points to a Facebook business page rather than a share/login widget."""
    low = (url or "").strip().lower()
    if not low:
        return False
    dom = urlparse(low).netloc.replace("www.", "").split(":")[0]
    if dom not in {"facebook.com", "fb.com", "m.facebook.com"}:
        return False
    return not any(part in low for part in FB_EXCLUDE_PARTS)


def find_facebook_url(html_pages):
    """Return the first business Facebook page link found across fetched HTML pages."""
    for _, soup in html_pages:
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if is_facebook_page(href):
                return href
    return ""


def normalize_phone(phone):
    """Strip non-digits and leading North American country code '1' for deduplication."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 7 else ""


def parse_city_region_gl(city_str, default_region, default_gl):
    """Detect inline US state / CA province suffixes like 'Lakeland FL' or 'Barrie ON'."""
    city = (city_str or "").strip()
    parts = city.rsplit(None, 1)
    if len(parts) == 2:
        code = parts[1].strip(",").upper()
        if code in CA_PROVINCES:
            return city, "", "ca"
        if code in US_STATES:
            return city, "", "us"
    return city, default_region, default_gl


def is_social_only(url):
    """Return True if the Google Maps website points to a social or directory profile."""
    dom = urlparse(url).netloc.lower().replace("www.", "").split(":")[0]
    if not dom:
        return False
    return any(dom == s or dom.endswith("." + s) for s in SOCIAL_DOMAINS)


def is_disqualified_url(url):
    """Return True for national franchise domains, multi-location portals, or tracked directory links."""
    low = (url or "").lower()
    dom = urlparse(low).netloc.replace("www.", "").split(":")[0]
    if dom and any(dom == f or dom.endswith("." + f) for f in FRANCHISE_DOMAINS):
        return True
    return any(sub in low for sub in DISQUALIFY_URL_SUBSTRS)


def search_places(key, query, limit, gl="us"):
    out, page, ll = [], 1, None
    while len(out) < limit:
        body = {"q": query, "gl": gl, "page": page}
        if ll:
            body["ll"] = ll
        r = requests.post(
            API,
            json=body,
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            timeout=30,
        )
        if r.status_code != 200:
            sys.exit(f"Serper API error {r.status_code}: {r.text[:300]}")
        data = r.json()
        places = data.get("places", [])
        if not places:
            break
        if not ll:
            ll = data.get("ll") or (
                f"@{places[0]['latitude']},{places[0]['longitude']},13z"
                if "latitude" in places[0] and "longitude" in places[0]
                else None
            )
        out.extend(places)
        if not ll:
            break
        page += 1
        time.sleep(1.0)
    return out[:limit]


def search_public_email(key, name, city, gl="us", domain=""):
    """Query Serper organic snippets for a publicly listed email and Facebook page."""
    q = f'"{name}" "{city}" facebook OR email OR "@gmail.com"'
    city_words = set(re.findall(r"[a-z0-9]+", (city or "").lower()))
    dist_tokens = [
        w for w in re.findall(r"[a-z0-9]+", (name or "").lower())
        if len(w) >= 3 and w not in GENERIC_BIZ_WORDS and w not in city_words
    ]
    try:
        r = requests.post(
            SEARCH_API,
            json={"q": q, "gl": gl, "num": 5},
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            timeout=20,
        )
        time.sleep(0.5)
        if r.status_code != 200:
            return "", "", ""
        candidates = []
        fb_url = ""
        for item in r.json().get("organic", []):
            link = item.get("link", "")
            if not fb_url and is_facebook_page(link):
                fb_url = link
            if "facebook.com/groups/" in link.lower():
                continue
            blob = f"{item.get('title', '')} {item.get('snippet', '')}"
            if NO_SOLICIT.search(blob):
                continue
            haystack = f"{blob} {link}".lower()
            for em in extract_emails_from_text(blob):
                matches_domain = bool(domain and em.endswith("@" + domain))
                matches_biz = not dist_tokens or any(tok in haystack for tok in dist_tokens)
                if matches_domain or matches_biz:
                    candidates.append((em, link))
        if not candidates:
            return "", "", fb_url
        if domain:
            for em, link in candidates:
                if em.endswith("@" + domain):
                    return em, link, fb_url
        for em, link in candidates:
            if classify_contact_type(em) == "Direct/Owner":
                return em, link, fb_url
        em, link = candidates[0]
        return em, link, fb_url
    except requests.RequestException:
        return "", "", ""


def fetch(url):
    """Fetch a URL with realistic browser headers. Returns (resp, status, elapsed_sec)."""
    t0 = time.time()
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, allow_redirects=True)
        dt = time.time() - t0
    except requests.exceptions.SSLError:
        return None, "ssl_error", time.time() - t0
    except requests.RequestException:
        return None, "unreachable", time.time() - t0

    final_dom = urlparse(r.url).netloc.lower().split(":")[0]
    if any(final_dom == d or final_dom.endswith("." + d) for d in PARKED_REDIRECT_DOMAINS):
        return None, "disconnected_domain", dt
    if r.status_code in (403, 429) or (r.status_code == 503 and WAF_RE.search(r.text[:4000])):
        return None, "waf", dt
    ctype = r.headers.get("content-type", "").lower()
    if r.status_code in (404, 410, 500, 502, 503) and "text/html" in ctype:
        if DISCONNECTED_RE.search(r.text[:8000]):
            return None, "disconnected_domain", dt
    if r.status_code == 200 and "text/html" in ctype:
        if WAF_RE.search(r.text[:4000]):
            return None, "waf", dt
        return r, "ok", dt
    if r.status_code >= 400:
        return None, f"http_{r.status_code}", dt
    return None, "non_html", dt


def discover_contact_urls(home_url, home_soup):
    """Discover up to 2 internal contact/about/estimate links, falling back to CONTACT_PATHS."""
    home_dom = urlparse(home_url).netloc.lower().replace("www.", "")
    home_norm = home_url.rstrip("/")
    found, seen = [], {home_norm}
    for a in home_soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(home_url, href).split("#")[0]
        full_norm = full.rstrip("/")
        dom = urlparse(full).netloc.lower().replace("www.", "")
        if dom != home_dom or full_norm in seen:
            continue
        label = f"{href} {a.get_text(' ', strip=True)}"
        if CONTACT_LINK_RE.search(label):
            seen.add(full_norm)
            found.append(full)
            if len(found) >= 2:
                return found
    for path in CONTACT_PATHS:
        full = urljoin(home_url, path)
        if full.rstrip("/") not in seen:
            seen.add(full.rstrip("/"))
            found.append(full)
            if len(found) >= 2:
                break
    return found


def find_email(html_pages):
    """html_pages: list of (url, soup). Prefer mailto links; return (email, source_url)."""
    for url, soup in html_pages:
        for a in soup.select('a[href^="mailto:"]'):
            raw = unquote(a["href"].replace("mailto:", "", 1))
            m = EMAIL_RE.search(raw)
            if m:
                em = normalize_email(m.group(0))
                if is_valid_email(em):
                    return em, url
    for url, soup in html_pages:
        for em in extract_emails_from_text(soup.get_text(" ")):
            return em, url
    return "", ""


def check_parked_or_disconnected(home_resp, home_soup):
    """Return plain-English gap message if homepage is disconnected or parked."""
    dom = urlparse(home_resp.url).netloc.lower().replace("www.", "").split(":")[0]
    if any(dom == d or dom.endswith("." + d) for d in PARKED_REDIRECT_DOMAINS):
        return "Your domain isn't connected to a live website yet, so homeowners clicking from Google hit an error page and call a competitor"
    if DISCONNECTED_RE.search(home_resp.text[:12000]):
        return "Your domain isn't connected to a live website yet, so homeowners clicking from Google hit an error page and call a competitor"
    home_text = home_soup.get_text(" ", strip=True)
    if PARKED_RE.search(home_text) or ("coming soon" in home_text.lower() and len(home_text) < 400):
        return "Your website shows a parked or under-construction page, so homeowners looking for a quote leave immediately"
    return ""


def audit(home_resp, html_pages, city, elapsed):
    """Return (high_gaps, soft_gaps, is_parked) using plain-English roofer hooks."""
    _, home_soup = html_pages[0]
    parked_msg = check_parked_or_disconnected(home_resp, home_soup)
    if parked_msg:
        return [parked_msg], [], True
    home_text = home_soup.get_text(" ", strip=True)
    dom = urlparse(home_resp.url).netloc.lower().replace("www.", "")

    high_gaps, soft_gaps = [], []

    if not home_resp.url.startswith("https"):
        high_gaps.append("Your site opens with a browser 'Not Secure' warning, which makes homeowners hesitate before calling or requesting a quote")
    if not home_soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)}):
        high_gaps.append("Your website isn't formatted for phones, forcing mobile visitors to pinch and zoom just to read your services or call you")

    years = [int(y) for y in COPYRIGHT_RE.findall(home_text)]
    if years and max(years) <= date.today().year - 4:
        high_gaps.append(
            f"Your website still shows a {max(years)} copyright and dated look, which can make homeowners wonder if the business is still active"
        )

    if any(dom == b or dom.endswith("." + b) for b in FREE_BUILDER_SUBDOMAINS):
        high_gaps.append("Your site uses a free builder web address instead of your own business domain, which hurts trust when homeowners compare roofers")

    if len(home_text) < 250 or home_soup.find("frameset") or home_soup.find("marquee"):
        high_gaps.append("Your website looks bare or broken, giving homeowners very little reason to call you over competing roofers")

    has_tel = any(s.select('a[href^="tel:"]') for _, s in html_pages)
    if not has_tel:
        soft_gaps.append("Homeowners on their phone can't tap your number to call you directly")
    if elapsed >= 2.5:
        soft_gaps.append("Your website takes a long time to start loading, causing mobile visitors to leave before requesting a quote")
    title = (home_soup.title.string or "").strip() if home_soup.title and home_soup.title.string else ""
    if len(title) < 15 or title.lower() in {"home", "homepage", "index", "untitled", "welcome", "home page"}:
        soft_gaps.append("Your homepage browser tab title is generic, making it harder for local homeowners to find you on Google")

    return high_gaps, soft_gaps, False


def load_existing(paths):
    """Load already-collected domains, emails, phones, and (business, city) pairs from existing CSVs."""
    domains, names, emails, phones = set(), set(), set(), set()
    for path in paths:
        if not os.path.exists(path):
            sys.exit(f"Exclude file not found: {path}")
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                site = (row.get("Website") or "").strip()
                if site:
                    dom = urlparse(site).netloc.lower().replace("www.", "")
                    if dom:
                        domains.add(dom)
                em = normalize_email(row.get("Email") or "")
                if em:
                    emails.add(em)
                ph = normalize_phone(row.get("Phone") or "")
                if ph:
                    phones.add(ph)
                biz = (row.get("Business") or "").strip().lower()
                city = (row.get("City") or "").strip().lower()
                if biz:
                    names.add((biz, city))
    return domains, names, emails, phones


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--niche", default="tree removal")
    ap.add_argument("--niches", default="", help="comma-separated trades/niches (overrides --niche)")
    ap.add_argument("--cities", default="Lakeland FL,Ocala FL")
    ap.add_argument("--region", default="", help="optional state/province appended when city lacks one")
    ap.add_argument("--gl", default="us", help="default Google country code for Serper (e.g. us, ca)")
    ap.add_argument("--targets", default="", help="optional comma-separated 'niche:city' pairs")
    ap.add_argument("--per-city", type=int, default=40)
    ap.add_argument("--out", default="leads.csv")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between site visits")
    ap.add_argument("--exclude", nargs="+", default=[], help="existing lead CSV(s) to skip")
    ap.add_argument("--min-reviews", type=int, default=5, help="minimum Google reviews (default 5)")
    ap.add_argument("--max-reviews", type=int, default=100, help="maximum Google reviews (default 100)")
    ap.add_argument("--min-rating", type=float, default=4.2, help="minimum Google rating (default 4.2)")
    ap.add_argument("--include-no-email", action="store_true", help="keep broken-site leads even if no email is found")
    ap.add_argument("--include-warm", action="store_true", help="when --include-live is set, also keep Warm sites")
    ap.add_argument("--include-live", action="store_true", help="also audit live websites (off by default)")
    ap.add_argument("--keep-all", action="store_true", help="keep franchises, out-of-range reviews, warm, and healthy sites")
    a = ap.parse_args()
    key = os.environ.get("SERPER_API_KEY") or sys.exit("Set SERPER_API_KEY first (see top of file).")

    seen_ids, seen_domains, seen_names, excluded_emails, excluded_phones, rows = set(), set(), set(), set(), set(), []
    stats = {
        "reviews_rating": 0, "franchise": 0, "no_contact": 0, "live_skipped": 0,
        "warm": 0, "healthy": 0, "consent_no": 0, "dup_contact": 0,
    }
    if a.exclude:
        seen_domains, seen_names, excluded_emails, excluded_phones = load_existing(a.exclude)
        print(
            f"Excluding {len(seen_domains)} domains, {len(excluded_emails)} emails, "
            f"{len(excluded_phones)} phones, and {len(seen_names)} businesses from {', '.join(a.exclude)}"
        )

    if a.targets:
        targets = []
        for item in a.targets.split(","):
            item = item.strip()
            if not item:
                continue
            if ":" in item:
                niche, city = [x.strip() for x in item.split(":", 1)]
            else:
                niche, city = a.niche, item
            targets.append((niche, city))
    else:
        niche_list = [x.strip() for x in (a.niches or a.niche).split(",") if x.strip()]
        city_list = [c.strip() for c in a.cities.split(",") if c.strip()]
        targets = [(niche, city) for niche in niche_list for city in city_list]

    def make_row(name, niche, city, cat, phone, fb_url, email, rating, reviews, site, gap, src="", consent="Unverified", tier="Hot", all_gaps="", score=9):
        return {
            "Business": name,
            "Niche": niche,
            "City": city,
            "Lead Category": cat,
            "Phone": phone,
            "Facebook URL": fb_url,
            "Email": email,
            "Rating": rating,
            "Reviews": reviews,
            "Website": site,
            "Gap observed": gap,
            "Contact Type": classify_contact_type(email),
            "Email source URL": src,
            "Consent OK? (Yes/No/Unverified)": consent,
            "Priority Tier": tier,
            "All Gaps": all_gaps or gap,
            "Score (1-10)": score,
        }

    for niche, raw_city in targets:
        city, region, gl = parse_city_region_gl(raw_city, a.region, a.gl)
        query = f"{niche} {city} {region}".strip()
        print(f"Searching: {query} (gl={gl})")
        for p in search_places(key, query, a.per_city, gl):
            place_uid = p.get("cid") or p.get("placeId") or f"{p.get('title')}-{p.get('address')}"
            if place_uid in seen_ids:
                continue
            seen_ids.add(place_uid)

            name = p.get("title", "")
            if (name.strip().lower(), city.strip().lower()) in seen_names:
                continue
            seen_names.add((name.strip().lower(), city.strip().lower()))

            site = (p.get("website") or "").strip()
            phone = (p.get("phoneNumber") or "").strip()
            norm_phone = normalize_phone(phone)
            rating = p.get("rating", "")
            reviews = p.get("ratingCount", "")
            try:
                rating_val = float(rating) if rating != "" else 0.0
            except (TypeError, ValueError):
                rating_val = 0.0
            try:
                reviews_val = int(reviews) if reviews != "" else 0
            except (TypeError, ValueError):
                reviews_val = 0

            if not a.keep_all:
                if reviews_val < a.min_reviews or reviews_val > a.max_reviews or rating_val < a.min_rating:
                    stats["reviews_rating"] += 1
                    continue
                if site and is_disqualified_url(site):
                    stats["franchise"] += 1
                    print(f"  x {name}: skipped franchise/tracked URL")
                    continue

            if norm_phone and norm_phone in excluded_phones:
                stats["dup_contact"] += 1
                continue

            if not site:
                email, src, fb_url = search_public_email(key, name, city, gl)
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                if not (email or fb_url or phone):
                    stats["no_contact"] += 1
                    print(f"  - {name}: no website and no contact info (skipped)")
                    continue
                score = 10 if email else (9 if fb_url else 8)
                gap = "No website listed on Google, so local customers searching online can't check your work or request a quote"
                rows.append(make_row(name, niche, city, "No Website", phone, fb_url, email, rating, reviews, "", gap, src, score=score))
                print(f"  + {name}: No Website (reviews {reviews_val}), email={'yes' if email else 'no'}, fb={'yes' if fb_url else 'no'}, phone={'yes' if phone else 'no'}")
                continue

            dom = urlparse(site).netloc.lower().replace("www.", "")
            if dom in seen_domains:
                continue
            seen_domains.add(dom)

            if is_social_only(site):
                email, src, fb_url = search_public_email(key, name, city, gl)
                if is_facebook_page(site):
                    fb_url = site
                elif not fb_url:
                    fb_url = site
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                if not (email or fb_url or phone):
                    stats["no_contact"] += 1
                    print(f"  - {name}: social-only ({dom}), no contact info (skipped)")
                    continue
                score = 10 if email else 9
                gap = f"Google listing only links to {dom} instead of your own website, making it harder to earn trust and win quote requests"
                rows.append(make_row(name, niche, city, "Social-Only", phone, fb_url, email, rating, reviews, site, gap, src, score=score))
                print(f"  + {name}: Social-Only ({dom}, reviews {reviews_val}), email={'yes' if email else 'no'}, fb=yes")
                continue

            home, status, elapsed = fetch(site)
            time.sleep(a.delay)

            subpath_note = ""
            parsed_site = urlparse(site)
            has_subpath = parsed_site.path not in ("", "/")
            if has_subpath and status not in ("ok", "waf"):
                root_url = f"{parsed_site.scheme}://{parsed_site.netloc}/"
                root_home, root_status, root_elapsed = fetch(root_url)
                time.sleep(a.delay)
                if root_status == "ok":
                    orig_label = status.replace("http_", "")
                    subpath_note = f"Google Maps link ({parsed_site.path}) returns {orig_label}, but root site is live"
                    home, status, elapsed = root_home, root_status, root_elapsed
                    print(f"  * {name}: subpath {parsed_site.path} failed ({orig_label}), root site is live")
                elif root_status == "waf":
                    status = "waf"
                    site = root_url
                elif root_status == "disconnected_domain":
                    status = "disconnected_domain"

            if status == "waf":
                if not a.include_live and not a.keep_all:
                    stats["live_skipped"] += 1
                    continue
                email, src, fb_url = search_public_email(key, name, city, gl, dom)
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                gap = "Website blocked automated check; verify in Chrome/Lighthouse"
                rows.append(make_row(name, niche, city, "WAF-Blocked (Check in Chrome)", phone, fb_url, email, rating, reviews, site, gap, src, tier="Warm", score=6))
                print(f"  ~ {name}: WAF-blocked, passing to Chrome/Lighthouse")
                continue

            if status == "disconnected_domain":
                email, src, fb_url = search_public_email(key, name, city, gl, dom)
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                if not (email or fb_url or phone):
                    stats["no_contact"] += 1
                    continue
                score = 10 if email else 9
                gap = "Your domain isn't connected to a live website yet, so customers clicking from Google hit an error page and call a competitor"
                rows.append(make_row(name, niche, city, "Broken-Parked", phone, fb_url, email, rating, reviews, site, gap, src, score=score))
                print(f"  + {name}: Disconnected domain, email={'yes' if email else 'no'}, fb={'yes' if fb_url else 'no'}")
                continue

            if status != "ok":
                email, src, fb_url = search_public_email(key, name, city, gl, dom)
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                if not (email or fb_url or phone):
                    stats["no_contact"] += 1
                    continue
                if status == "ssl_error":
                    gap = "Your website shows a security error and won't open, turning away local customers trying to call or request a quote"
                else:
                    gap = "Your website didn't load when checked, so customers clicking from Google can't reach you for a quote"
                score = 9 if email else 8
                rows.append(make_row(name, niche, city, "Broken-Parked", phone, fb_url, email, rating, reviews, site, gap, src, score=score))
                print(f"  + {name}: Broken ({status}), email={'yes' if email else 'no'}, fb={'yes' if fb_url else 'no'}")
                continue

            home_soup = BeautifulSoup(home.text, "html.parser")
            parked_msg = check_parked_or_disconnected(home, home_soup)
            if parked_msg:
                email, src, fb_url = search_public_email(key, name, city, gl, dom)
                if email and email in excluded_emails:
                    stats["dup_contact"] += 1
                    continue
                if not (email or fb_url or phone):
                    stats["no_contact"] += 1
                    continue
                score = 10 if email else 9
                rows.append(make_row(name, niche, city, "Broken-Parked", phone, fb_url, email, rating, reviews, site, parked_msg, src, score=score))
                print(f"  + {name}: Parked/Disconnected, email={'yes' if email else 'no'}, fb={'yes' if fb_url else 'no'}")
                continue

            if not a.include_live and not a.keep_all:
                stats["live_skipped"] += 1
                continue

            pages = [(home.url, home_soup)]
            for contact_url in discover_contact_urls(home.url, home_soup):
                r, c_status, _ = fetch(contact_url)
                time.sleep(a.delay)
                if r and c_status == "ok":
                    pages.append((r.url, BeautifulSoup(r.text, "html.parser")))

            if any(NO_SOLICIT.search(s.get_text(" ")) for _, s in pages):
                if not a.keep_all:
                    stats["consent_no"] += 1
                    print(f"  x {name}: no-solicitation notice found (skipped)")
                    continue
                consent = "No"
            else:
                consent = "Unverified"

            high_gaps, soft_gaps, is_parked = audit(home, pages, city, elapsed)
            if subpath_note:
                soft_gaps.append(subpath_note)
            email, src = find_email(pages)
            fb_url = find_facebook_url(pages)
            if not email and (is_parked or high_gaps):
                email, src, pub_fb = search_public_email(key, name, city, gl, dom)
                fb_url = fb_url or pub_fb
            if email and email in excluded_emails:
                stats["dup_contact"] += 1
                continue
            if not email and not a.include_no_email:
                stats["no_contact"] += 1
                continue

            direct_bonus = 1 if classify_contact_type(email) == "Direct/Owner" else 0
            if is_parked:
                cat, tier, score = "Broken-Parked", "Hot", 9
            elif high_gaps:
                cat, tier = "Redesign Needed", "Hot"
                score = min(10, 6 + len(high_gaps) * 2 + direct_bonus)
            elif soft_gaps:
                if not a.include_warm and not a.keep_all:
                    stats["warm"] += 1
                    continue
                cat, tier = "Check Speed/UX", "Warm"
                score = min(7, 3 + len(soft_gaps) + direct_bonus)
            else:
                if not a.keep_all:
                    stats["healthy"] += 1
                    continue
                cat, tier, score = "Healthy Site", "Warm", 1

            all_gaps = high_gaps + soft_gaps
            gap_obs = all_gaps[0] if all_gaps else "No obvious HTML gaps"
            rows.append(make_row(
                name, niche, city, cat, phone, fb_url, email, rating, reviews,
                site, gap_obs, src, consent, tier, "; ".join(all_gaps), score,
            ))
            print(f"  + {name}: {tier} ({cat}), score {score}, email={'yes' if email else 'no'}")

    def sort_key(r):
        cat = r["Lead Category"]
        cat_rank = 0 if cat in ("No Website", "Social-Only") else (1 if cat == "Broken-Parked" else 2)
        try:
            rev = int(r["Reviews"] or 0)
        except (TypeError, ValueError):
            rev = 0
        has_online = bool(r["Email"] or r["Facebook URL"])
        return (r["Consent OK? (Yes/No/Unverified)"] == "No", cat_rank, -rev, not has_online)

    rows.sort(key=sort_key)

    deduped_rows, seen_run_emails, seen_run_phones = [], set(), set()
    for row in rows:
        em = normalize_email(row["Email"])
        ph = normalize_phone(row["Phone"])
        if em and em in seen_run_emails:
            stats["dup_contact"] += 1
            continue
        if ph and ph in seen_run_phones:
            stats["dup_contact"] += 1
            continue
        if em:
            seen_run_emails.add(em)
        if ph:
            seen_run_phones.add(ph)
        deduped_rows.append(row)
    rows = deduped_rows

    fieldnames = [
        "Business", "Niche", "City", "Lead Category", "Phone", "Facebook URL",
        "Email", "Rating", "Reviews", "Website", "Gap observed", "Contact Type",
        "Email source URL", "Consent OK? (Yes/No/Unverified)", "Priority Tier",
        "All Gaps", "Score (1-10)",
    ]
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    cat_counts = {}
    for r in rows:
        cat_counts[r["Lead Category"]] = cat_counts.get(r["Lead Category"], 0) + 1
    breakdown = ", ".join(f"{k}: {v}" for k, v in cat_counts.items()) or "none"
    print(
        f"\nSaved {len(rows)} qualified leads to {a.out} ({breakdown}). "
        f"Filtered out -> reviews/rating: {stats['reviews_rating']}, franchise: {stats['franchise']}, "
        f"live sites: {stats['live_skipped']}, no contact: {stats['no_contact']}, "
        f"dup email/phone: {stats['dup_contact']}, consent No: {stats['consent_no']}, "
        f"warm: {stats['warm']}, healthy sites: {stats['healthy']}."
    )


if __name__ == "__main__":
    main()
