"""Central configuration. Everything tunable lives here so live changes are one-line edits."""
import os

BASE_URL = os.environ.get("BH_BASE_URL", "https://analyst-assessment-production.up.railway.app").rstrip("/")
API_BASE = BASE_URL + "/api/v1"
TOKEN = os.environ.get("BH_TOKEN", "")

DB_PATH = os.environ.get("BH_DB_PATH", "state.db")
DATA_DIR = os.environ.get("BH_DATA_DIR", "data")
REVIEWER = os.environ.get("BH_REVIEWER", "reviewer")

# If auto-detection picks the wrong Bellhaven parent account, set its id here (or env BH_PARENT_ID).
BELLHAVEN_PARENT_ID = os.environ.get("BH_PARENT_ID", "")
# Substring used to recognise Bellhaven parent accounts by name.
PARENT_NAME_HINT = "bellhaven"

# Link template to open an account in the read-only CRM browser. The browser lives at
# /crm/<token>/accounts/<id>, so it's derived from the token unless overridden.
CRM_ACCOUNT_URL_TEMPLATE = os.environ.get("BH_CRM_ACCOUNT_URL") or (
    f"{BASE_URL}/crm/{TOKEN}/accounts/{{id}}" if TOKEN else "")

PAGE_SIZE = 50
REQUEST_DELAY = float(os.environ.get("BH_REQUEST_DELAY", "0.15"))

# ---- Matching thresholds -------------------------------------------------
STREET_FUZZ = 85          # % similarity of normalised street (house number must also be equal)
NAME_STRONG = 90          # % similarity of core names for a name+city ("medium") match
WEAK_SCORE = 35           # min score to show an account as a "possible candidate" in evidence
PHONE_MAX_CRM_REPEATS = 3 # phones shared by more CRM accounts than this are ignored (corporate lines)

# ---- CRM conventions -----------------------------------------------------
STATUS_ACTIVE = "Active"
STATUS_INACTIVE = "Inactive"
STATUS_REVIEW = "Needs Review"
NOTE_TAG = "[bh-sync]"

# Logical field -> candidate API keys. The first key that exists on real accounts wins.
FIELD_ALIASES = {
    "id": ["id", "account_id", "uuid"],
    "name": ["name", "account_name"],
    "parent_id": ["parent_id", "parent_account_id"],
    "status": ["status", "account_status"],
    "street": ["street", "address", "address1", "address_line1", "street_address", "billing_street"],
    "city": ["city", "billing_city"],
    "state": ["state", "billing_state", "state_code"],
    "zip": ["zip", "zip_code", "postal_code", "zipcode", "billing_zip"],
    "phone": ["phone", "phone_number", "main_phone"],
    "care": ["care_offerings", "care_type", "care_types", "care_services", "services", "offerings", "care_levels", "levels_of_care"],
    "note": ["note", "notes"],
    "lifetime_revenue": ["lifetime_revenue"],
    "outstanding_ar": ["outstanding_ar"],
    "duplicate_of": ["duplicate_of_account", "duplicate_of"],
    "chow": ["chow_current_account"],
}
# Website care wording -> CRM care_type picklist wording. Anything not listed is compared as-is.
CARE_MAP = {
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "short term rehabilitation and nursing": "Skilled Nursing",
    "rehabilitation & nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "assisted living": "Assisted Living",
    "independent living": "Independent Living",
}

# Phone is used as match evidence only. The website numbers are not reliable enough to overwrite
# the CRM with (and phone is not one of the fields this sync owns). Set True to also sync it.
SYNC_PHONE = False

# Force a mapping if auto-detection is wrong, e.g. {"street": "address_line1"}
FIELD_OVERRIDES = {}

# Extra fields copied from the old account onto the new one in a CHOW (only if present).
COPY_ON_CHOW = ["type", "account_type", "facility_type", "segment", "industry", "website", "beds", "bed_count"]
