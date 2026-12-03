"""Scrape every Bellhaven community from the public website.

Design notes
- Listing pages are uneven (page 1 shows 16 of 34), so we follow every ?page= link we see,
  probe a couple of pages past the last one, and also read /sitemap.xml if it exists.
- The listing shows ONE care type per community; detail pages show ALL of them, so we always
  scrape detail pages.
- Not every community is in the directory: the homepage announced a new acquisition (Findlay)
  that the paginated list didn't include yet. So we also collect community links from the
  homepage and About page, and compare against the homepage's "we serve N communities" claim.
- Parsing is label-based ("Address", "Care Offerings", "Phone"...) on the page text, so it
  survives small HTML/CSS changes.
"""
import json
import re
import sys
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import config as C
from normalize import clean, parse_full_address, CSZ

SLUG_RE = re.compile(r"^/communities/([a-z0-9][a-z0-9\-]*)/?$")
LABELS = {"address", "location", "care offerings", "care offering", "care types", "levels of care", "services",
          "phone", "telephone", "administrator", "executive director", "email", "contact", "hours", "fax"}
CARE_WORDS = ("living", "care", "memory", "nursing", "rehab", "respite", "hospice", "independent", "skilled",
              "support", "therapy")
STOP_PREFIX = ("©", "back to", "schedule a", "contact us", "call us", "view all", "← ", "all communities")
PHONE_RE = re.compile(r"\(?\b\d{3}\)?[\s.\-]?\d{3}[\s.\-]\d{4}\b")
FORMERLY_RE = re.compile(r"\b(?:formerly|previously)(?:\s+known\s+as)?\s*:?\s*([A-Z][A-Za-z0-9'&.\- ]{2,60})")
FLAG_RE = re.compile(r"\b(closed|closing|coming soon|now part of|acquired by|no longer|temporarily)\b", re.I)


def _get(session, url, allow_404=True):
    for i in range(4):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200:
                return r.text
            if r.status_code == 404 and allow_404:
                return None
        except requests.RequestException:
            pass
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Failed to fetch {url}")


def _host(u):
    return urlparse(u).netloc


def _page_num(url):
    m = re.search(r"[?&]page=(\d+)", url)
    return int(m.group(1)) if m else 1


def crawl_listing(session):
    start = C.BASE_URL + "/communities"
    queue, seen, slugs, listed = [(start, False)], set(), {}, None
    misses = 0
    while len(seen) < 80:
        if not queue:
            # Probe pages past the last known one in case pagination under-reports. Stop after 2 empty probes.
            if misses >= 2:
                break
            queue.append((f"{C.BASE_URL}/communities?page={max(_page_num(u) for u in seen) + 1}", True))
        url, is_probe = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        html = _get(session, url)
        if not html:
            misses += 1
            continue
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text(" ")
        if listed is None:
            m = re.search(r"(\d+)\s+communit(?:y|ies)\s+listed", text, re.I) or \
                re.search(r"(\d+)\s+communities", text, re.I)
            if m:
                listed = int(m.group(1))
        new_here = 0
        for a in soup.find_all("a", href=True):
            href = urljoin(url, a["href"])
            p = urlparse(href)
            if p.netloc and p.netloc != _host(C.BASE_URL):
                continue
            sm = SLUG_RE.match(p.path)
            if sm:
                slug = sm.group(1)
                card = a.find_parent(["li", "article", "tr", "div"])
                meta = {"listing_name": clean(a.get_text(" ")), "listing_page": url,
                        "listing_context": clean(card.get_text(" "))[:300] if card else ""}
                if slug not in slugs:
                    slugs[slug] = meta
                    new_here += 1
                elif not slugs[slug]["listing_name"] and meta["listing_name"]:
                    slugs[slug].update(meta)
            elif p.path.rstrip("/") == "/communities" and "page=" in (p.query or ""):
                nxt = f"{C.BASE_URL}/communities?{p.query}"
                if nxt not in seen:
                    queue.append((nxt, False))
        if is_probe:
            misses = misses + 1 if new_here == 0 else 0
    return slugs, listed, sorted(seen, key=_page_num)


def sitemap_slugs(session):
    try:
        xml = _get(session, C.BASE_URL + "/sitemap.xml")
    except RuntimeError:
        return set()
    if not xml:
        return set()
    out = set()
    for loc in re.findall(r"<loc>(.*?)</loc>", xml):
        m = SLUG_RE.match(urlparse(loc.strip()).path)
        if m:
            out.add(m.group(1))
    return out


OTHER_PAGES = ["/", "/about"]


def other_page_slugs(session):
    """Community links (and an 'N communities' claim) on non-directory pages such as the homepage."""
    found, claimed = {}, None
    for path in OTHER_PAGES:
        try:
            html = _get(session, C.BASE_URL + path)
        except RuntimeError:
            continue
        if not html:
            continue
        soup = BeautifulSoup(html, "html.parser")
        text = clean(soup.get_text(" "))
        m = re.search(r"(?:serve|operate|across)\s+(\d+)\s+communities", text, re.I)
        if m and claimed is None:
            claimed = int(m.group(1))
        for a in soup.find_all("a", href=True):
            sm = SLUG_RE.match(urlparse(urljoin(C.BASE_URL + path, a["href"])).path)
            if sm and sm.group(1) not in found:
                block = a.find_parent(["p", "li", "div", "section"])
                found[sm.group(1)] = {"listing_name": clean(a.get_text(" ")), "listing_page": C.BASE_URL + path,
                                      "listing_context": clean(block.get_text(" "))[:300] if block else ""}
    return found, claimed


