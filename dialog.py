"""Qt6 dialog for browsing OPDS catalogs and importing books into Calibre."""

from __future__ import annotations

from collections import OrderedDict
import pathlib
import tempfile
import time

from qt.core import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPixmap,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    Qt,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QThread,
    QVBoxLayout,
    QWidget,
    pyqtSignal,
)

from calibre_plugins.opds_client.config import (
    ConfigWidget,
    delete_catalog_entry,
    get_catalog_entries,
    get_saved_catalogs,
    prefs,
    save_catalog_entries,
    upsert_catalog_entry,
)
from calibre_plugins.opds_client.opds_client import (
    AcquisitionLink,
    OPDSClient,
    OPDSEntry,
    OPDSError,
    OPDSFeed,
    build_swapped_author_search_url,
)


def _make_client(max_retries: int | None = None) -> OPDSClient:
    retries = max_retries if max_retries is not None else int(prefs['max_retries'])
    return OPDSClient(
        timeout=float(prefs['timeout']),
        proxy_url=prefs['proxy_url'],
        max_retries=retries,
        retry_delay=float(prefs['retry_delay_ms']) / 1000.0,
    )


def _sort_acquisitions(acquisitions: list[AcquisitionLink]) -> list[AcquisitionLink]:
    preferred = [
        fmt.strip().lower()
        for fmt in str(prefs['preferred_formats']).split(',')
        if fmt.strip()
    ]

    def rank(acq: AcquisitionLink) -> tuple[int, str]:
        fmt = acq.format_name.lower()
        if fmt in preferred:
            return (preferred.index(fmt), fmt)
        return (len(preferred), fmt)

    return sorted(acquisitions, key=rank)


class FeedWorker(QThread):
    finished_feed = pyqtSignal(object)
    retry_notice = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, url: str, max_retries: int = 5, parent=None) -> None:
        super().__init__(parent)
        self.url = url
        self.max_retries = max_retries

    def run(self) -> None:
        try:
            def on_retry(attempt: int, total: int, _exc: Exception) -> None:
                self.retry_notice.emit(
                    f'Завантаження каталогу — спроба {attempt + 1}/{total}...'
                )

            client = _make_client(self.max_retries)
            feed = client.fetch_feed(self.url, on_retry=on_retry)
            if not feed.entries:
                swapped_url = build_swapped_author_search_url(self.url)
                if swapped_url:
                    self.retry_notice.emit("Автора не знайдено — пробую «Прізвище Ім'я»...")
                    swapped_feed = client.fetch_feed(swapped_url, on_retry=on_retry)
                    if swapped_feed.entries:
                        feed = swapped_feed
            self.finished_feed.emit(feed)
        except OPDSError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - defensive UI guard
            self.failed.emit(f'Unexpected error: {exc}')


class CoverWorker(QThread):
    finished_cover = pyqtSignal(str, bytes)

    def __init__(self, url: str, parent=None) -> None:
        super().__init__(parent)
        self.url = url

    def run(self) -> None:
        try:
            data = _make_client().fetch_bytes(self.url)
            self.finished_cover.emit(self.url, data)
        except Exception:
            pass


class DownloadWorker(QThread):
    finished_download = pyqtSignal(str, str)
    retry_notice = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, acq: AcquisitionLink, title: str, max_retries: int, parent=None) -> None:
        super().__init__(parent)
        self.acq = acq
        self.title = title
        self.max_retries = max_retries

    def run(self) -> None:
        try:
            tmp_dir = pathlib.Path(tempfile.gettempdir()) / 'calibre_opds_downloads'

            def on_retry(attempt: int, total: int, _exc: Exception) -> None:
                self.retry_notice.emit(
                    f'Завантаження «{self.title}» ({self.acq.format_name}) — спроба {attempt + 1}/{total}...'
                )

            saved_path = _make_client(self.max_retries).download_book(
                self.acq.href,
                dest_dir=tmp_dir,
                suggested_ext=self.acq.format_name,
                title=self.title,
                on_retry=on_retry,
            )
            self.finished_download.emit(saved_path, self.title)
        except OPDSError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - defensive UI guard
            self.failed.emit(f'Download failed: {exc}')


