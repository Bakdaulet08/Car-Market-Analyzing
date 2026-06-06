# Kazakhstan Car Market Analysis — Power BI

An interactive Power BI dashboard analyzing the used car market in Kazakhstan, built with real data scraped from a local car listing website.

## Link To [Dashboard](https://app.powerbi.com/view?r=eyJrIjoiZDgxZDQ1MzEtOTEwNC00ZmI3LTkzOTctODI2OGM3ZjBiZmEwIiwidCI6IjM0N2ZkODlmLTY5NmEtNDljYS05ZjhiLTk3MjRmNTc1MDQ3MSIsImMiOjl9&pageName=fe11700380bc218779aa)

## Pages

### Page 1 — Overview
- Scatter plot — Total Price by Brand and Mileage
- Bar chart — Count of Cars by Region
- Area chart — Count of Cars by Year
- Histogram — Total Price by Mileage distribution

### Page 2 — Market Analysis
- KPI cards: Count Cars, Avg Price, Avg Mileage, Avg Year
- Bar chart — Top Brands by Amount
- Pie chart — Drive Type distribution (Передний / Полный / Задний)
- Line chart — Count of Cars by Year
- Bar chart — Amount of Cars by Color
- Slicer — Category filter

## Dataset

Total: **2,000 cars** collected from a real Kazakhstani car listing website

| Segment | Count | Description |
|---------|-------|-------------|
| New cars | 500 | Low price range, older models |
| Popular/Best-selling Budget | 1,000 | High demand, frequently listed models |
| Random sample | 500 | Random listings for market diversity |

### Attributes collected

| Column | Description |
|--------|-------------|
| `brand` | Car manufacturer |
| `year` | Year of manufacture |
| `price` | Listing price (KZT) |
| `mileage` | Odometer reading (km) |
| `region` | Kazakhstan region |
| `color` | Exterior color |
| `drive_in_car` | Drive type (FWD / AWD / RWD) |
| `category` | Budget / Popular / Random |

## Data Pipeline

### 1. Data Collection — Web Scraping
Data was scraped from a real Kazakhstani used car marketplace using Python.
- Collected 2,000 real listings across 3 segments
- Extracted all key attributes per listing automatically

### 2. Data Cleaning
- Removed duplicate listings
- Standardized price format to numeric (KZT)
- Normalized region names (Казахстан → regional breakdown)
- Handled missing values in mileage and color fields
- Filtered out extreme outliers in price and mileage

### 3. Feature Engineering
- Added `category` column to tag each car as Budget / Popular / Random
- Calculated `Total Price` aggregation measure
- Derived `Avg Mileage` and `Avg Year` KPI measures

## Tools Used

- **Python** — web scraping and data collection
- **Pandas** — data cleaning and transformation
- **Power BI Desktop** — dashboard and visualizations
- **DAX** — calculated measures and KPIs
- **Power Query** — final data shaping before load


Author
## Bakdaulet Zheksen
Built as a data analytics portfolio project using real car listing data scraped from a Kazakhstani used car marketplace. For educational purposes only!
