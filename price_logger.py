import gspread
import requests
from google.oauth2.service_account import Credentials
from datetime import datetime, timezone
import json
import os
import time

# ==========================================
# CONFIG
# ==========================================

SFL_API_URL = "https://sfl.world/api/v1/prices"
COMMUNITY_API_URL = "https://api.sunflower-land.com/community/data"
SFL_API_KEY = os.environ.get("SFL_API_KEY", "")

SPREADSHEET_NAME = "SFL Price Tracker"
WORKSHEET_NAME = "Prices"

# Extra assets not available in the sfl.world API.
# Fetched one by one from the Sunflower Land community API.
NEW_ASSETS = {
    3084: "Green beetle",
    3085: "Blue beetle",
    3086: "Pink beetle",
    3087: "Amber beetle",
    3089: "Pig bristles",
    3090: "Truffle",
}

# The community API has a 5-second cooldown between requests.
REQUEST_DELAY_SECONDS = 10
MAX_RETRIES = 3

# ==========================================
# GOOGLE SHEETS CONNECTION
# ==========================================

creds_json = os.environ["GOOGLE_SHEETS_CREDS"]
creds_dict = json.loads(creds_json)

scope = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
creds = Credentials.from_service_account_info(creds_dict, scopes=scope)
client = gspread.authorize(creds)

sheet = client.open(SPREADSHEET_NAME).worksheet(WORKSHEET_NAME)

# ==========================================
# FETCH SFL.WORLD P2P PRICES
# ==========================================

response = requests.get(SFL_API_URL, timeout=30)
response.raise_for_status()
data = response.json()

p2p_prices = dict(data["data"]["p2p"])

timestamp = datetime.fromtimestamp(
    data["updatedAt"] / 1000, tz=timezone.utc
).strftime("%Y-%m-%d %H:%M:%S")

# ==========================================
# FETCH EXTRA ASSETS FROM COMMUNITY API
# ==========================================


def fetch_last_sale_price(item_id):
    params = {
        "type": "tradeable",
        "collection": "collectibles",
        "id": item_id,
    }
    headers = {"x-api-key": SFL_API_KEY}

    for attempt in range(MAX_RETRIES + 1):
        resp = requests.get(
            COMMUNITY_API_URL,
            params=params,
            headers=headers,
            timeout=30,
        )

        if resp.status_code == 429 and attempt < MAX_RETRIES:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                wait_seconds = int(retry_after)
            else:
                wait_seconds = REQUEST_DELAY_SECONDS * (attempt + 1)

            print(
                f"429 on ID {item_id}; retry {attempt + 1}/{MAX_RETRIES} "
                f"in {wait_seconds}s..."
            )
            time.sleep(wait_seconds)
            continue

        if resp.status_code in (401, 403):
            print(
                f"::error::Community API rejected the request (HTTP {resp.status_code}). "
                "Check that the SFL_API_KEY GitHub secret contains a valid API key."
            )
        resp.raise_for_status()
        return resp.json()["data"]["floor"]

    return None


new_asset_prices = {}

if SFL_API_KEY:
    for index, (item_id, name) in enumerate(NEW_ASSETS.items()):
        try:
            price = fetch_last_sale_price(item_id)
            new_asset_prices[name] = price
            print(f"{name} (ID {item_id}): {price}")
        except Exception as e:
            print(f"Error fetching {name} (ID {item_id}): {e}")
            new_asset_prices[name] = None

        if index < len(NEW_ASSETS) - 1:
            time.sleep(REQUEST_DELAY_SECONDS)
else:
    print(
        "::error::SFL_API_KEY is not set. Add it as a GitHub Actions secret "
        "(Settings > Secrets and variables > Actions) so the extra assets can be fetched."
    )
    new_asset_prices = {name: None for name in NEW_ASSETS.values()}

# ==========================================
# MERGE AND WRITE TO ONE SHEET
# ==========================================

# p2p prices first, followed by the extra assets
prices = {**p2p_prices, **new_asset_prices}
asset_names = list(prices.keys())

header = sheet.row_values(1)

if not header:
    header = ["Timestamp"] + asset_names
    if sheet.col_count < len(header):
        sheet.add_cols(len(header) - sheet.col_count)
    sheet.update(values=[header], range_name="A1")
else:
    # Add any new assets that appeared after the headers were created
    missing_assets = [asset for asset in asset_names if asset not in header]
    if missing_assets:
        header.extend(missing_assets)
        # Make sure the sheet grid has enough columns before writing the headers
        if sheet.col_count < len(header):
            sheet.add_cols(len(header) - sheet.col_count)
        sheet.update(values=[header], range_name="A1")

row = [timestamp]
for asset in header[1:]:
    value = prices.get(asset)
    print(f"{asset}: {value if value is not None else ''}")
    row.append("" if value is None else value)

sheet.append_row(row, value_input_option="RAW")

print("\nPrices logged successfully.")
