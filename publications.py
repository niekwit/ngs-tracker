"""Publication links of projects."""

from urllib.parse import urlsplit

from helpers import get_journal_name

_DOI_HOSTS = {"doi.org", "www.doi.org", "dx.doi.org"}


def doi_from_url(url: str) -> str | None:
    """The DOI in a doi.org link, or None for any other link."""
    url = (url or "").strip()
    if "://" not in url:
        url = "https://" + url.removeprefix("//")
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    doi = parts.path.strip("/")
    # Host names are not case-sensitive, so DOI.org is the same site
    if host not in _DOI_HOSTS or not doi.startswith("10."):
        return None
    return doi


def journal_of(url: str) -> str | None:
    """The journal a publication link belongs to, if it can be found."""
    doi = doi_from_url(url)
    return get_journal_name(f"https://doi.org/{doi}") if doi else None
