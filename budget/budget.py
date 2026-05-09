from __future__ import annotations

import argparse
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

SEGMENT_KEY = "budget"
SEGMENT_LABEL = "Budget used cars 2M-6M KZT"
LISTING_URL = "https://car.kz/cars/"
OUTPUT_CSV = "budget_2.csv"
TARGET_RECORDS = 500
START_ID = 521
MAX_PAGES = 30
RESERVE_FACTOR = 1.8

LISTING_DELAY = (1.0, 2.2)
DETAIL_DELAY = (0.8, 1.8)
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

    # Internal fields for deduplication. These are not written to CSV.
    source_url: Optional[str] = None
    source_car_id: Optional[str] = None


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
    return bool(
        re.search(r"car\.kz/a/show/\d+", url)
        or re.search(r"car\.kz/cars/.+?/\d+(?:\.html)?/?(?:\?.*)?$", url)
    )


def normalize_url(base_url: str, href: str) -> Optional[str]:
    if not href:
        return None
    url = urljoin(base_url, href).split("#", 1)[0]
    if not is_car_detail_url(url):
        return None
    return url.split("?", 1)[0]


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
    return raw.title()


def normalize_customs(raw: Optional[str]) -> Optional[str]:
    raw = clean_text(raw)
    if not raw:
        return None
    low = raw.lower()
    if any(token in low for token in ["не растамож", "нет", "no", "жоқ"]):
        return "Нет"
    if any(token in low for token in ["растаможен", "растаможено", "да", "yes", "иә"]):
        return "Да"
    return raw


def title_case_or_none(value: Optional[str]) -> Optional[str]:
    value = clean_text(value)
    if not value:
        return None
    return value.title()


def build_specs(driver: webdriver.Chrome) -> dict[str, str]:
    specs: dict[str, str] = {}

    # Method 1: dt/dd pairs.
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

    # Method 2: list rows / parameter rows.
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

    # Method 3: table rows.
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
        "[class*='price']",
    ])
    price = parse_price(price_raw)

    specs = build_specs(driver)
    body_text = driver.find_element(By.TAG_NAME, "body").text

    def spec_or_text(*labels: str) -> Optional[str]:
        return get_spec(specs, *labels) or extract_from_full_text(body_text, labels)

    city = (
        spec_or_text("город", "қала", "city", "регион", "местонахождение")
        or safe_text(driver, [".offer__location", ".a-location", "[class*='location']", "[class*='city']"])
    )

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
        mileage=parse_mileage(spec_or_text("пробег", "жүріс", "mileage")),
        gearbox=spec_or_text("коробка передач", "кпп", "берілістер қорабы", "gearbox"),
        eng_displacement=parse_engine(spec_or_text("двигатель", "қозғалтқыш", "объем", "engine")),
        steering_wheel_side=spec_or_text("руль", "рульдің орны", "басқару дөңгелегі", "steering wheel"),
        drive_in_car=normalize_drive(spec_or_text("привод", "жетек", "тип привода", "drive")),
        city=city,
        cleared_customs_in_KZ=normalize_customs(customs_raw),
        source_url=url,
        source_car_id=extract_car_id(url),
    )

    return clean_record(record)


def clean_record(record: CarRecord) -> CarRecord:
    record.brand = title_case_or_none(record.brand)
    record.model = title_case_or_none(record.model)
    record.generation = title_case_or_none(record.generation)
    record.color = title_case_or_none(record.color)
    record.body_type = title_case_or_none(record.body_type)
    record.gearbox = title_case_or_none(record.gearbox)
    record.steering_wheel_side = title_case_or_none(record.steering_wheel_side)
    record.drive_in_car = title_case_or_none(record.drive_in_car)
    record.city = title_case_or_none(record.city)
    return record


def collect_urls(driver: webdriver.Chrome, base_url: str, max_pages: int, target_urls: int) -> list[str]:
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

        page_urls: list[str] = []
        for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = anchor.get_attribute("href") or ""
            normalized = normalize_url(page_url, href)
            if normalized and normalized not in seen:
                seen.add(normalized)
                page_urls.append(normalized)
                urls.append(normalized)

        if page_urls:
            empty_pages_in_row = 0
        else:
            empty_pages_in_row += 1

        log.info("Found %s new car URLs on page %s, total unique URLs: %s", len(page_urls), page, len(urls))

        if len(urls) >= target_urls:
            break
        if empty_pages_in_row >= 3:
            break

        rand_sleep(LISTING_DELAY)

    return urls


def is_valid_for_segment(record: CarRecord) -> bool:
    if not record.brand or not record.model or record.year is None or record.price is None:
        return False
    if not (1980 <= record.year <= 2028):
        return False
    if record.price <= 0:
        return False

    if SEGMENT_KEY == "budget":
        return BUDGET_PRICE_FROM <= record.price <= BUDGET_PRICE_TO

    return True


def dataframe_from_records(records: list[CarRecord], start_id: int) -> pd.DataFrame:
    rows = []
    for offset, record in enumerate(records):
        row = asdict(record)
        row["car_id"] = start_id + offset
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    dedupe_col = "source_car_id" if "source_car_id" in df.columns else "source_url"
    if dedupe_col in df.columns:
        df = df.drop_duplicates(subset=[dedupe_col], keep="first")

    df = df[OUTPUT_COLUMNS]
    df["car_id"] = range(start_id, start_id + len(df))
    return df.reset_index(drop=True)


def save_records(records: list[CarRecord], output_path: str, start_id: int) -> pd.DataFrame:
    df = dataframe_from_records(records, start_id=start_id)
    df.to_csv(output_path, index=False, encoding="utf-8-sig")
    return df


def run_scraper(target: int, headless: bool) -> pd.DataFrame:
    log.info("Segment: %s", SEGMENT_LABEL)
    log.info("URL: %s", LISTING_URL)
    log.info("Target records: %s", target)

    driver = make_driver(headless=headless)
    records: list[CarRecord] = []
    used_source_ids: set[str] = set()

    try:
        target_urls = int(target * RESERVE_FACTOR)
        urls = collect_urls(driver, LISTING_URL, MAX_PAGES, target_urls=target_urls)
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
                df = save_records(records, OUTPUT_CSV, start_id=START_ID)
                log.info("Checkpoint saved: %s rows -> %s", len(df), OUTPUT_CSV)

            rand_sleep(DETAIL_DELAY)

        df = save_records(records, OUTPUT_CSV, start_id=START_ID)
        log.info("Saved final: %s rows -> %s", len(df), OUTPUT_CSV)
        if len(df) < target:
            log.warning("Only %s/%s records collected. Increase MAX_PAGES if needed.", len(df), target)
        return df
    finally:
        driver.quit()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Scrape {SEGMENT_LABEL} from Car.kz")
    parser.add_argument("--target", type=int, default=TARGET_RECORDS, help="Records in CSV. Default: 50")
    parser.add_argument("--headless", action="store_true", help="Run Chrome in headless mode")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    df = run_scraper(target=args.target, headless=args.headless)
    print("\n" + "=" * 70)
    print(f"{SEGMENT_LABEL} -> {len(df)} rows -> {OUTPUT_CSV}")
    print("=" * 70)
    if not df.empty:
        preview_cols = ["car_id", "brand", "model", "year", "generation", "price", "drive_in_car", "cleared_customs_in_KZ"]
        print(df[preview_cols].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
