"""Unit tests for the OPDS 1.2 client and XML parser."""

import gzip
import io
import pathlib
import tempfile
import unittest
import urllib.error
from unittest.mock import patch
import zlib

from opds_client import (
    OPDSClient,
    OPDSError,
    build_swapped_author_search_url,
    clean_html_text,
    mime_to_format,
    parse_opds_feed,
)

ROOT_FEED_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:dc="http://purl.org/dc/terms/"
      xmlns:opds="http://opds-spec.org/2010/catalog">
  <id>tag:root</id>
  <title>Flibusta catalog</title>
  <link href="/opds-opensearch.xml" rel="search" type="application/opensearchdescription+xml" />
  <link href="/opds/search?searchTerm={searchTerms}" rel="search" type="application/atom+xml" />
  <link href="/opds" rel="start" type="application/atom+xml;profile=opds-catalog" />
  <entry>
    <id>tag:root:new</id>
    <title>New books</title>
    <content type="text">Latest arrivals</content>
    <link href="/opds/new" rel="http://opds-spec.org/sort/new" type="application/atom+xml;profile=opds-catalog" />
  </entry>
</feed>
"""

BOOKS_FEED_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:dc="http://purl.org/dc/terms/"
      xmlns:opds="http://opds-spec.org/2010/catalog">
  <id>tag:new:0</id>
  <title>New Arrivals</title>
  <link href="/opds/search?searchTerm={searchTerms}" rel="search" type="application/atom+xml" />
  <link href="/opds/new/1/new/" rel="next" type="application/atom+xml;profile=opds-catalog" />
  <entry>
    <id>tag:book:1</id>
    <title>Test Book</title>
    <author><name>Author One</name></author>
    <author><name>Author Two</name></author>
    <category term="Sci-Fi" label="Science Fiction" />
    <dc:language>uk</dc:language>
    <dc:issued>2026</dc:issued>
    <content type="text/html">&lt;p&gt;First paragraph.&lt;/p&gt;&lt;p&gt;Second line.&lt;/p&gt;</content>
    <link href="/i/cover.jpg" rel="http://opds-spec.org/image" type="image/jpeg" />
    <link href="/i/thumb.jpg" rel="http://opds-spec.org/thumbnail" type="image/jpeg" />
    <link href="/opds/author/1" rel="related" type="application/atom+xml" title="All by Author One" />
    <link href="/b/1/download" rel="http://opds-spec.org/acquisition/open-access" type="application/fb2+zip" />
    <link href="/b/1/epub" rel="http://opds-spec.org/acquisition" type="application/epub+zip" />
  </entry>
</feed>
"""


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(data)
        self._url = url
        self.headers = headers or {}

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