class BatchDownloadWorker(QThread):
    progress_status = pyqtSignal(int, int, str)
    book_downloaded = pyqtSignal(int, str, str)
    batch_finished = pyqtSignal(int, int, list)

    def __init__(
        self,
        items: list[tuple[int, OPDSEntry, AcquisitionLink]],
        max_retries: int,
        delay_ms: int = 1000,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.items = items
        self.max_retries = max_retries
        self.delay_ms = max(0, int(delay_ms))
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def _sleep_between_items(self) -> None:
        remaining = self.delay_ms / 1000.0
        while remaining > 0 and not self._cancelled:
            step = min(0.1, remaining)
            time.sleep(step)
            remaining -= step

    def run(self) -> None:
        tmp_dir = pathlib.Path(tempfile.gettempdir()) / 'calibre_opds_downloads'
        client = _make_client(self.max_retries)
        total = len(self.items)
        ok_count = 0
        failures: list[str] = []

        for idx, (row, entry, acq) in enumerate(self.items, start=1):
            if self._cancelled:
                break
            if idx > 1 and self.delay_ms > 0:
                self.progress_status.emit(
                    idx - 1,
                    total,
                    f'Пауза {self.delay_ms} мс перед наступною книгою...',
                )
                self._sleep_between_items()
                if self._cancelled:
                    break

            self.progress_status.emit(
                idx - 1,
                total,
                f'[{idx}/{total}] Завантаження «{entry.title}» ({acq.format_name})...',
            )

            def on_retry(attempt: int, max_att: int, _exc: Exception, _idx=idx, _title=entry.title) -> None:
                self.progress_status.emit(
                    _idx - 1,
                    total,
                    f'[{_idx}/{total}] «{_title}» — спроба {attempt + 1}/{max_att}...',
                )

            try:
                saved_path = client.download_book(
                    acq.href,
                    dest_dir=tmp_dir,
                    suggested_ext=acq.format_name,
                    title=entry.title,
                    on_retry=on_retry,
                )
                ok_count += 1
                self.book_downloaded.emit(row, saved_path, entry.title)
                self.progress_status.emit(
                    idx,
                    total,
                    f'[{idx}/{total}] Завантажено: «{entry.title}»',
                )
            except Exception as exc:
                failures.append(f'{entry.title}: {exc}')
                self.progress_status.emit(
                    idx,
                    total,
                    f'[{idx}/{total}] Не вдалося: «{entry.title}»',
                )

        self.batch_finished.emit(ok_count, total, failures)


class CatalogCheckWorker(QThread):
    checked = pyqtSignal(str, str, str)
    finished_all = pyqtSignal()

    def __init__(self, urls: list[str], max_retries: int = 2, parent=None) -> None:
        super().__init__(parent)
        self.urls = urls
        self.max_retries = max_retries
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        client = _make_client(self.max_retries)
        for url in self.urls:
            if self._cancelled:
                break
            try:
                feed = client.fetch_feed(url)
                self.checked.emit(url, feed.title, f'Працює ({len(feed.entries)} записів)')
            except Exception as exc:
                self.checked.emit(url, '', f'Помилка: {exc}')
        self.finished_all.emit()


class OPDSDialog(QDialog):
    """Main OPDS browser dialog inside Calibre."""

    def __init__(self, gui, icon=None) -> None:
        super().__init__(gui)
        self.gui = gui
        self.setWindowTitle('OPDS Client')
        if icon is not None and not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1020, 660)

        self.current_feed: OPDSFeed | None = None
        self.history: list[str] = []
        self._active_cover_url: str | None = None
        self._cover_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._cover_cache_limit = 100
        self._feed_worker: FeedWorker | None = None
        self._cover_worker: CoverWorker | None = None
        self._download_worker: DownloadWorker | None = None
        self._batch_worker: BatchDownloadWorker | None = None
        self._check_worker: CatalogCheckWorker | None = None
        self._batch_skipped_existing: list[str] = []

        self._build_ui()
        self._refresh_saved_urls()
        self.load_url(prefs['catalog_url'], push_history=False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        # Tab 1: Browse catalog
        browse_tab = QWidget(self)
        browse_layout = QVBoxLayout(browse_tab)

        # Navigation bar
        nav_row = QHBoxLayout()
        self.home_btn = QPushButton('Додому', self)
        self.back_btn = QPushButton('Назад', self)
        self.next_btn = QPushButton('Далі', self)
        self.url_combo = QComboBox(self)
        self.url_combo.setEditable(True)
        self.url_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.url_combo.addItems(get_saved_catalogs())
        self.remove_url_btn = QPushButton('✕', self)
        self.remove_url_btn.setMaximumWidth(28)
        self.remove_url_btn.setToolTip('Видалити поточну адресу зі збережених')
        self.go_btn = QPushButton('Перейти', self)
        self.settings_btn = QPushButton('Налаштування', self)

        self.back_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        nav_row.addWidget(self.home_btn)
        nav_row.addWidget(self.back_btn)
        nav_row.addWidget(self.next_btn)
        nav_row.addWidget(self.url_combo, 1)
        nav_row.addWidget(self.remove_url_btn)
        nav_row.addWidget(self.go_btn)
        nav_row.addWidget(self.settings_btn)
        browse_layout.addLayout(nav_row)

        # Search bar
        search_row = QHBoxLayout()
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText('Пошук книг або авторів...')
        self.search_btn = QPushButton('Шукати', self)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.search_btn)
        browse_layout.addLayout(search_row)

        # Main splitter: table + batch controls (left) + book details (right)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        left_widget = QWidget(self)
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(['Назва', 'Автор', 'Формати / Тип'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        left_layout.addWidget(self.table, 1)

        batch_row = QHBoxLayout()
        self.select_all_btn = QPushButton('Вибрати всі', self)
        self.clear_all_btn = QPushButton('Зняти всі', self)
        self.retries_spin = QSpinBox(self)
        self.retries_spin.setRange(1, 20)
        self.retries_spin.setValue(int(prefs['max_retries']))
        self.retries_spin.setToolTip('Кількість спроб отримання/завантаження файлу та каталогу')

        self.delay_spin = QSpinBox(self)
        self.delay_spin.setRange(0, 60000)
        self.delay_spin.setSingleStep(100)
        self.delay_spin.setSuffix(' мс')
        self.delay_spin.setValue(int(prefs['download_delay_ms']))
        self.delay_spin.setToolTip('Пауза між завантаженнями в пакетному режимі (мс)')

        self.batch_download_btn = QPushButton('Завантажити вибрані (0)', self)
        self.batch_download_btn.setEnabled(False)
        self.cancel_batch_btn = QPushButton('Скасувати', self)
        self.cancel_batch_btn.setVisible(False)

        batch_row.addWidget(self.select_all_btn)
        batch_row.addWidget(self.clear_all_btn)
        batch_row.addWidget(QLabel('Спроб:', self))
        batch_row.addWidget(self.retries_spin)
        batch_row.addWidget(QLabel('Пауза:', self))
        batch_row.addWidget(self.delay_spin)
        batch_row.addWidget(self.batch_download_btn, 1)
        batch_row.addWidget(self.cancel_batch_btn)
        left_layout.addLayout(batch_row)

        splitter.addWidget(left_widget)

        details_widget = QWidget(self)
        details_layout = QVBoxLayout(details_widget)

        top_info = QHBoxLayout()
        self.cover_label = QLabel(self)
        self.cover_label.setFixedSize(130, 190)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setStyleSheet('border: 1px solid #555; background: #222; color: #aaa;')
        self.cover_label.setText('Немає\nобкладинки')
        top_info.addWidget(self.cover_label)

        self.meta_label = QLabel(self)
        self.meta_label.setWordWrap(True)
        self.meta_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        top_info.addWidget(self.meta_label, 1)
        details_layout.addLayout(top_info)

        self.summary_edit = QTextEdit(self)
        self.summary_edit.setReadOnly(True)
        details_layout.addWidget(self.summary_edit, 1)

        related_row = QHBoxLayout()
        self.related_combo = QComboBox(self)
        self.related_btn = QPushButton('Відкрити посилання', self)
        self.related_combo.setEnabled(False)
        self.related_btn.setEnabled(False)
        related_row.addWidget(self.related_combo, 1)
        related_row.addWidget(self.related_btn)
        details_layout.addLayout(related_row)

        dl_row = QHBoxLayout()
        self.format_combo = QComboBox(self)
        self.download_btn = QPushButton('Завантажити в Calibre', self)
        self.format_combo.setEnabled(False)
        self.download_btn.setEnabled(False)
        dl_row.addWidget(QLabel('Формат:', self))
        dl_row.addWidget(self.format_combo)
        dl_row.addWidget(self.download_btn, 1)
        details_layout.addLayout(dl_row)

        splitter.addWidget(details_widget)
        splitter.setSizes([600, 400])
        browse_layout.addWidget(splitter, 1)
        self.tabs.addTab(browse_tab, 'Огляд каталогу')

        # Tab 2: Manage saved OPDS catalogs
        catalogs_tab = QWidget(self)
        cat_layout = QVBoxLayout(catalogs_tab)

        self.catalogs_table = QTableWidget(0, 3, self)
        self.catalogs_table.setHorizontalHeaderLabels(['Назва', 'URL', 'Статус'])
        self.catalogs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.catalogs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.catalogs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.catalogs_table.verticalHeader().setVisible(False)
        cat_header = self.catalogs_table.horizontalHeader()
        cat_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        cat_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        cat_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        cat_layout.addWidget(self.catalogs_table, 1)

        cat_btns = QHBoxLayout()
        self.cat_open_btn = QPushButton('Відкрити', self)
        self.cat_add_btn = QPushButton('Додати', self)
        self.cat_edit_btn = QPushButton('Редагувати', self)
        self.cat_delete_btn = QPushButton('Видалити', self)
        self.cat_check_btn = QPushButton('Перевірити', self)
        self.cat_check_all_btn = QPushButton('Перевірити всі', self)
        cat_btns.addWidget(self.cat_open_btn)
        cat_btns.addWidget(self.cat_add_btn)
        cat_btns.addWidget(self.cat_edit_btn)
        cat_btns.addWidget(self.cat_delete_btn)
        cat_btns.addStretch(1)
        cat_btns.addWidget(self.cat_check_btn)
        cat_btns.addWidget(self.cat_check_all_btn)
        cat_layout.addLayout(cat_btns)

        self.tabs.addTab(catalogs_tab, 'OPDS Каталоги')

        # Status bar
        status_row = QHBoxLayout()
        self.status_label = QLabel('Готово', self)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress.setMaximumWidth(160)
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.progress)
        root.addLayout(status_row)

        # Signals
        self.home_btn.clicked.connect(self._on_home)
        self.back_btn.clicked.connect(self._on_back)
        self.next_btn.clicked.connect(self._on_next)
        self.go_btn.clicked.connect(self._on_go)
        self.url_combo.lineEdit().returnPressed.connect(self._on_go)
        self.url_combo.activated.connect(lambda _idx: self._on_go())
        self.remove_url_btn.clicked.connect(self._on_remove_saved_url)
        self.settings_btn.clicked.connect(self._on_settings)
        self.search_btn.clicked.connect(self._on_search)
        self.search_edit.returnPressed.connect(self._on_search)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        self.table.itemChanged.connect(self._update_batch_button)
        self.select_all_btn.clicked.connect(self._on_select_all)
        self.clear_all_btn.clicked.connect(self._on_clear_all)
        self.retries_spin.valueChanged.connect(self._on_retries_changed)
        self.delay_spin.valueChanged.connect(self._on_delay_changed)
        self.batch_download_btn.clicked.connect(self._on_batch_download)
        self.cancel_batch_btn.clicked.connect(self._on_cancel_batch)
        self.related_btn.clicked.connect(self._on_open_related)
        self.download_btn.clicked.connect(self._on_download)
        self.catalogs_table.itemDoubleClicked.connect(lambda _item: self._on_cat_open())
        self.cat_open_btn.clicked.connect(self._on_cat_open)
        self.cat_add_btn.clicked.connect(self._on_cat_add)
        self.cat_edit_btn.clicked.connect(self._on_cat_edit)
        self.cat_delete_btn.clicked.connect(self._on_cat_delete)
        self.cat_check_btn.clicked.connect(self._on_cat_check_selected)
        self.cat_check_all_btn.clicked.connect(self._on_cat_check_all)

    def _set_busy(self, busy: bool, message: str = '') -> None:
        self.progress.setVisible(busy)
        if message:
            self.status_label.setText(message)
        for widget in (self.home_btn, self.go_btn, self.search_btn):
            widget.setEnabled(not busy)

    def _refresh_saved_urls(self, current_url: str = '') -> None:
        entries = get_catalog_entries()
        urls = [e['url'] for e in entries]
        self.url_combo.blockSignals(True)
        try:
            self.url_combo.clear()
            self.url_combo.addItems(urls)
            if current_url:
                self.url_combo.setEditText(current_url)
        finally:
            self.url_combo.blockSignals(False)
        self.remove_url_btn.setEnabled(len(urls) > 1)

        self.catalogs_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            name_item = QTableWidgetItem(entry['name'])
            name_item.setData(Qt.ItemDataRole.UserRole, entry)
            url_item = QTableWidgetItem(entry['url'])
            status_item = QTableWidgetItem(entry['status'])
            self.catalogs_table.setItem(row, 0, name_item)
            self.catalogs_table.setItem(row, 1, url_item)
            self.catalogs_table.setItem(row, 2, status_item)
        self.cat_delete_btn.setEnabled(len(entries) > 1)

    def _selected_catalog_entry(self) -> dict[str, str] | None:
        items = self.catalogs_table.selectedItems()
        if not items:
            return None
        row = items[0].row()
        item = self.catalogs_table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _prompt_catalog_dialog(self, title: str, name: str = '', url: str = '') -> tuple[str, str] | None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        form = QFormLayout(dlg)
        name_edit = QLineEdit(name, dlg)
        url_edit = QLineEdit(url, dlg)
        url_edit.setPlaceholderText('https://example.org/opds')
        form.addRow('Назва:', name_edit)
        form.addRow('URL:', url_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            dlg,
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return name_edit.text().strip(), url_edit.text().strip()
        return None

    def _on_cat_open(self) -> None:
        entry = self._selected_catalog_entry()
        if entry is None:
            return
        self.tabs.setCurrentIndex(0)
        self.load_url(entry['url'])

    def _on_cat_add(self) -> None:
        res = self._prompt_catalog_dialog('Додати OPDS-каталог')
        if not res:
            return
        name, url = res
        if not url:
            QMessageBox.warning(self, 'OPDS Client', 'URL не може бути порожнім.')
            return
        upsert_catalog_entry(url, name=name, status='Не перевірено')
        self._refresh_saved_urls(self.url_combo.currentText().strip())

    def _on_cat_edit(self) -> None:
        entry = self._selected_catalog_entry()
        if entry is None:
            return
        res = self._prompt_catalog_dialog('Редагувати OPDS-каталог', entry['name'], entry['url'])
        if not res:
            return
        new_name, new_url = res
        if not new_url:
            QMessageBox.warning(self, 'OPDS Client', 'URL не може бути порожнім.')
            return
        entries = get_catalog_entries()
        for item in entries:
            if item['url'] == entry['url']:
                item['name'] = new_name or item['name']
                if item['url'] != new_url:
                    item['url'] = new_url
                    item['status'] = 'Не перевірено'
                break
        save_catalog_entries(entries)
        self._refresh_saved_urls(self.url_combo.currentText().strip())

    def _on_cat_delete(self) -> None:
        entry = self._selected_catalog_entry()
        if entry is None:
            return
        delete_catalog_entry(entry['url'])
        self._refresh_saved_urls(self.url_combo.currentText().strip())

    def _start_catalog_check(self, urls: list[str]) -> None:
        if not urls:
            return
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        self.cat_check_btn.setEnabled(False)
        self.cat_check_all_btn.setEnabled(False)
        self._set_busy(True, f'Перевірка OPDS ({len(urls)})...')
        self._check_worker = CatalogCheckWorker(urls, max_retries=min(2, self.retries_spin.value()), parent=self)
        self._check_worker.checked.connect(self._on_cat_checked)
        self._check_worker.finished_all.connect(self._on_cat_check_finished)
        self._check_worker.start()

    def _on_cat_check_selected(self) -> None:
        entry = self._selected_catalog_entry()
        if entry is not None:
            self._start_catalog_check([entry['url']])

    def _on_cat_check_all(self) -> None:
        urls = [e['url'] for e in get_catalog_entries()]
        self._start_catalog_check(urls)

    def _on_cat_checked(self, url: str, feed_title: str, status: str) -> None:
        upsert_catalog_entry(url, name=feed_title, status=status)
        self._refresh_saved_urls(self.url_combo.currentText().strip())

    def _on_cat_check_finished(self) -> None:
        self._set_busy(False, 'Перевірку OPDS-каталогів завершено')
        self.cat_check_btn.setEnabled(True)
        self.cat_check_all_btn.setEnabled(True)

    def _on_remove_saved_url(self) -> None:
        url = self.url_combo.currentText().strip()
        delete_catalog_entry(url)
        self._refresh_saved_urls(self.current_feed.feed_url if self.current_feed else '')

    def load_url(self, url: str, push_history: bool = True) -> None:
        if not url:
            return
        if push_history and self.current_feed is not None:
            self.history.append(self.current_feed.feed_url)
        self.back_btn.setEnabled(bool(self.history))
        self.url_combo.setEditText(url)
        self._set_busy(True, f'Завантаження {url}...')

        self._feed_worker = FeedWorker(
            url, max_retries=self.retries_spin.value(), parent=self
        )
        self._feed_worker.retry_notice.connect(self.status_label.setText)
        self._feed_worker.finished_feed.connect(self._on_feed_loaded)
        self._feed_worker.failed.connect(self._on_feed_failed)
        self._feed_worker.start()

    def _on_feed_loaded(self, feed: OPDSFeed) -> None:
        self.current_feed = feed
        target_url = feed.start_url or feed.feed_url
        upsert_catalog_entry(
            target_url,
            name=feed.title if target_url == feed.feed_url else '',
            status=f'Працює ({len(feed.entries)} записів)' if target_url == feed.feed_url else 'Працює',
        )
        upsert_catalog_entry(
            feed.feed_url,
            name=feed.title,
            status=f'Працює ({len(feed.entries)} записів)',
        )
        self._refresh_saved_urls(feed.feed_url)
        self.setWindowTitle(f'OPDS Client — {feed.title}')
        self.next_btn.setEnabled(bool(feed.next_url))
        self.back_btn.setEnabled(bool(self.history))
        self._populate_table(feed.entries)
        self._set_busy(False, f'Завантажено: {feed.title} ({len(feed.entries)} записів)')

    def _on_feed_failed(self, error_msg: str) -> None:
        self._set_busy(False, 'Помилка завантаження')
        QMessageBox.warning(self, 'OPDS Client', error_msg)

    def _populate_table(self, entries: list[OPDSEntry]) -> None:
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            self._clear_details()
            self.table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                title_item = QTableWidgetItem(entry.title)
                title_item.setData(Qt.ItemDataRole.UserRole, entry)
                if entry.is_book:
                    title_item.setFlags(title_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    title_item.setCheckState(Qt.CheckState.Unchecked)
                author_item = QTableWidgetItem(entry.authors_text)
                kind_text = entry.formats_text if entry.is_book else 'Каталог'
                kind_item = QTableWidgetItem(kind_text)
                self.table.setItem(row, 0, title_item)
                self.table.setItem(row, 1, author_item)
                self.table.setItem(row, 2, kind_item)
        finally:
            self.table.blockSignals(False)
        self._update_batch_button()

    def _checked_book_rows(self) -> list[tuple[int, OPDSEntry]]:
        checked: list[tuple[int, OPDSEntry]] = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            entry = item.data(Qt.ItemDataRole.UserRole)
            if entry is not None and entry.is_book and item.checkState() == Qt.CheckState.Checked:
                checked.append((row, entry))
        return checked

    def _uncheck_row(self, row: int) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        self.table.blockSignals(True)
        try:
            item.setCheckState(Qt.CheckState.Unchecked)
        finally:
            self.table.blockSignals(False)
        self._update_batch_button()

    def _update_batch_button(self, *_args) -> None:
        count = len(self._checked_book_rows())
        self.batch_download_btn.setText(f'Завантажити вибрані ({count})')
        busy = self._batch_worker is not None and self._batch_worker.isRunning()
        self.batch_download_btn.setEnabled(count > 0 and not busy)

    def _on_select_all(self) -> None:
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None:
                    entry = item.data(Qt.ItemDataRole.UserRole)
                    if entry is not None and entry.is_book:
                        item.setCheckState(Qt.CheckState.Checked)
        finally:
            self.table.blockSignals(False)
        self._update_batch_button()

    def _on_clear_all(self) -> None:
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None:
                    entry = item.data(Qt.ItemDataRole.UserRole)
                    if entry is not None and entry.is_book:
                        item.setCheckState(Qt.CheckState.Unchecked)
        finally:
            self.table.blockSignals(False)
        self._update_batch_button()

    def _on_retries_changed(self, value: int) -> None:
        prefs['max_retries'] = int(value)

    def _on_delay_changed(self, value: int) -> None:
        prefs['download_delay_ms'] = int(value)

    def _clear_details(self) -> None:
        self._active_cover_url = None
        self.cover_label.setPixmap(QPixmap())
        self.cover_label.setText('Немає\nобкладинки')
        self.meta_label.setText('')
        self.summary_edit.clear()
        self.related_combo.clear()
        self.related_combo.setEnabled(False)
        self.related_btn.setEnabled(False)
        self.format_combo.clear()
        self.format_combo.setEnabled(False)
        self.download_btn.setEnabled(False)

    def _selected_entry(self) -> OPDSEntry | None:
        items = self.table.selectedItems()
        if not items:
            return None
        row = items[0].row()
        item = self.table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _on_selection_changed(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            self._clear_details()
            return

        lines = [f'<b>{entry.title}</b>']
        if entry.authors_text:
            lines.append(f'Автор: {entry.authors_text}')
        if entry.categories:
            lines.append('Жанри: ' + ', '.join(entry.categories[:5]))
        if entry.language or entry.issued:
            extra = ' | '.join(x for x in (entry.language, entry.issued) if x)
            lines.append(extra)
        self.meta_label.setText('<br>'.join(lines))
        self.summary_edit.setPlainText(entry.summary)

        # Related links
        self.related_combo.clear()
        for label, href in entry.related_links:
            self.related_combo.addItem(label, href)
        has_related = bool(entry.related_links)
        self.related_combo.setEnabled(has_related)
        self.related_btn.setEnabled(has_related)

        # Acquisition formats
        self.format_combo.clear()
        sorted_acq = _sort_acquisitions(entry.acquisitions)
        for acq in sorted_acq:
            self.format_combo.addItem(acq.format_name, acq)
        has_acq = bool(sorted_acq)
        self.format_combo.setEnabled(has_acq)
        self.download_btn.setEnabled(has_acq)

        # Cover
        self.cover_label.setPixmap(QPixmap())
        self.cover_label.setText('Немає\nобкладинки')
        self._active_cover_url = entry.cover_url
        if entry.cover_url:
            cached = self._cover_cache.get(entry.cover_url)
            if cached is not None:
                self._cover_cache.move_to_end(entry.cover_url)
                self.cover_label.setPixmap(cached)
            else:
                self.cover_label.setText('Завантаження...')
                self._cover_worker = CoverWorker(entry.cover_url, self)
                self._cover_worker.finished_cover.connect(self._on_cover_loaded)
                self._cover_worker.start()

    def _on_cover_loaded(self, url: str, data: bytes) -> None:
        pix = QPixmap()
        if pix.loadFromData(data):
            scaled = pix.scaled(
                self.cover_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._cover_cache[url] = scaled
            self._cover_cache.move_to_end(url)
            while len(self._cover_cache) > self._cover_cache_limit:
                self._cover_cache.popitem(last=False)
            if url == self._active_cover_url:
                self.cover_label.setPixmap(scaled)
        elif url == self._active_cover_url:
            self.cover_label.setText('Немає\nобкладинки')

    def closeEvent(self, event) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.cancel()
        if self._check_worker is not None and self._check_worker.isRunning():
            self._check_worker.cancel()
        for worker in (
            self._batch_worker,
            self._download_worker,
            self._feed_worker,
            self._cover_worker,
            self._check_worker,
        ):
            if worker is not None and worker.isRunning():
                worker.wait(3000)
        super().closeEvent(event)

    def _on_double_click(self, item: QTableWidgetItem) -> None:
        entry = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        if entry.nav_url and not entry.is_book:
            self.load_url(entry.nav_url)
        elif entry.is_book:
            self._on_download()

    def _on_home(self) -> None:
        self.load_url(prefs['catalog_url'])

    def _on_back(self) -> None:
        if not self.history:
            return
        prev_url = self.history.pop()
        self.load_url(prev_url, push_history=False)

    def _on_next(self) -> None:
        if self.current_feed and self.current_feed.next_url:
            self.load_url(self.current_feed.next_url)

    def _on_go(self) -> None:
        url = self.url_combo.currentText().strip()
        if url:
            self.load_url(url)

    def _on_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            return
        base_feed = self.current_feed or OPDSFeed(title='', feed_url=prefs['catalog_url'])
        search_url = _make_client().build_search_url(base_feed, query)
        self.load_url(search_url)

    def _on_open_related(self) -> None:
        href = self.related_combo.currentData()
        if href:
            self.load_url(href)

    def _on_settings(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle('Налаштування OPDS Client')
        layout = QVBoxLayout(dlg)
        cfg = ConfigWidget(dlg)
        layout.addWidget(cfg)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            dlg,
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            cfg.save_settings()
            self.retries_spin.setValue(int(prefs['max_retries']))
            self.delay_spin.setValue(int(prefs['download_delay_ms']))

    def _book_exists_in_library(self, entry: OPDSEntry) -> bool:
        try:
            from calibre.ebooks.metadata.book.base import Metadata

            db = self.gui.current_db.new_api
            mi = Metadata(entry.title, entry.authors or ['Unknown'])
            return bool(db.find_identical_books(mi))
        except Exception:
            return False

    def _import_book_to_calibre(self, file_path: str) -> None:
        self.gui.iactions['Add Books'].add_filesystem_book(
            [file_path],
            allow_device=False,
            delete_after_add=[file_path],
        )

    def _on_download(self) -> None:
        entry = self._selected_entry()
        if entry is None or not entry.acquisitions:
            return
        if self._book_exists_in_library(entry):
            answer = QMessageBox.question(
                self,
                'OPDS Client',
                f'Книга «{entry.title}» вже є в бібліотеці Calibre.\nЗавантажити ще раз?',
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        acq = self.format_combo.currentData()
        if acq is None:
            return
        self.download_btn.setEnabled(False)
        self.progress.setRange(0, 0)
        self._set_busy(True, f'Завантаження «{entry.title}» ({acq.format_name})...')

        self._download_worker = DownloadWorker(
            acq, entry.title, max_retries=self.retries_spin.value(), parent=self
        )
        self._download_worker.retry_notice.connect(self.status_label.setText)
        self._download_worker.finished_download.connect(self._on_download_finished)
        self._download_worker.failed.connect(self._on_download_failed)
        self._download_worker.start()

    def _on_download_finished(self, file_path: str, title: str) -> None:
        self._set_busy(False, f'Імпорт у Calibre: {title}')
        self.download_btn.setEnabled(True)
        try:
            self._import_book_to_calibre(file_path)
            self.status_label.setText(f'Додано до бібліотеки: {title}')
        except Exception as exc:
            QMessageBox.warning(self, 'OPDS Client', f'Файл завантажено ({file_path}), але імпорт не вдався: {exc}')

    def _on_download_failed(self, error_msg: str) -> None:
        self._set_busy(False, 'Помилка завантаження книги')
        self.download_btn.setEnabled(True)
        QMessageBox.warning(self, 'OPDS Client', error_msg)

    def _on_batch_download(self) -> None:
        checked = self._checked_book_rows()
        if not checked:
            return

        items: list[tuple[int, OPDSEntry, AcquisitionLink]] = []
        self._batch_skipped_existing = []
        for row, entry in checked:
            if self._book_exists_in_library(entry):
                self._batch_skipped_existing.append(entry.title)
                self._uncheck_row(row)
                continue
            sorted_acq = _sort_acquisitions(entry.acquisitions)
            if sorted_acq:
                items.append((row, entry, sorted_acq[0]))

        if not items:
            skipped_count = len(self._batch_skipped_existing)
            msg = f'Усі вибрані книги вже є в бібліотеці Calibre (пропущено: {skipped_count}).'
            self.status_label.setText(msg)
            QMessageBox.information(self, 'OPDS Client', msg)
            return

        self.progress.setRange(0, len(items))
        self.progress.setValue(0)
        self._set_busy(True, f'Пакетне завантаження: 0/{len(items)}...')
        self.batch_download_btn.setEnabled(False)
        self.select_all_btn.setEnabled(False)
        self.clear_all_btn.setEnabled(False)
        self.download_btn.setEnabled(False)
        self.cancel_batch_btn.setVisible(True)
        self.cancel_batch_btn.setEnabled(True)

        self._batch_worker = BatchDownloadWorker(
            items,
            max_retries=self.retries_spin.value(),
            delay_ms=self.delay_spin.value(),
            parent=self,
        )
        self._batch_worker.progress_status.connect(self._on_batch_progress)
        self._batch_worker.book_downloaded.connect(self._on_batch_book_downloaded)
        self._batch_worker.batch_finished.connect(self._on_batch_finished)
        self._batch_worker.start()

    def _on_cancel_batch(self) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.cancel()
            self.cancel_batch_btn.setEnabled(False)
            self.status_label.setText('Скасування пакетного завантаження...')

    def _on_batch_progress(self, current: int, total: int, message: str) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.status_label.setText(message)

    def _on_batch_book_downloaded(self, row: int, file_path: str, title: str) -> None:
        try:
            self._import_book_to_calibre(file_path)
            self._uncheck_row(row)
        except Exception as exc:
            self.status_label.setText(f'Помилка імпорту «{title}»: {exc}')

    def _on_batch_finished(self, ok_count: int, total: int, failures: list) -> None:
        self.progress.setRange(0, 0)
        skipped_count = len(self._batch_skipped_existing)
        summary = f'Пакетне завантаження завершено: {ok_count} із {total} додано в Calibre'
        if skipped_count:
            summary += f' (вже в бібліотеці: {skipped_count})'
        self._set_busy(False, summary)
        self.select_all_btn.setEnabled(True)
        self.clear_all_btn.setEnabled(True)
        self.cancel_batch_btn.setVisible(False)
        self._update_batch_button()
        if self._selected_entry() and self._selected_entry().is_book:
            self.download_btn.setEnabled(True)

        if failures:
            details = '\n'.join(f'• {item}' for item in failures[:15])
            if len(failures) > 15:
                details += f'\n... та ще {len(failures) - 15}'
            extra = f'\nПропущено (вже є в бібліотеці): {skipped_count}' if skipped_count else ''
            QMessageBox.warning(
                self,
                'OPDS Client — підсумок пакетного завантаження',
                f'Додано в Calibre: {ok_count} із {total}.{extra}\n\nНе вдалося завантажити:\n{details}',
            )
