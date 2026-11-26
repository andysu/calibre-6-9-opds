"""Persistent configuration and settings widget for Calibre OPDS Client."""

from __future__ import annotations

import urllib.parse

from calibre.utils.config import JSONConfig
from qt.core import QFormLayout, QLineEdit, QSpinBox, QWidget

prefs = JSONConfig('plugins/opds_client')
prefs.defaults['catalog_url'] = 'https://standardebooks.org/feeds/opds'
prefs.defaults['saved_catalogs'] = [
    {
        'name': 'Standard Ebooks',
        'url': 'https://standardebooks.org/feeds/opds',
        'status': 'Не перевірено',
    }
]
prefs.defaults['preferred_formats'] = 'fb2.zip, epub, mobi, fb2, pdf'
prefs.defaults['proxy_url'] = ''
prefs.defaults['timeout'] = 20
prefs.defaults['max_retries'] = 5
prefs.defaults['retry_delay'] = 1.5
prefs.defaults['retry_delay_ms'] = 1000
prefs.defaults['download_delay_ms'] = 1000

_TRANSIENT_QUERY_KEYS = {'searchterm', 'searchterms', 'pagenumber', 'page', 'query', 'q'}


def is_catalog_url_saveable(url: str) -> bool:
    clean = (url or '').strip()
    if not clean:
        return False
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return False
    query_keys = {k.lower() for k, _ in urllib.parse.parse_qsl(parsed.query)}
    return not bool(query_keys & _TRANSIENT_QUERY_KEYS)


def _default_name_for_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return parsed.netloc or url


def get_catalog_entries() -> list[dict[str, str]]:
    raw = list(prefs['saved_catalogs'] or [])
    result: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            url = str(item.get('url') or '').strip()
            name = str(item.get('name') or '').strip()
            status = str(item.get('status') or 'Не перевірено').strip()
        else:
            url = str(item).strip()
            name = ''
            status = 'Не перевірено'
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        result.append(
            {
                'name': name or _default_name_for_url(url),
                'url': url,
                'status': status or 'Не перевірено',
            }
        )
    if not result:
        default_url = str(prefs['catalog_url']).strip() or 'https://standardebooks.org/feeds/opds'
        result.append(
            {
                'name': _default_name_for_url(default_url),
                'url': default_url,
                'status': 'Не перевірено',
            }
        )
    return result


def save_catalog_entries(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        url = str(entry.get('url') or '').strip()
        if not url or url in seen:
            continue
        seen.add(url)
        name = str(entry.get('name') or '').strip() or _default_name_for_url(url)
        status = str(entry.get('status') or 'Не перевірено').strip()
        cleaned.append({'name': name, 'url': url, 'status': status})
    prefs['saved_catalogs'] = cleaned
    return cleaned


def upsert_catalog_entry(
    url: str,
    name: str = '',
    status: str = '',
    max_items: int = 30,
) -> list[dict[str, str]]:
    clean_url = (url or '').strip()
    entries = get_catalog_entries()
    if not is_catalog_url_saveable(clean_url):
        return entries
    for entry in entries:
        if entry['url'] == clean_url:
            if name.strip():
                entry['name'] = name.strip()
            if status.strip():
                entry['status'] = status.strip()
            return save_catalog_entries(entries)
    entries.append(
        {
            'name': name.strip() or _default_name_for_url(clean_url),
            'url': clean_url,
            'status': status.strip() or 'Не перевірено',
        }
    )
    if len(entries) > max_items:
        entries = entries[-max_items:]
    return save_catalog_entries(entries)


def delete_catalog_entry(url: str) -> list[dict[str, str]]:
    clean_url = (url or '').strip()
    entries = get_catalog_entries()
    if len(entries) <= 1:
        return entries
    filtered = [e for e in entries if e['url'] != clean_url]
    return save_catalog_entries(filtered)


def get_saved_catalogs() -> list[str]:
    return [entry['url'] for entry in get_catalog_entries()]


def add_saved_catalog(url: str, max_items: int = 30) -> list[str]:
    return [e['url'] for e in upsert_catalog_entry(url, max_items=max_items)]


def remove_saved_catalog(url: str) -> list[str]:
    return [e['url'] for e in delete_catalog_entry(url)]


class ConfigWidget(QWidget):
    """Settings widget shown in Preferences -> Plugins -> Customize."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QFormLayout(self)

        self.url_edit = QLineEdit(prefs['catalog_url'], self)
        self.url_edit.setPlaceholderText('https://example.org/opds')
        layout.addRow('OPDS Catalog URL:', self.url_edit)

        self.formats_edit = QLineEdit(prefs['preferred_formats'], self)
        self.formats_edit.setPlaceholderText('fb2.zip, epub, mobi, fb2, pdf')
        layout.addRow('Preferred formats (comma-separated):', self.formats_edit)

        self.proxy_edit = QLineEdit(prefs['proxy_url'], self)
        self.proxy_edit.setPlaceholderText('http://127.0.0.1:8080 (optional)')
        layout.addRow('HTTP/HTTPS Proxy:', self.proxy_edit)

        self.timeout_spin = QSpinBox(self)
        self.timeout_spin.setRange(5, 120)
        self.timeout_spin.setValue(int(prefs['timeout']))
        self.timeout_spin.setSuffix(' s')
        layout.addRow('Network timeout:', self.timeout_spin)

        self.retries_spin = QSpinBox(self)
        self.retries_spin.setRange(1, 20)
        self.retries_spin.setValue(int(prefs['max_retries']))
        layout.addRow('Download retries:', self.retries_spin)

        self.retry_delay_spin = QSpinBox(self)
        self.retry_delay_spin.setRange(0, 60000)
        self.retry_delay_spin.setSingleStep(100)
        self.retry_delay_spin.setValue(int(prefs['retry_delay_ms']))
        self.retry_delay_spin.setSuffix(' ms')
        layout.addRow('Retry delay:', self.retry_delay_spin)

        self.download_delay_spin = QSpinBox(self)
        self.download_delay_spin.setRange(0, 60000)
        self.download_delay_spin.setSingleStep(100)
        self.download_delay_spin.setValue(int(prefs['download_delay_ms']))
        self.download_delay_spin.setSuffix(' ms')
        layout.addRow('Delay between downloads:', self.download_delay_spin)

    def save_settings(self) -> None:
        url = self.url_edit.text().strip()
        if url:
            prefs['catalog_url'] = url
        prefs['preferred_formats'] = self.formats_edit.text().strip() or prefs.defaults['preferred_formats']
        prefs['proxy_url'] = self.proxy_edit.text().strip()
        prefs['timeout'] = self.timeout_spin.value()
        prefs['max_retries'] = self.retries_spin.value()
        prefs['retry_delay_ms'] = self.retry_delay_spin.value()
        prefs['download_delay_ms'] = self.download_delay_spin.value()
