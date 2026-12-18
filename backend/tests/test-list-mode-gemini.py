import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings

gemini_api_key = getattr(settings, "API_KEY_gemini", None) or getattr(settings, "api_key_gemini", None)
gemini_model = getattr(settings, "GEMINI_MODEL", None) or getattr(settings, "gemini_model", None)

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def test_gemini_key_and_model(api_key: str, model: str):
    # Ensure model string does not have duplicate "models/" prefix
    model_id = model.removeprefix("models/")
    url = f"{BASE_URL}/models/{model_id}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": "Reply with exactly: OK"}
                ]
            }
        ]
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=15)

        if response.status_code == 200:
            data = response.json()
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            print(f"SUCCESS: API_KEY_gemini is valid and '{model_id}' responded.")
            print(f"Response: {text}")
        elif response.status_code == 400:
            print(f"BAD REQUEST (400): Check model name or payload -> {response.text}")
        elif response.status_code in (401, 403):
            print(f"AUTH ERROR ({response.status_code}): Invalid API key or no access to '{model_id}' -> {response.text}")
        elif response.status_code == 404:
            print(f"NOT FOUND (404): Model '{model_id}' does not exist or is deprecated -> {response.text}")
        elif response.status_code == 429:
            print(f"RATE LIMIT (429): Free-tier quota exceeded for '{model_id}' -> {response.text}")
        else:
            print(f"Unexpected error ({response.status_code}): {response.text}")

    except requests.exceptions.RequestException as e:
        print(f"Connection error: {e}")


if __name__ == "__main__":
    if not gemini_api_key:
        raise SystemExit("Set API_KEY_gemini in your repository .env file.")
    if not gemini_model:
        raise SystemExit("Set GEMINI_MODEL in your repository .env file (e.g., gemini-4-hydrogen or gemini-3.8-flash).")
    test_gemini_key_and_model(gemini_api_key, gemini_model)