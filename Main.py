from selenium import webdriver
from selenium.webdriver.chrome.options import Options

opts = Options()
opts.add_argument("--headless=new")

driver = webdriver.Chrome(options=opts)
driver.get("https://link.kz/cars/")
print(driver.title)
driver.quit()