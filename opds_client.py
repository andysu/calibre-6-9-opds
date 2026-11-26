"""OPDS 1.2 Atom XML client and parser (pure Python 3 stdlib)."""

from __future__ import annotations

from dataclasses import dataclass, field
import gzip
import html
import os
import pathlib
import re
import time
import typing
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib

ATOM_NS = 'http://www.w3.org/2005/Atom'
DC_NS = 'http://purl.org/dc/terms/'
OPDS_ACQ_PREFIX = 'http://opds-spec.org/acquisition'

COVER_RELS_PRIORITY = (
    'http://opds-spec.org/image',
    'x-stanza-cover-image',
    'http://opds-spec.org/thumbnail',
    'x-stanza-cover-image-thumbnail',
)

MIME_TO_EXT = {
    'application/fb2+zip': 'fb2.zip',
    'application/fb2': 'fb2',
    'text/fb2+xml': 'fb2',
    'application/x-fictionbook+xml': 'fb2',
    'application/epub+zip': 'epub',
    'application/x-mobipocket-ebook': 'mobi',
    'application/pdf': 'pdf',
    'image/vnd.djvu': 'djvu',
    'application/djvu': 'djvu',
    'application/rtf': 'rtf',
    'text/rtf': 'rtf',
    'text/plain': 'txt',
}

DEFAULT_USER_AGENT = 'Calibre-OPDS-Client/0.1'


class OPDSError(Exception):
    """Raised when fetching or parsing an OPDS feed or book fails."""


@dataclass(frozen=True)
class AcquisitionLink:
    href: str
    mime_type: str
    format_name: str
    rel: str = ''


@dataclass
class OPDSEntry:
    entry_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    summary: str = ''
    categories: list[str] = field(default_factory=list)
    language: str = ''
    issued: str = ''
    updated: str = ''
    cover_url: str | None = None
    nav_url: str | None = None
    acquisitions: list[AcquisitionLink] = field(default_factory=list)
    related_links: list[tuple[str, str]] = field(default_factory=list)

    @property
    def is_book(self) -> bool:
        return bool(self.acquisitions)

    @property
    def authors_text(self) -> str:
        return ', '.join(self.authors) if self.authors else ''

    @property
    def formats_text(self) -> str:
        seen = []
        for acq in self.acquisitions:
            if acq.format_name not in seen:
                seen.append(acq.format_name)
        return ', '.join(seen)


@dataclass
class OPDSFeed:
    title: str
    feed_url: str
    entries: list[OPDSEntry] = field(default_factory=list)
    next_url: str | None = None
    prev_url: str | None = None
    start_url: str | None = None
    search_template: str | None = None


def mime_to_format(mime_type: str) -> str:
    clean = (mime_type or '').split(';')[0].strip().lower()
    if clean in MIME_TO_EXT:
        return MIME_TO_EXT[clean]
    if '/' in clean:
        subtype = clean.split('/', 1)[1]
        return subtype.replace('x-', '').replace('+xml', '')
    return 'bin'


def clean_html_text(raw: str) -> str:
    if not raw:
        return ''
    text = html.unescape(raw)
    text = re.sub(r'<\s*br\s*/?\s*>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</\s*(p|div|li|h[1-6])\s*>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>]+>', '', text)
    lines = [line.strip() for line in text.splitlines()]
    collapsed = '\n'.join(line for line in lines if line)
    return collapsed.strip()


def _tag(ns: str, name: str) -> str:
    return f'{{{ns}}}{name}'


def _find_text(parent: ET.Element, tag_name: str) -> str:
    el = parent.find(tag_name)
    if el is not None and el.text:
        return el.text.strip()
    return ''


def _sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', name or '').strip(' ._')
    return (cleaned or 'book')[:max_len]