class TestOPDSParser(unittest.TestCase):
    def test_parse_root_feed(self) -> None:
        feed = parse_opds_feed(ROOT_FEED_XML, 'https://flibusta.site/opds')
        self.assertEqual(feed.title, 'Flibusta catalog')
        self.assertEqual(
            feed.search_template,
            'https://flibusta.site/opds/search?searchTerm={searchTerms}',
        )
        self.assertEqual(feed.start_url, 'https://flibusta.site/opds')
        self.assertEqual(len(feed.entries), 1)
        entry = feed.entries[0]
        self.assertFalse(entry.is_book)
        self.assertEqual(entry.nav_url, 'https://flibusta.site/opds/new')

    def test_parse_books_feed(self) -> None:
        feed = parse_opds_feed(BOOKS_FEED_XML, 'https://flibusta.site/opds/new/0/new')
        self.assertEqual(feed.next_url, 'https://flibusta.site/opds/new/1/new/')
        self.assertEqual(len(feed.entries), 1)
        book = feed.entries[0]
        self.assertTrue(book.is_book)
        self.assertEqual(book.authors_text, 'Author One, Author Two')
        self.assertEqual(book.categories, ['Science Fiction'])
        self.assertEqual(book.language, 'uk')
        self.assertEqual(book.issued, '2026')
        self.assertEqual(book.cover_url, 'https://flibusta.site/i/cover.jpg')
        self.assertEqual(book.summary, 'First paragraph.\nSecond line.')
        self.assertEqual(book.formats_text, 'fb2.zip, epub')
        self.assertEqual(
            book.related_links,
            [('All by Author One', 'https://flibusta.site/opds/author/1')],
        )

    def test_invalid_xml_raises(self) -> None:
        with self.assertRaises(OPDSError):
            parse_opds_feed(b'<not-closed', 'https://flibusta.site/opds')

    def test_empty_xml_feed_gives_clear_error(self) -> None:
        with self.assertRaises(OPDSError) as ctx:
            parse_opds_feed(b'<?xml version="1.0" encoding="utf-8"?>\n', 'https://flibusta.site/opds/genres/test')
        self.assertIn('порожній OPDS-фід', str(ctx.exception))

    def test_helpers(self) -> None:
        self.assertEqual(mime_to_format('application/fb2+zip'), 'fb2.zip')
        self.assertEqual(mime_to_format('application/epub+zip; charset=utf-8'), 'epub')
        self.assertEqual(clean_html_text('<p>Hello<br/>World</p>'), 'Hello\nWorld')

    def test_swapped_author_search_url(self) -> None:
        url = 'https://flibusta.site/opds/search?searchType=authors&searchTerm=%D0%92%D1%8F%D1%87%D0%B5%D1%81%D0%BB%D0%B0%D0%B2%20%D0%A1%D0%BE%D0%BB%D0%B4%D0%B0%D1%82%D0%B5%D0%BD%D0%BA%D0%BE'
        swapped = build_swapped_author_search_url(url)
        self.assertIsNotNone(swapped)
        self.assertIn('searchType=authors', swapped)
        self.assertIn(
            'searchTerm=%D0%A1%D0%BE%D0%BB%D0%B4%D0%B0%D1%82%D0%B5%D0%BD%D0%BA%D0%BE+%D0%92%D1%8F%D1%87%D0%B5%D1%81%D0%BB%D0%B0%D0%B2',
            swapped,
        )
        self.assertIsNone(
            build_swapped_author_search_url(
                'https://flibusta.site/opds/search?searchType=books&searchTerm=One+Two'
            )
        )
        self.assertIsNone(
            build_swapped_author_search_url(
                'https://flibusta.site/opds/search?searchType=authors&searchTerm=SingleWord'
            )
        )


