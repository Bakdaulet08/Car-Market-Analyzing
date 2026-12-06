# Which cars lose value fastest in Kazakhstan?

## Problem
When you buy a used car, the real cost is also how much price you lose over the years. I wanted to measure how fast asking prices fall with age in Kazakhstan, and which brands hold their price better. This helps a buyer decide what to buy and a dealer decide what stock to hold.

## Data
Used and new car listings from Kazakhstan, collected by web scraping / API and first cleaned in Excel. Three csv files (budget, new_cars, random) with the same columns. Before cleaning: 2,098 rows x 16 columns. After cleaning: 1,853 rows x 21 columns (including the new features). I removed 174 duplicates and 71 extreme prices (luxury cars and one clear typo).

## Process
1. Collection: scraped listings, first cleaning in Excel, three files stacked into one table.
2. Cleaning: fixed brand names, translated Russian categories to English with dictionaries, handled missing values and fake mileage values, removed duplicates and price outliers (IQR rule on log price).
3. Analysis: pandas and NumPy for median prices, yearly price drop per brand, correlations and a simple regression of log price on age, mileage and drive type.
4. SQL: SQLite database with the cars table and two small lookup tables (regions, brands), 8 queries with JOIN, CTE, window function, CASE WHEN and subqueries.
5. Visualization: matplotlib and seaborn charts, and a Power BI dashboard.

## Tools
Python, pandas, NumPy, matplotlib, seaborn, statsmodels, SQLite, Power BI, Excel.

## Visuals
- charts/01_price_by_age.png
- charts/02_yearly_drop_by_brand.png

## Key insight
Each extra year of age lowers a car's asking price by about 4.8% (R-squared 0.63), so a 10-year-old car keeps roughly 61% of its price.

## Data ethics
Public listings collected for learning purposes only, no personal data kept, and the terms of use of the source sites should be respected.

## What I learned
The biggest lesson was that the three files were sampled in different ways (one has a fixed price range, one is mostly new cars), so I had to check my results with and without them before trusting a number. My level: pandas is intermediate, SQL is beginner to intermediate. I can write joins, CTEs and a window function, but I still check the syntax and I am still learning how to write bigger queries.