def _extract_filename_from_cd(header_value: str | None) -> str | None:
    if not header_value:
        return None
    # Try RFC 5987 filename*=UTF-8''...
    m_ext = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", header_value, re.IGNORECASE)
    if m_ext:
        return urllib.parse.unquote(m_ext.group(1).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)', header_value, re.IGNORECASE)
    if m:
        raw = m.group(1) or m.group(2)
        return raw.strip().strip('"')
    return None


def build_swapped_author_search_url(feed_url: str) -> str | None:
    """If feed_url is an author search with 2 words, return URL with swapped word order."""
    parsed = urllib.parse.urlparse((feed_url or '').strip())
    params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    param_map = {k.lower(): v for k, v in params}
    if param_map.get('searchtype', '').lower() != 'authors':
        return None
    term = param_map.get('searchterm', '').strip()
    parts = term.split()
    if len(parts) != 2:
        return None
    swapped = f'{parts[1]} {parts[0]}'
    new_params = [
        (k, swapped if k.lower() == 'searchterm' else v)
        for k, v in params
    ]
    new_query = urllib.parse.urlencode(new_params)
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


def parse_opds_feed(xml_bytes: bytes, base_url: str) -> OPDSFeed:
    """Parse an OPDS 1.2 Atom XML document into an OPDSFeed."""
    stripped = (xml_bytes or b'').strip()
    if not stripped or re.fullmatch(rb'<\?xml[^>]*\?>', stripped):
        raise OPDSError(
            f'Сервер повернув порожній OPDS-фід без даних ({base_url}). '
            'Можливо, цей розділ тимчасово не працює на сервері.'
        )
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        if 'no element found' in str(exc):
            raise OPDSError(
                f'Сервер повернув порожній або обірваний OPDS-фід ({base_url}).'
            ) from exc
        raise OPDSError(f'Invalid OPDS XML: {exc}') from exc

    feed_title = _find_text(root, _tag(ATOM_NS, 'title')) or 'OPDS Catalog'
    next_url: str | None = None
    prev_url: str | None = None
    start_url: str | None = None
    search_template: str | None = None

    for link in root.findall(_tag(ATOM_NS, 'link')):
        href = (link.attrib.get('href') or '').strip()
        if not href:
            continue
        rel = (link.attrib.get('rel') or '').strip().lower()
        ltype = (link.attrib.get('type') or '').strip().lower()
        abs_href = urllib.parse.urljoin(base_url, href)

        if rel == 'next' and not next_url:
            next_url = abs_href
        elif rel in ('previous', 'prev') and not prev_url:
            prev_url = abs_href
        elif rel == 'start' and not start_url:
            start_url = abs_href
        elif rel == 'search' and 'atom+xml' in ltype and not search_template:
            search_template = abs_href

    entries: list[OPDSEntry] = []
    for entry_el in root.findall(_tag(ATOM_NS, 'entry')):
        entry_id = _find_text(entry_el, _tag(ATOM_NS, 'id'))
        title = _find_text(entry_el, _tag(ATOM_NS, 'title')) or 'Untitled'
        updated = _find_text(entry_el, _tag(ATOM_NS, 'updated'))

        authors: list[str] = []
        for auth_el in entry_el.findall(_tag(ATOM_NS, 'author')):
            name = _find_text(auth_el, _tag(ATOM_NS, 'name'))
            if name:
                authors.append(name)

        categories: list[str] = []
        for cat_el in entry_el.findall(_tag(ATOM_NS, 'category')):
            label = (cat_el.attrib.get('label') or cat_el.attrib.get('term') or '').strip()
            if label and label not in categories:
                categories.append(label)

        language = _find_text(entry_el, _tag(DC_NS, 'language'))
        issued = _find_text(entry_el, _tag(DC_NS, 'issued'))

        content_el = entry_el.find(_tag(ATOM_NS, 'content'))
        if content_el is None:
            content_el = entry_el.find(_tag(ATOM_NS, 'summary'))
        raw_summary = ''.join(content_el.itertext()) if content_el is not None else ''
        summary = clean_html_text(raw_summary)

        cover_candidates: dict[str, str] = {}
        nav_url: str | None = None
        acquisitions: list[AcquisitionLink] = []
        related_links: list[tuple[str, str]] = []

        for link in entry_el.findall(_tag(ATOM_NS, 'link')):
            href = (link.attrib.get('href') or '').strip()
            if not href:
                continue
            rel = (link.attrib.get('rel') or '').strip()
            rel_lower = rel.lower()
            ltype = (link.attrib.get('type') or '').strip()
            ltype_lower = ltype.lower()
            link_title = (link.attrib.get('title') or '').strip()
            abs_href = urllib.parse.urljoin(base_url, href)

            if rel_lower.startswith(OPDS_ACQ_PREFIX):
                acquisitions.append(
                    AcquisitionLink(
                        href=abs_href,
                        mime_type=ltype,
                        format_name=mime_to_format(ltype),
                        rel=rel,
                    )
                )
            elif rel_lower in COVER_RELS_PRIORITY:
                cover_candidates.setdefault(rel_lower, abs_href)
            elif rel_lower == 'related' and 'atom+xml' in ltype_lower:
                related_links.append((link_title or 'Related', abs_href))
            elif 'atom+xml' in ltype_lower and not nav_url:
                nav_url = abs_href

        cover_url: str | None = None
        for rel_key in COVER_RELS_PRIORITY:
            if rel_key in cover_candidates:
                cover_url = cover_candidates[rel_key]
                break

        entries.append(
            OPDSEntry(
                entry_id=entry_id,
                title=title,
                authors=authors,
                summary=summary,
                categories=categories,
                language=language,
                issued=issued,
                updated=updated,
                cover_url=cover_url,
                nav_url=nav_url,
                acquisitions=acquisitions,
                related_links=related_links,
            )
        )

    return OPDSFeed(
        title=feed_title,
        feed_url=base_url,
        entries=entries,
        next_url=next_url,
        prev_url=prev_url,
        start_url=start_url,
        search_template=search_template,
    )


