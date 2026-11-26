# Calibre OPDS Client (Calibre 6–9)

[Українська](#українська) | [English](#english)

---

<a id="українська"></a>
## Українська

Плагін для **Calibre 6.x–9.x** (Python 3 / Qt6), який дозволяє переглядати зовнішні каталоги формату **OPDS 1.2**, шукати книги, пакетно завантажувати їх із повторними спробами та автоматично імпортувати у бібліотеку Calibre.

### Можливості
- **Навігація по OPDS 1.2 (Atom XML):** перегляд розділів, пагінація («Далі» / «Назад»), історія переходів, кнопка «Додому», перехід за пов’язаними посиланнями (`related` — усі книги автора, серії тощо).
- **Окрема вкладка «OPDS Каталоги»:**
  - Збереження списку каталогів (`Назва`, `URL`, `Статус`).
  - Додавання, редагування, видалення, швидке відкриття подвійним кліком.
  - Фонова перевірка доступності одного або всіх каталогів («Перевірити» / «Перевірити всі») з автоматичним підтягуванням назви та статусу.
  - Автоматичне збереження робочих каталогів при успішному завантаженні.
- **Пошук (OpenSearch):**
  - Пошук через шаблон `<link rel="search" type="application/atom+xml">` (з fallback на `/opds/search?searchTerm=...`).
  - Автоматичний fallback для пошуку авторів (`searchType=authors`): якщо запит із двох слів (`Ім'я Прізвище`) повертає 0 результатів, плагін автоматично повторює пошук у зворотному порядку (`Прізвище Ім'я`).
- **Перегляд книги та вибір формату:**
  - Завантаження обкладинки у фоні з **LRU-кешем у пам’яті** (до 100 останніх обкладинок).
  - Метадані, очищена від HTML-тегів анотація, список доступних форматів (`fb2.zip`, `epub`, `mobi`, `fb2`, `pdf`, `djvu`, `rtf`, `txt`), відсортований за вашим пріоритетом.
- **Пакетне завантаження та захист від дублікатів:**
  - Чекбокси для книг у таблиці, кнопки «Вибрати всі» / «Зняти всі», кнопка «Скасувати».
  - **Перевірка наявності в бібліотеці Calibre** (`find_identical_books`) перед стартом завантаження: у пакетному режимі книги, що вже є в бібліотеці, пропускаються без завантаження; в одиничному режимі виводиться підтвердження.
  - **Автоматичне зняття галочки** з рядка одразу після успішного завантаження та імпорту в Calibre.
- **Стійкість до збоїв і продуктивність:**
  - Повторні спроби (`max_retries`) застосовуються і до читання каталогів, і до скачування книг.
  - Захист від заглушок: якщо сервер повертає порожній файл або `text/html` / `application/xhtml+xml` замість книги, спроба вважається невдалою і повторюється.
  - Чіткі повідомлення при порожньому/обірваному OPDS XML.
  - Підтримка HTTP-стиснення **`gzip` та `deflate`** (`Accept-Encoding: gzip, deflate`), потоковий запис файлів блоками по 64 КБ, автоматичне видалення тимчасових файлів після імпорту (`delete_after_add`) та коректне завершення `QThread` при закритті вікна.

### Налаштування та параметри
Усі параметри доступні через **Параметри → Плагіни → Налаштувати плагін** або кнопку **Налаштування** у вікні плагіна (частина параметрів винесена прямо під таблицю для швидкої зміни):

| Параметр | Ключ у `JSONConfig` | За замовчуванням | Опис |
| :--- | :--- | :--- | :--- |
| **OPDS Catalog URL** | `catalog_url` | `https://standardebooks.org/feeds/opds` | Стартовий URL каталогу (кнопка «Додому»). |
| **Preferred formats** | `preferred_formats` | `fb2.zip, epub, mobi, fb2, pdf` | Пріоритет форматів через кому (перший доступний обирається в пакетному режимі). |
| **HTTP/HTTPS Proxy** | `proxy_url` | *(порожньо)* | Адреса HTTP/HTTPS-проксі (наприклад, `http://127.0.0.1:8080`). |
| **Network timeout** | `timeout` | `20` с (`5–120`) | Максимальний час очікування відповіді на один HTTP-запит. |
| **Download retries** («Спроб») | `max_retries` | `5` (`1–20`) | Кількість спроб при збоях мережі, порожніх файлах або HTML-заглушках (діє для книг і каталогів). |
| **Retry delay** | `retry_delay_ms` | `1000` мс (`0–60000`) | Пауза перед повторною спробою запиту. |
| **Delay between downloads** («Пауза») | `download_delay_ms` | `1000` мс (`0–60000`) | Пауза між завантаженнями книг у пакетному режимі. |

### Тонкощі роботи
- **Проксі:** використовується стандартний `urllib.request.ProxyHandler`, який підтримує **HTTP/HTTPS-проксі**. Якщо потрібен SOCKS5 (наприклад, Tor), використовуйте локальний HTTP-проксі міст (на кшталт `privoxy` або `http-proxy-to-socks`).
- **Перевірка дублікатів:** використовує вбудований механізм Calibre `Cache.find_identical_books(Metadata(title, authors))`. Якщо книга вже присутня в активній бібліотеці, пакетний режим пропускає її та знімає галочку.
- **Списки каталогів:** пошукові та сторінкові URL (`searchTerm=`, `pageNumber=`, `page=`, `query=`, `q=`) автоматично відфільтровуються і не засмічують вкладку «OPDS Каталоги».

### Чим вирізняється від аналогів (`OPDS Reader`, старі `opds-store` плагіни)
1. **Сумісність із Calibre 6–9 (Python 3 + Qt6):** використовує `qt.core` і чисту стандартну бібліотеку Python без застарілих імпортів `PyQt5` чи зовнішніх залежностей.
2. **Надійні повторні спроби та перевірка контенту:** не падає з першого обриву або HTML-заглушки сервера, повторює запити як для файлів книг, так і для каталогів.
3. **Пакетний режим із захистом від дублікатів:** галочки, контрольована пауза в мс, пропуск уже наявних книг у бібліотеці та автоматичне зняття галочки після успішного імпорту.
4. **Менеджер OPDS-каталогів:** окрема вкладка з редагуванням та масовою перевіркою працездатності каталогів.
5. **Оптимізація:** `gzip`/`deflate`-декомпресія XML і файлів, кеш обкладинок, потокове скачування.

### Встановлення на різних системах

#### 1. Збірка архіву (потрібен Python 3)
```bash
git clone https://github.com/andysu/calibre-6-9-opds.git
cd calibre-6-9-opds
python3 build.py
```
Готовий архів з’явиться у `dist/calibre-opds-client.zip`.

#### 2. Встановлення через інтерфейс Calibre (macOS / Windows / Linux)
1. Відкрийте **Calibre → Параметри (`Preferences`) → Плагіни (`Plugins`)**.
2. Натисніть **Завантажити плагін з файлу (`Load plugin from file`)** та оберіть `dist/calibre-opds-client.zip`.
3. Перезапустіть Calibre.
4. Якщо кнопка **OPDS Client** не з’явилася на панелі автоматично: **Параметри → Панель інструментів та меню → Головна панель інструментів** → перенесіть **OPDS Client** праворуч → **Застосувати**.

#### 3. Встановлення через термінал
- **macOS:**
  ```bash
  /Applications/calibre.app/Contents/MacOS/calibre-customize -a dist/calibre-opds-client.zip
  ```
- **Windows (Command Prompt / PowerShell):**
  ```powershell
  "C:\Program Files\Calibre2\calibre-customize.exe" -a dist\calibre-opds-client.zip
  ```
- **Linux:**
  ```bash
  calibre-customize -a dist/calibre-opds-client.zip
  ```

### Тестування
```bash
python3 -m unittest discover -s tests -v
```

---

<a id="english"></a>
## English

A **Calibre 6.x–9.x** plugin (Python 3 / Qt6) for browsing external **OPDS 1.2** catalogs, searching books, batch-downloading with configurable retries, and importing directly into your active Calibre library.

### Features
- **OPDS 1.2 (Atom XML) browsing:** category/subsection navigation, `next`/`previous` pagination, browsing history (`Back` / `Home`), and `related` links (all books by author, series, etc.).
- **Dedicated "OPDS Catalogs" tab:**
  - Persistent list of catalogs (`Name`, `URL`, `Status`).
  - Add, edit, delete, and double-click to open.
  - Background availability & XML validation check for one or all catalogs, automatically updating catalog titles and status.
  - Automatic saving of working catalog URLs when loaded successfully.
- **OpenSearch support:**
  - Uses `<link rel="search" type="application/atom+xml">` templates (with fallback to `/opds/search?searchTerm=...`).
  - Automatic 2-word author search fallback: when `searchType=authors` with `First Last` returns 0 entries, the plugin automatically retries with `Last First`.
- **Book details & format priority:**
  - Background cover loading with an in-memory **LRU cache** (up to 100 covers).
  - Metadata view, HTML-stripped summary, and format selector sorted by your `preferred_formats` (`fb2.zip, epub, mobi, fb2, pdf`).
- **Batch download & deduplication:**
  - Checkboxes on book rows, "Select all" / "Clear all", and "Cancel" during active queues.
  - **Pre-download library check** via Calibre's `find_identical_books`: batch mode skips books already present in your library; single-book mode asks for confirmation.
  - **Auto-uncheck** on each row immediately after successful download and import into Calibre.
- **Resilience & performance:**
  - Configurable retries (`max_retries`) for both catalog feeds and book downloads.
  - Rejects empty responses and `text/html` / `application/xhtml+xml` error stubs during book downloads and retries automatically.
  - Clear error reporting for empty or truncated OPDS XML responses.
  - **`gzip` and `deflate`** HTTP transport decompression, 64 KB streaming file writes, automatic temporary file cleanup (`delete_after_add`), and clean `QThread` shutdown on dialog close.

### Settings & Configuration
All options can be configured under **Preferences → Plugins → Customize plugin** or via the **Settings** button in the plugin dialog (retries and inter-download delay are also directly editable below the book table):

| Setting | `JSONConfig` key | Default | Description |
| :--- | :--- | :--- | :--- |
| **OPDS Catalog URL** | `catalog_url` | `https://standardebooks.org/feeds/opds` | Default root URL for the Home button. |
| **Preferred formats** | `preferred_formats` | `fb2.zip, epub, mobi, fb2, pdf` | Comma-separated format priority (first match is used in batch mode). |
| **HTTP/HTTPS Proxy** | `proxy_url` | *(empty)* | Optional HTTP/HTTPS proxy URL (e.g. `http://127.0.0.1:8080`). |
| **Network timeout** | `timeout` | `20` s (`5–120`) | Per-request network timeout in seconds. |
| **Download retries** | `max_retries` | `5` (`1–20`) | Number of attempts on network errors, empty files, or HTML stubs (applies to both feeds and books). |
| **Retry delay** | `retry_delay_ms` | `1000` ms (`0–60000`) | Delay before retrying a failed request. |
| **Delay between downloads** | `download_delay_ms` | `1000` ms (`0–60000`) | Pause between consecutive book downloads in batch mode. |

### Technical Notes & Nuances
- **Proxy support:** uses Python's standard `urllib.request.ProxyHandler`, which supports **HTTP/HTTPS** proxies. If you need SOCKS5 (e.g., Tor), point `proxy_url` to a local HTTP proxy bridge (such as `privoxy` or `http-proxy-to-socks`).
- **Duplicate detection:** uses Calibre's native `Cache.find_identical_books(Metadata(title, authors))` against the active library before downloading.
- **Catalog list hygiene:** search and pagination URLs (`searchTerm=`, `pageNumber=`, `page=`, `query=`, `q=`) are filtered out automatically so they do not clutter the "OPDS Catalogs" tab.

### How It Differs from Alternatives (`OPDS Reader`, legacy `opds-store` plugins)
1. **Modern Calibre 6–9 compatibility:** built on `qt.core` and Python 3 stdlib with no legacy `PyQt5` imports or external dependencies.
2. **Built-in retry & content validation:** handles flaky servers by retrying both catalog fetches and book downloads, rejecting HTML error pages disguised as book downloads.
3. **Smart batch mode:** row checkboxes, configurable inter-download delay in ms, library duplicate pre-check, and automatic unchecking after import.
4. **Catalog manager tab:** add, edit, delete, and health-check OPDS endpoints in one place.
5. **Performance:** `gzip`/`deflate` decompression, in-memory cover caching, and streaming downloads.

### Installation Across Platforms

#### 1. Build the plugin archive (requires Python 3)
```bash
git clone https://github.com/andysu/calibre-6-9-opds.git
cd calibre-6-9-opds
python3 build.py
```
This creates `dist/calibre-opds-client.zip`.

#### 2. Install via Calibre GUI (macOS / Windows / Linux)
1. Open **Calibre → Preferences → Plugins**.
2. Click **Load plugin from file** and select `dist/calibre-opds-client.zip`.
3. Restart Calibre.
4. If the **OPDS Client** button does not appear automatically: **Preferences → Toolbars & menus → The main toolbar** → move **OPDS Client** to the right → **Apply**.

#### 3. Install via CLI
- **macOS:**
  ```bash
  /Applications/calibre.app/Contents/MacOS/calibre-customize -a dist/calibre-opds-client.zip
  ```
- **Windows (Command Prompt / PowerShell):**
  ```powershell
  "C:\Program Files\Calibre2\calibre-customize.exe" -a dist\calibre-opds-client.zip
  ```
- **Linux:**
  ```bash
  calibre-customize -a dist/calibre-opds-client.zip
  ```

### Running Tests
```bash
python3 -m unittest discover -s tests -v
```