class TestOPDSClient(unittest.TestCase):
    def test_search_url_builder(self) -> None:
        client = OPDSClient()
        feed = parse_opds_feed(ROOT_FEED_XML, 'https://flibusta.site/opds')
        url = client.build_search_url(feed, 'Дюна Френк')
        self.assertEqual(
            url,
            'https://flibusta.site/opds/search?searchTerm=%D0%94%D1%8E%D0%BD%D0%B0+%D0%A4%D1%80%D0%B5%D0%BD%D0%BA',
        )

    def test_download_book_uses_content_disposition(self) -> None:
        client = OPDSClient()
        fake_resp = _FakeHTTPResponse(
            b'PK\x03\x04fakefb2',
            'https://flibusta.site/b/1/download',
            headers={'Content-Disposition': 'attachment; filename="test_book.fb2.zip"'},
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(client._opener, 'open', return_value=fake_resp):
                saved = client.download_book(
                    'https://flibusta.site/b/1/download',
                    dest_dir=tmp,
                    suggested_ext='fb2.zip',
                    title='Fallback Title',
                )
            self.assertEqual(pathlib.Path(saved).name, 'test_book.fb2.zip')
            self.assertEqual(pathlib.Path(saved).read_bytes(), b'PK\x03\x04fakefb2')

    def test_http_error_wrapped(self) -> None:
        client = OPDSClient(max_retries=1, retry_delay=0)
        err = urllib.error.HTTPError(
            'https://flibusta.site/opds', 503, 'Service Unavailable', {}, None
        )
        with patch.object(client._opener, 'open', side_effect=err):
            with self.assertRaises(OPDSError):
                client.fetch_feed('https://flibusta.site/opds')

    def test_download_book_retries_until_success(self) -> None:
        client = OPDSClient(max_retries=4, retry_delay=0)
        err = urllib.error.HTTPError(
            'https://flibusta.site/b/1/download', 503, 'Busy', {}, None
        )
        html_stub = _FakeHTTPResponse(
            b'<html>Please wait</html>',
            'https://flibusta.site/b/1/download',
            headers={'Content-Type': 'text/html; charset=utf-8'},
        )
        ok_resp = _FakeHTTPResponse(
            b'PK\x03\x04validbook',
            'https://flibusta.site/b/1/download',
            headers={'Content-Type': 'application/fb2+zip', 'Content-Disposition': 'attachment; filename="ok.fb2.zip"'},
        )
        retries_seen: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(client._opener, 'open', side_effect=[err, html_stub, ok_resp]):
                saved = client.download_book(
                    'https://flibusta.site/b/1/download',
                    dest_dir=tmp,
                    on_retry=lambda attempt, total, _exc: retries_seen.append((attempt, total)),
                )
            self.assertEqual(retries_seen, [(1, 4), (2, 4)])
            self.assertEqual(pathlib.Path(saved).name, 'ok.fb2.zip')
            self.assertEqual(pathlib.Path(saved).read_bytes(), b'PK\x03\x04validbook')

    def test_download_book_exhausts_retries(self) -> None:
        client = OPDSClient(max_retries=3, retry_delay=0)
        err = urllib.error.HTTPError(
            'https://flibusta.site/b/1/download', 503, 'Busy', {}, None
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(client._opener, 'open', side_effect=[err, err, err]):
                with self.assertRaises(OPDSError):
                    client.download_book('https://flibusta.site/b/1/download', dest_dir=tmp)

    def test_fetch_feed_retries_on_transient_error(self) -> None:
        client = OPDSClient(max_retries=3, retry_delay=0)
        err = urllib.error.HTTPError(
            'https://flibusta.site/opds', 503, 'Busy', {}, None
        )
        ok_resp = _FakeHTTPResponse(ROOT_FEED_XML, 'https://flibusta.site/opds')
        retries_seen: list[tuple[int, int]] = []
        with patch.object(client._opener, 'open', side_effect=[err, ok_resp]):
            feed = client.fetch_feed(
                'https://flibusta.site/opds',
                on_retry=lambda attempt, total, _exc: retries_seen.append((attempt, total)),
            )
        self.assertEqual(retries_seen, [(1, 3)])
        self.assertEqual(feed.title, 'Flibusta catalog')

    def test_fetch_feed_gzip_and_deflate(self) -> None:
        client = OPDSClient(max_retries=1, retry_delay=0)
        gz_resp = _FakeHTTPResponse(
            gzip.compress(ROOT_FEED_XML),
            'https://flibusta.site/opds',
            headers={'Content-Encoding': 'gzip'},
        )
        with patch.object(client._opener, 'open', return_value=gz_resp):
            feed = client.fetch_feed('https://flibusta.site/opds')
        self.assertEqual(feed.title, 'Flibusta catalog')

        df_resp = _FakeHTTPResponse(
            zlib.compress(ROOT_FEED_XML),
            'https://flibusta.site/opds',
            headers={'Content-Encoding': 'deflate'},
        )
        with patch.object(client._opener, 'open', return_value=df_resp):
            feed = client.fetch_feed('https://flibusta.site/opds')
        self.assertEqual(feed.title, 'Flibusta catalog')

    def test_download_book_gzip_transport(self) -> None:
        client = OPDSClient(max_retries=1, retry_delay=0)
        payload = b'PK\x03\x04bookcontent'
        gz_resp = _FakeHTTPResponse(
            gzip.compress(payload),
            'https://flibusta.site/b/1/download',
            headers={
                'Content-Encoding': 'gzip',
                'Content-Type': 'application/fb2+zip',
                'Content-Disposition': 'attachment; filename="gz_book.fb2.zip"',
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(client._opener, 'open', return_value=gz_resp):
                saved = client.download_book('https://flibusta.site/b/1/download', dest_dir=tmp)
            self.assertEqual(pathlib.Path(saved).read_bytes(), payload)


if __name__ == '__main__':
    unittest.main()
