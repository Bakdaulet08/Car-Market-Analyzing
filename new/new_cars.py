from __future__ import annotations

import argparse
import html
import logging
import random
import re
import time
from dataclasses import asdict, dataclass
from typing import Iterable, Optional
from urllib.parse import urljoin

import pandas as pd
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

# Segment settings

SEGMENT_KEY = "new_cars"
SEGMENT_LABEL = "New cars"
LISTING_URL = "https://car.kz/cars/"
OUTPUT_CSV = "new_cars.csv"
TARGET_RECORDS = 500
START_ID = 1
MAX_PAGES = 80
RESERVE_FACTOR = 2.0


MAX_NEW_CATALOG_LINKS = 900  # kept only for unused legacy helper compatibility

LISTING_DELAY = (1.0, 2.2)
DETAIL_DELAY = (0.8, 1.8)
NEW_PAGE_DELAY = (0.6, 1.4)
CHECKPOINT_EVERY = 10

BUDGET_PRICE_FROM = 2_000_000
BUDGET_PRICE_TO = 6_000_000

OUTPUT_COLUMNS = [
    "car_id",
    "brand",
    "model",
    "year",
    "generation",
    "price",
    "color",
    "body_type",
    "mileage",
    "gearbox",
    "eng_displacement",
    "steering_wheel_side",
    "drive_in_car",
    "city",
    "cleared_customs_in_KZ",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("car")


@dataclass
class CarRecord:
    car_id: Optional[int] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    year: Optional[int] = None
    generation: Optional[str] = None
    price: Optional[int] = None
    color: Optional[str] = None
    body_type: Optional[str] = None
    mileage: Optional[int] = None
    gearbox: Optional[str] = None
    eng_displacement: Optional[float] = None
    steering_wheel_side: Optional[str] = None
    drive_in_car: Optional[str] = None
    city: Optional[str] = None
    cleared_customs_in_KZ: Optional[str] = None

    # Internal fields. Not written to CSV.
    source_url: Optional[str] = None
    source_car_id: Optional[str] = None
    is_new_car: bool = False


def make_driver(headless: bool = False) -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--window-size=1440,1100")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
    if headless:
        opts.add_argument("--headless=new")

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=opts)
    driver.set_page_load_timeout(45)
    return driver


def rand_sleep(bounds: tuple[float, float]) -> None:
    time.sleep(random.uniform(bounds[0], bounds[1]))


def dismiss_popups(driver: webdriver.Chrome) -> None:
    selectors = [
        "button[data-name='cookie-accept']",
        "button.btn-cookie",
        ".cookies button",
        ".modal__close",
        "button[aria-label='Close']",
        "button[aria-label='Закрыть']",
    ]
    for selector in selectors:
        try:
            element = driver.find_element(By.CSS_SELECTOR, selector)
            if element.is_displayed():
                element.click()
                time.sleep(0.3)
        except Exception:
            pass


def scroll_to_bottom(driver: webdriver.Chrome) -> None:
    for _ in range(5):
        driver.execute_script("window.scrollBy(0, 900);")
        time.sleep(0.35)
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    time.sleep(0.8)


def clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value or None


def safe_text(driver: webdriver.Chrome, selectors: Iterable[str]) -> str:
    for selector in selectors:
        try:
            txt = driver.find_element(By.CSS_SELECTOR, selector).text.strip()
            if txt:
                return txt
        except NoSuchElementException:
            continue
    return ""