class OPDSClient:
    """HTTP client for browsing and downloading from OPDS 1.2 catalogs."""

    def __init__(
        self,
        timeout: float = 20.0,
        user_agent: str = DEFAULT_USER_AGENT,
        proxy_url: str = '',
        max_retries: int = 5,
        retry_delay: float = 1.5,
    ) -> None:
        self.timeout = timeout
        self.user_agent = user_agent
        self.proxy_url = (proxy_url or '').strip()
        self.max_retries = max(1, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))
        self._opener = self._build_opener()

    def _build_opener(self) -> urllib.request.OpenerDirector:
        handlers: list[urllib.request.BaseHandler] = []
        if self.proxy_url:
            handlers.append(
                urllib.request.ProxyHandler({'http': self.proxy_url, 'https': self.proxy_url})
            )
        return urllib.request.build_opener(*handlers)

    def _request(self, url: str) -> urllib.request.addinfourl:
        req = urllib.request.Request(
            url,
            headers={
                'User-Agent': self.user_agent,
                'Accept': 'application/atom+xml, application/xml, text/xml, */*',
                'Accept-Encoding': 'gzip, deflate',
            },
        )
        try:
            return self._opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            raise OPDSError(f'HTTP {exc.code} for {url}: {exc.reason}') from exc
        except urllib.error.URLError as exc:
            raise OPDSError(f'Network error for {url}: {exc.reason}') from exc
        except OSError as exc:
            raise OPDSError(f'Connection error for {url}: {exc}') from exc

    def _with_retries(
        self,
        action: typing.Callable[[], typing.Any],
        on_retry: typing.Callable[[int, int, Exception], None] | None = None,
    ) -> typing.Any:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return action()
            except OPDSError as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    raise
                if on_retry is not None:
                    on_retry(attempt, self.max_retries, exc)
                if self.retry_delay > 0:
                    time.sleep(self.retry_delay)
        raise last_exc  # pragma: no cover

    @staticmethod
    def _decode_response_bytes(resp: urllib.request.addinfourl) -> bytes:
        raw = resp.read()
        encoding = (resp.headers.get('Content-Encoding') or '').strip().lower()
        if encoding == 'gzip':
            try:
                return gzip.decompress(raw)
            except (OSError, EOFError, zlib.error) as exc:
                raise OPDSError(f'Failed to decompress gzip response: {exc}') from exc
        if encoding == 'deflate':
            try:
                return zlib.decompress(raw)
            except zlib.error:
                try:
                    return zlib.decompress(raw, -zlib.MAX_WBITS)
                except zlib.error as exc:
                    raise OPDSError(f'Failed to decompress deflate response: {exc}') from exc
        return raw

    def fetch_bytes(self, url: str) -> bytes:
        with self._request(url) as resp:
            return self._decode_response_bytes(resp)

    def fetch_feed(
        self,
        url: str,
        on_retry: typing.Callable[[int, int, Exception], None] | None = None,
    ) -> OPDSFeed:
        def _do() -> OPDSFeed:
            with self._request(url) as resp:
                final_url = resp.geturl() or url
                data = self._decode_response_bytes(resp)
            return parse_opds_feed(data, final_url)

        return self._with_retries(_do, on_retry=on_retry)

    def build_search_url(self, feed: OPDSFeed, query: str) -> str:
        encoded = urllib.parse.quote_plus(query.strip())
        if feed.search_template:
            if '{searchTerms}' in feed.search_template:
                return feed.search_template.replace('{searchTerms}', encoded)
            sep = '&' if '?' in feed.search_template else '?'
            return f'{feed.search_template}{sep}searchTerm={encoded}'
        # Fallback for standard /opds/search roots
        return urllib.parse.urljoin(feed.feed_url, f'/opds/search?searchTerm={encoded}')

    def search(
        self,
        feed: OPDSFeed,
        query: str,
        on_retry: typing.Callable[[int, int, Exception], None] | None = None,
    ) -> OPDSFeed:
        if not query or not query.strip():
            raise OPDSError('Search query cannot be empty.')
        url = self.build_search_url(feed, query)
        return self.fetch_feed(url, on_retry=on_retry)

    def download_book(
        self,
        url: str,
        dest_dir: str | os.PathLike[str],
        suggested_ext: str = 'fb2.zip',
        title: str = 'book',
        on_retry: typing.Callable[[int, int, Exception], None] | None = None,
    ) -> str:
        dest_path = pathlib.Path(dest_dir)
        dest_path.mkdir(parents=True, exist_ok=True)

        def _do() -> str:
            with self._request(url) as resp:
                content_type = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if content_type in ('text/html', 'application/xhtml+xml'):
                    raise OPDSError(f'Server returned HTML ({content_type}) instead of book file for {url}')

                cd_name = _extract_filename_from_cd(resp.headers.get('Content-Disposition'))
                if cd_name:
                    filename = _sanitize_filename(pathlib.Path(cd_name).name)
                else:
                    ext = suggested_ext.lstrip('.') or 'bin'
                    filename = f'{_sanitize_filename(title)}.{ext}'

                target = dest_path / filename
                encoding = (resp.headers.get('Content-Encoding') or '').strip().lower()
                decomp = None
                if encoding == 'gzip':
                    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                elif encoding == 'deflate':
                    decomp = zlib.decompressobj()

                total_bytes = 0
                with open(target, 'wb') as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out = decomp.decompress(chunk) if decomp is not None else chunk
                        if out:
                            total_bytes += len(out)
                            fh.write(out)
                    if decomp is not None:
                        tail = decomp.flush()
                        if tail:
                            total_bytes += len(tail)
                            fh.write(tail)

                if total_bytes == 0:
                    target.unlink(missing_ok=True)
                    raise OPDSError(f'Downloaded file is empty for {url}')
                return str(target)

        return self._with_retries(_do, on_retry=on_retry)