def parse_detail(html, url, slug):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "template", "nav", "footer"]):
        t.decompose()
    main = soup.find("main") or soup.body or soup
    h1 = main.find("h1") or soup.find("h1")
    name = clean(h1.get_text(" ")) if h1 else ""
    lines = [clean(x) for x in main.get_text("\n").split("\n")]
    lines = [l for l in lines if l]

    def label_of(line):
        l = line.lower().strip()
        if l.rstrip(":").strip() in LABELS:
            return l.rstrip(":").strip(), ""
        m = re.match(r"^([a-z ]+):\s*(.+)$", line, re.I)
        if m and m.group(1).lower().strip() in LABELS:
            return m.group(1).lower().strip(), m.group(2)
        return None, None

    def section(names, limit=12):
        for i, l in enumerate(lines):
            lab, inline = label_of(l)
            if lab in names:
                out = [inline] if inline else []
                for l2 in lines[i + 1:]:
                    if label_of(l2)[0] or l2.lower().startswith(STOP_PREFIX):
                        break
                    out.append(l2)
                    if len(out) >= limit:
                        break
                return out
        return []

    # Address: "street" line(s) then "City, ST 12345", or one combined line.
    street = city = state = zip_ = ""
    addr = section({"address", "location"}, limit=5)
    for i, l in enumerate(addr):
        full = parse_full_address(l)
        if full and l.count(",") >= 2:
            street, city, state, zip_ = full
            break
        m = CSZ.match(l)
        if m and i > 0:
            street = ", ".join(addr[:i])
            city, state, zip_ = m.groups()
            break
    if not street:  # fallback: search the whole page
        for l in lines:
            full = parse_full_address(l)
            if full and re.match(r"^\d", l):
                street, city, state, zip_ = full
                break

    phone_lines = section({"phone", "telephone"}, limit=2)
    phone = ""
    for l in phone_lines + lines:
        m = PHONE_RE.search(l)
        if m:
            phone = m.group(0)
            break

    admin = (section({"administrator", "executive director"}, limit=1) or [""])[0]

    care = [l for l in section({"care offerings", "care offering", "care types", "levels of care", "services"})
            if len(l) < 60 and any(w in l.lower() for w in CARE_WORDS)]
    if not care:  # structural fallback: <li> items near the label
        lab = None
        for tag in main.find_all(True):
            if clean(tag.get_text(" ")).lower().rstrip(":") in ("care offerings", "services", "care types"):
                lab = tag
        anc = lab.parent if lab else None
        for _ in range(3):
            if anc is None:
                break
            lis = [clean(li.get_text(" ")) for li in anc.find_all("li")]
            lis = [x for x in lis if len(x) < 60 and any(w in x.lower() for w in CARE_WORDS)]
            if lis:
                care = lis
                break
            anc = anc.parent
    care = list(dict.fromkeys(care))  # dedupe, keep order

    full_text = "\n".join(lines)
    aliases = [clean(m.rstrip(". ")) for m in FORMERLY_RE.findall(full_text)]
    flags = sorted({m.lower() for m in FLAG_RE.findall(full_text)})

    return {
        "slug": slug, "url": url, "name": name, "street": clean(street), "city": clean(city),
        "state": clean(state).upper(), "zip": clean(zip_), "phone": phone, "administrator": admin,
        "care_offerings": care, "aliases": aliases, "flags": flags, "page_text": full_text[:1500],
    }


def scrape_all(verbose=True):
    s = requests.Session()
    s.headers["User-Agent"] = "bellhaven-crm-sync/1.0 (+assessment)"
    slugs, listed, pages = crawl_listing(s)
    sm = sitemap_slugs(s)
    for slug in sm - set(slugs):
        slugs[slug] = {"listing_name": "", "listing_page": "sitemap.xml", "listing_context": ""}
    extra, claimed = other_page_slugs(s)
    off_directory = set(extra) - set(slugs)
    for slug in off_directory:
        slugs[slug] = extra[slug]
    warnings, locations = [], []
    for slug in sorted(slugs):
        meta = slugs[slug]
        url = f"{C.BASE_URL}/communities/{slug}"
        html = _get(s, url)
        if html is None:
            warnings.append(f"{slug}: detail page 404 (listed on {meta['listing_page']})")
            continue
        loc = parse_detail(html, url, slug)
        loc.update(meta)
        if not loc["name"]:
            loc["name"] = meta["listing_name"]
        if slug in off_directory:
            loc["flags"] = list(loc.get("flags") or []) + [
                f"not in the community directory; linked from {meta['listing_page']}: \"{meta['listing_context'][:160]}\""]
        missing = [k for k in ("name", "street", "city", "state", "zip") if not loc[k]]
        if missing:
            warnings.append(f"{slug}: missing {', '.join(missing)}")
        if not loc["care_offerings"]:
            warnings.append(f"{slug}: no care offerings parsed")
        locations.append(loc)
        time.sleep(C.REQUEST_DELAY)
    if listed is not None and listed != len(locations) - len(off_directory):
        warnings.append(f"Directory header says {listed} communities but {len(locations) - len(off_directory)} "
                        f"were scraped from it")
    if claimed is not None and claimed != len(locations):
        warnings.append(f"Homepage says {claimed} communities but {len(locations)} were scraped")
    if verbose:
        print(f"[scrape] pages crawled: {len(pages)} | slugs: {len(slugs)} | locations: {len(locations)} "
              f"| directory header count: {listed} | off-directory: {sorted(off_directory) or 0} "
              f"| homepage claim: {claimed}", file=sys.stderr)
        for w in warnings:
            print(f"[scrape] WARNING {w}", file=sys.stderr)
    return {"locations": locations, "listed_count": listed, "homepage_claim": claimed,
            "off_directory": sorted(off_directory), "pages": pages, "warnings": warnings}


if __name__ == "__main__":
    res = scrape_all()
    print(json.dumps(res, indent=2))