def parse_int_from_text(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    digits = re.sub(r"[^0-9]", "", raw)
    return int(digits) if digits else None


def parse_price(raw: Optional[str]) -> Optional[int]:
    return parse_int_from_text(raw)


def parse_mileage(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    low = raw.lower()
    if any(word in low for word in ["без пробега", "новый", "новая", "new"]):
        return 0
    return parse_int_from_text(raw)


def parse_engine(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    matches = re.findall(r"\d+(?:[,.]\d+)?", raw)
    for item in matches:
        value = float(item.replace(",", "."))
        if 0.1 <= value <= 9.9:
            return value
    for item in matches:
        value = int(float(item.replace(",", ".")))
        if 600 <= value <= 8000:
            return round(value / 1000, 1)
    return None


def extract_car_id(url: str) -> Optional[str]:
    patterns = [r"/a/show/(\d+)", r"/(\d+)(?:\.html)?/?$"]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def is_car_detail_url(url: str) -> bool:
    if not url:
        return False
    url = url.split("#", 1)[0]
    return bool(
        re.search(r"car\.kz/a/show/\d+", url)
        or re.search(r"car\.kz/cars/.+?/\d+(?:\.html)?/?(?:\?.*)?$", url)
    )


def normalize_detail_url(base_url: str, href: str) -> Optional[str]:
    if not href:
        return None
    url = urljoin(base_url, html.unescape(href)).split("#", 1)[0]
    if not is_car_detail_url(url):
        return None
    return url.split("?", 1)[0]


def extract_detail_urls_from_html(base_url: str, page_source: str, seen: set[str]) -> list[str]:
    page_urls: list[str] = []
    patterns = [
        r"https?://car\.kz/a/show/\d+(?:\?[^\"'<>\s]*)?",
        r"/a/show/\d+(?:\?[^\"'<>\s]*)?",
        r"https?://car\.kz/cars/[^\"'<>\s]+?/\d+(?:\.html)?/?(?:\?[^\"'<>\s]*)?",
        r"/cars/[^\"'<>\s]+?/\d+(?:\.html)?/?(?:\?[^\"'<>\s]*)?",
    ]
    for pattern in patterns:
        for raw in re.findall(pattern, page_source):
            normalized = normalize_detail_url(base_url, raw)
            if normalized and normalized not in seen:
                seen.add(normalized)
                page_urls.append(normalized)
    return page_urls


def collect_detail_urls_from_current_page(driver: webdriver.Chrome, page_url: str, seen: set[str]) -> list[str]:
    page_urls: list[str] = []
    for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
        href = anchor.get_attribute("href") or ""
        normalized = normalize_detail_url(page_url, href)
        if normalized and normalized not in seen:
            seen.add(normalized)
            page_urls.append(normalized)

    try:
        page_urls.extend(extract_detail_urls_from_html(page_url, driver.page_source, seen))
    except Exception:
        pass

    return page_urls


def is_new_catalog_url(url: str) -> bool:
    if not url:
        return False
    clean = urljoin("https://car.kz/", html.unescape(url)).split("#", 1)[0].split("?", 1)[0]
    clean = clean.rstrip("/") + "/"
    if not clean.startswith("https://car.kz/cars/new/"):
        return False
    if clean == "https://car.kz/cars/new/":
        return False
    blocked_parts = [
        "/reviews/",
        "/history/",
        "/parts/",
        "/services/",
        "/maps/",
        "/search/",
        "/login/",
    ]
    return not any(part in clean for part in blocked_parts)


def normalize_new_catalog_url(base_url: str, href: str) -> Optional[str]:
    if not href:
        return None
    url = urljoin(base_url, html.unescape(href)).split("#", 1)[0]
    if not is_new_catalog_url(url):
        return None
    return url.split("?", 1)[0].rstrip("/") + "/"


def collect_new_catalog_urls_from_current_page(driver: webdriver.Chrome, page_url: str, seen: set[str]) -> list[str]:
    urls: list[str] = []
    for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
        href = anchor.get_attribute("href") or ""
        normalized = normalize_new_catalog_url(page_url, href)
        if normalized and normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)

    # HTML fallback.
    try:
        for raw in re.findall(r"(?:https?://car\.kz)?/cars/new/[^\"'<>\s]+/", driver.page_source):
            normalized = normalize_new_catalog_url(page_url, raw)
            if normalized and normalized not in seen:
                seen.add(normalized)
                urls.append(normalized)
    except Exception:
        pass
    return urls


def paginate_url(base_url: str, page: int) -> str:
    if page <= 1:
        return base_url
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}page={page}"


def parse_title(title: str) -> tuple[Optional[str], Optional[str], Optional[int]]:
    title = clean_text(title) or ""
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", title)
    year = int(year_match.group(1)) if year_match else None

    title_without_year = re.sub(r"\b(19\d{2}|20\d{2})\b", " ", title)
    title_without_year = re.sub(r"\bг\.?$", " ", title_without_year, flags=re.IGNORECASE)
    title_without_year = title_without_year.replace(",", " ")
    title_without_year = re.sub(r"\s+", " ", title_without_year).strip()

    words = title_without_year.split()
    if not words:
        return None, None, year
    brand = words[0]
    model = " ".join(words[1:]) if len(words) > 1 else None
    return clean_text(brand), clean_text(model), year


def normalize_drive(raw: Optional[str]) -> Optional[str]:
    raw = clean_text(raw)
    if not raw:
        return None
    low = raw.lower()
    if any(token in low for token in ["перед", "front", "fwd"]):
        return "Передний"
    if any(token in low for token in ["зад", "rear", "rwd"]):
        return "Задний"
    if any(token in low for token in ["полн", "4wd", "awd", "full"]):
        return "Полный"
    return raw


def normalize_customs(raw: Optional[str]) -> Optional[str]:
    raw = clean_text(raw)
    if not raw:
        return None
    low = raw.lower()
    if any(token in low for token in ["не растамож", "нет", "no", "жок", "жоқ"]):
        return "Нет"
    if any(token in low for token in ["растаможен", "растаможено", "да", "yes", "иә", "иа"]):
        return "Да"
    return raw


def build_specs(driver: webdriver.Chrome) -> dict[str, str]:
    specs: dict[str, str] = {}

    # dt/dd pairs.
    try:
        dts = driver.find_elements(By.CSS_SELECTOR, "dl dt, .offer__parameters dt, .offer__params dt")
        dds = driver.find_elements(By.CSS_SELECTOR, "dl dd, .offer__parameters dd, .offer__params dd")
        for dt, dd in zip(dts, dds):
            key = clean_text(dt.text)
            value = clean_text(dd.text)
            if key and value:
                specs[key.lower()] = value
    except Exception:
        pass

    # List / row pairs.
    selectors = [
        "ul.offer__parameters li",
        "ul.offer__params li",
        ".offer__parameters li",
        ".offer__params li",
        ".offer__info-item",
        "li.offer__info-item",
        ".a-parameters__item",
        ".offer__parameters-item",
        ".offer__details-item",
    ]
    for selector in selectors:
        try:
            for item in driver.find_elements(By.CSS_SELECTOR, selector):
                text = item.text.strip()
                if not text:
                    continue
                spans = item.find_elements(By.TAG_NAME, "span")
                if len(spans) >= 2:
                    key = clean_text(spans[0].text)
                    value = clean_text(spans[-1].text)
                    if key and value:
                        specs.setdefault(key.lower(), value)
                        continue
                parts = [clean_text(part) for part in text.split("\n")]
                parts = [part for part in parts if part]
                if len(parts) >= 2:
                    specs.setdefault(parts[0].lower(), parts[1])
                elif ":" in text:
                    key, value = text.split(":", 1)
                    key = clean_text(key)
                    value = clean_text(value)
                    if key and value:
                        specs.setdefault(key.lower(), value)
        except Exception:
            pass

    # Table pairs.
    try:
        for row in driver.find_elements(By.CSS_SELECTOR, "tr"):
            cells = row.find_elements(By.TAG_NAME, "td")
            if len(cells) >= 2:
                key = clean_text(cells[0].text)
                value = clean_text(cells[1].text)
                if key and value:
                    specs.setdefault(key.lower(), value)
    except Exception:
        pass

    return specs


def get_spec(specs: dict[str, str], *keys: str) -> Optional[str]:
    for key in keys:
        value = specs.get(key.lower())
        if value:
            return value

    lowered_keys = [key.lower() for key in keys]
    for spec_key, value in specs.items():
        if any(key in spec_key for key in lowered_keys):
            return value
    return None


def extract_from_full_text(full_text: str, labels: Iterable[str]) -> Optional[str]:
    lines = [clean_text(line) for line in full_text.splitlines()]
    lines = [line for line in lines if line]
    label_lows = [label.lower() for label in labels]

    for index, line in enumerate(lines):
        low = line.lower()
        for label in label_lows:
            if low == label and index + 1 < len(lines):
                return lines[index + 1]
            if low.startswith(label + ":"):
                return clean_text(line.split(":", 1)[1])
    return None


def scrape_car(driver: webdriver.Chrome, url: str) -> Optional[CarRecord]:
    try:
        driver.get(url)
        WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
    except (TimeoutException, WebDriverException) as exc:
        log.warning("Load error for %s: %s", url, exc)
        return None

    dismiss_popups(driver)

    title = safe_text(driver, [
        "h1.offer__title",
        "h1.a-announce__title",
        ".offer__title",
        "h1",
    ])
    brand, model, year = parse_title(title)

    price_raw = safe_text(driver, [
        ".offer__price",
        "div.offer__price",
        ".offer__price-val",
        "strong.price",
        "[data-testid*='price']",
        "[class*='price']",
    ])
    price = parse_price(price_raw)

    specs = build_specs(driver)
    body_text = driver.find_element(By.TAG_NAME, "body").text
    body_low = body_text.lower()

    def spec_or_text(*labels: str) -> Optional[str]:
        return get_spec(specs, *labels) or extract_from_full_text(body_text, labels)

    city = (
        spec_or_text("город", "қала", "city", "регион", "местонахождение")
        or safe_text(driver, [".offer__location", ".a-location", "[class*='location']", "[class*='city']"])
    )

    mileage_raw = spec_or_text("пробег", "жүріс", "mileage")
    is_new_car = "новая" in body_low or "новый" in body_low or "официальный дилер" in body_low
    mileage = parse_mileage(mileage_raw)
    if mileage is None and is_new_car:
        mileage = 0

    customs_raw = spec_or_text(
        "растаможен в казахстане",
        "растаможен",
        "таможня",
        "кедендік тазартылған",
        "қазақстанда кедендік тазартылған",
        "customs",
    )

    record = CarRecord(
        brand=brand,
        model=model,
        year=year,
        generation=spec_or_text("поколение", "generation", "буын"),
        price=price,
        color=spec_or_text("цвет", "түс", "color"),
        body_type=spec_or_text("кузов", "тип кузова", "кузов түрі", "body type"),
        mileage=mileage,
        gearbox=spec_or_text("коробка передач", "кпп", "берілістер қорабы", "gearbox"),
        eng_displacement=parse_engine(spec_or_text("объем двигателя, л", "двигатель", "қозғалтқыш", "объем", "engine")),
        steering_wheel_side=spec_or_text("руль", "рульдің орны", "басқару дөңгелегі", "steering wheel"),
        drive_in_car=normalize_drive(spec_or_text("привод", "жетек", "тип привода", "drive")),
        city=city,
        cleared_customs_in_KZ=normalize_customs(customs_raw),
        source_url=url,
        source_car_id=extract_car_id(url),
        is_new_car=is_new_car,
    )

    return clean_record(record)


def clean_record(record: CarRecord) -> CarRecord:
    record.brand = clean_text(record.brand)
    record.model = clean_text(record.model)
    record.generation = clean_text(record.generation)
    record.color = clean_text(record.color)
    record.body_type = clean_text(record.body_type)
    record.gearbox = clean_text(record.gearbox)
    record.steering_wheel_side = clean_text(record.steering_wheel_side)
    record.drive_in_car = clean_text(record.drive_in_car)
    record.city = clean_text(record.city)
    return record


def collect_regular_car_urls(driver: webdriver.Chrome, base_url: str, max_pages: int, target_urls: int) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    empty_pages_in_row = 0

    for page in range(1, max_pages + 1):
        page_url = paginate_url(base_url, page)
        log.info("Listing page %s: %s", page, page_url)
        try:
            driver.get(page_url)
            WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
        except (TimeoutException, WebDriverException) as exc:
            log.warning("Listing page failed: %s", exc)
            empty_pages_in_row += 1
            if empty_pages_in_row >= 3:
                break
            continue

        dismiss_popups(driver)
        scroll_to_bottom(driver)

        page_urls = collect_detail_urls_from_current_page(driver, page_url, seen)
        urls.extend(page_urls)

        if page_urls:
            empty_pages_in_row = 0
        else:
            empty_pages_in_row += 1

        log.info("Found %s offer URLs on page %s, total unique URLs: %s", len(page_urls), page, len(urls))

        if len(urls) >= target_urls:
            break
        if empty_pages_in_row >= 3:
            break

        rand_sleep(LISTING_DELAY)

    return urls[:target_urls]


def collect_new_car_urls(driver: webdriver.Chrome, base_url: str, max_pages: int, target_urls: int) -> list[str]:
    detail_urls: list[str] = []
    seen_details: set[str] = set()
    seen_catalog: set[str] = set()
    catalog_queue: list[str] = []

    empty_pages_in_row = 0

    # 1) Open /cars/new/?page=N catalogue pages.
    for page in range(1, max_pages + 1):
        page_url = paginate_url(base_url, page)
        log.info("New-cars catalogue page %s: %s", page, page_url)
        try:
            driver.get(page_url)
            WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
        except (TimeoutException, WebDriverException) as exc:
            log.warning("New-cars catalogue page failed: %s", exc)
            empty_pages_in_row += 1
            if empty_pages_in_row >= 3:
                break
            continue

        dismiss_popups(driver)
        scroll_to_bottom(driver)

        direct_urls = collect_detail_urls_from_current_page(driver, page_url, seen_details)
        if direct_urls:
            detail_urls.extend(direct_urls)

        new_catalog_urls = collect_new_catalog_urls_from_current_page(driver, page_url, seen_catalog)
        catalog_queue.extend(new_catalog_urls)

        log.info(
            "Found %s direct offers and %s catalogue/model links. Totals: offers=%s, queued=%s",
            len(direct_urls),
            len(new_catalog_urls),
            len(detail_urls),
            len(catalog_queue),
        )

        if direct_urls or new_catalog_urls:
            empty_pages_in_row = 0
        else:
            empty_pages_in_row += 1
            if empty_pages_in_row >= 3:
                break

        if len(detail_urls) >= target_urls:
            return detail_urls[:target_urls]

        rand_sleep(LISTING_DELAY)

    # 2) Open collected model/brand pages and collect real /a/show/<id> offer links.
    log.info("Opening %s catalogue/model pages to collect real new-car offer URLs", min(len(catalog_queue), MAX_NEW_CATALOG_LINKS))
    index = 0
    while index < len(catalog_queue) and index < MAX_NEW_CATALOG_LINKS and len(detail_urls) < target_urls:
        catalog_url = catalog_queue[index]
        index += 1

        log.info("New catalogue/model page %s/%s: %s", index, min(len(catalog_queue), MAX_NEW_CATALOG_LINKS), catalog_url)
        try:
            driver.get(catalog_url)
            WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
        except (TimeoutException, WebDriverException) as exc:
            log.warning("Catalogue/model page failed: %s", exc)
            rand_sleep(NEW_PAGE_DELAY)
            continue

        dismiss_popups(driver)
        scroll_to_bottom(driver)

        page_details = collect_detail_urls_from_current_page(driver, catalog_url, seen_details)
        if page_details:
            detail_urls.extend(page_details)

        more_catalog = collect_new_catalog_urls_from_current_page(driver, catalog_url, seen_catalog)
        if more_catalog:
            catalog_queue.extend(more_catalog)

        log.info(
            "Found %s offer URLs and %s more catalogue/model links. Total offer URLs: %s",
            len(page_details),
            len(more_catalog),
            len(detail_urls),
        )
        rand_sleep(NEW_PAGE_DELAY)

    return detail_urls[:target_urls]


def collect_urls(driver: webdriver.Chrome, base_url: str, max_pages: int, target_urls: int) -> list[str]:
    # /cars/novye-avtomobili/ behaves like a normal listing page.
    # Do not use the /cars/new/ catalogue crawler here, because it opens hundreds
    # of brand/model catalogue pages and can look like it is stuck.
    return collect_regular_car_urls(driver, base_url, max_pages, target_urls)


def is_valid_for_segment(record: CarRecord) -> bool:
    if not record.brand or not record.model or record.year is None or record.price is None:
        return False
    if not (1980 <= record.year <= 2028):
        return False
    if record.price <= 0:
        return False

    if SEGMENT_KEY == "budget":
        return BUDGET_PRICE_FROM <= record.price <= BUDGET_PRICE_TO

    if SEGMENT_KEY == "new_cars":
        # Do not make this too strict because some dealer pages omit the word "new" in text.
        # The URL collector already starts from /cars/new/ catalogue pages.
        return True

    return True


def dataframe_from_records(records: list[CarRecord], start_id: int) -> pd.DataFrame:
    rows = []
    seen_keys: set[str] = set()
    for record in records:
        dedupe_key = record.source_car_id or record.source_url or f"{record.brand}-{record.model}-{record.price}"
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        row = asdict(record)
        rows.append(row)

    if not rows:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    df = pd.DataFrame(rows)
    df = df[OUTPUT_COLUMNS]
    df["car_id"] = range(start_id, start_id + len(df))
    return df.reset_index(drop=True)


def save_records(records: list[CarRecord], output_path: str, start_id: int) -> pd.DataFrame:
    df = dataframe_from_records(records, start_id=start_id)
    df.to_csv(output_path, index=False, encoding="utf-8-sig")
    return df


def run_scraper(target: int, headless: bool, max_pages: int, output_csv: str) -> pd.DataFrame:
    log.info("Segment: %s", SEGMENT_LABEL)
    log.info("URL: %s", LISTING_URL)
    log.info("Target records: %s", target)
    log.info("Output CSV: %s", output_csv)

    driver = make_driver(headless=headless)
    records: list[CarRecord] = []
    used_source_ids: set[str] = set()

    try:
        target_urls = max(target + 10, int(target * RESERVE_FACTOR))
        urls = collect_urls(driver, LISTING_URL, max_pages, target_urls=target_urls)
        log.info("Collected %s unique URLs", len(urls))

        for idx, url in enumerate(urls, 1):
            if len(records) >= target:
                break

            log.info("[%s/%s] %s", idx, len(urls), url)
            record = scrape_car(driver, url)
            if record is None:
                rand_sleep(DETAIL_DELAY)
                continue

            dedupe_key = record.source_car_id or record.source_url or url
            if dedupe_key in used_source_ids:
                log.info("Skipped duplicate ad")
                rand_sleep(DETAIL_DELAY)
                continue

            if not is_valid_for_segment(record):
                log.info(
                    "Skipped by filter: %s %s %s price=%s",
                    record.brand,
                    record.model,
                    record.year,
                    record.price,
                )
                rand_sleep(DETAIL_DELAY)
                continue

            used_source_ids.add(dedupe_key)
            records.append(record)
            log.info(
                "OK %s/%s: %s %s %s | %s KZT | generation=%s | drive=%s | customs=%s",
                len(records),
                target,
                record.brand,
                record.model,
                record.year,
                record.price,
                record.generation,
                record.drive_in_car,
                record.cleared_customs_in_KZ,
            )

            if len(records) % CHECKPOINT_EVERY == 0:
                df = save_records(records, output_csv, start_id=START_ID)
                log.info("Checkpoint saved: %s rows -> %s", len(df), output_csv)

            rand_sleep(DETAIL_DELAY)

        df = save_records(records, output_csv, start_id=START_ID)
        log.info("Saved final: %s rows -> %s", len(df), output_csv)
        if len(df) < target:
            log.warning("Only %s/%s records collected. Increase --max-pages if needed.", len(df), target)
        return df
    finally:
        driver.quit()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Scrape {SEGMENT_LABEL} from Car.kz")
    parser.add_argument("--target", type=int, default=TARGET_RECORDS, help="Records in CSV. Default: 500")
    parser.add_argument("--headless", action="store_true", help="Run Chrome in headless mode")
    parser.add_argument("--max-pages", type=int, default=MAX_PAGES, help="Listing/catalogue pages to scan")
    parser.add_argument("--output", default=OUTPUT_CSV, help="Output CSV file name")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    df = run_scraper(target=args.target, headless=args.headless, max_pages=args.max_pages, output_csv=args.output)
    print("\n" + "=" * 70)
    print(f"{SEGMENT_LABEL} -> {len(df)} rows -> {args.output}")
    print("=" * 70)
    if not df.empty:
        preview_cols = ["car_id", "brand", "model", "year", "generation", "price", "drive_in_car", "cleared_customs_in_KZ"]
        print(df[preview_cols].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
