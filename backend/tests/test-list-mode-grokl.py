import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings

grok_api_key = settings.grok_api
BASE_URL = "https://api.x.ai/v1"

def test_grok_api_key(api_key: str):
    url = f"{BASE_URL}/models"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.get(url, headers=headers, timeout=10)

        if response.status_code == 200:
            data = response.json()
            models = data.get("data", [])
            print(f"API key is valid. Found {len(models)} accessible model(s):")
            for model in models:
                model_id = model.get("id")
                owned_by = model.get("owned_by", "unknown")
                print(f" - {model_id} (Owner: {owned_by})")
        elif response.status_code == 401:
            print("API key is invalid or unauthorized (401).")
        elif response.status_code == 403:
            print("Access forbidden (403). Check account permissions or credits.")
        else:
            print(f"Unexpected error ({response.status_code}): {response.text}")

    except requests.exceptions.RequestException as e:
        print(f"Connection error: {e}")

if __name__ == "__main__":
    if not grok_api_key:
        raise SystemExit("Set GROK_API in the repository .env file.")
    test_grok_api_key(grok_api_key)