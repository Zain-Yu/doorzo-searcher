import json
import logging
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from google import genai

load_dotenv(Path(__file__).parent / ".env", override=True)

logger = logging.getLogger(__name__)

_MODEL = "gemini-2.0-flash"


def _clean_json(raw: str) -> str:
    """Strip markdown fences and stray backticks from a Gemini response."""
    raw = re.sub(r"```[a-zA-Z]*\n?", "", raw)
    return raw.strip().rstrip("`").strip()


def translate_names(names: list[str]) -> list[str]:
    """Batch translate Japanese product names to Traditional Chinese."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or not names:
        return names

    client = genai.Client(api_key=api_key)
    names_json = json.dumps(names, ensure_ascii=False)
    prompt = f"""Translate the following Japanese product names to Traditional Chinese (繁體中文).
Rules:
- Keep brand names, model numbers, scale notation, and alphanumeric codes as-is (e.g. BANDAI, HG, RG, MG, 1/144, GQuuuuuuX)
- Translate descriptive Japanese words naturally into Traditional Chinese
- Return ONLY a valid JSON array of strings in the EXACT same order as the input
- No explanation, no markdown

Input: {names_json}"""

    try:
        response = client.models.generate_content(model=_MODEL, contents=prompt)
        translated = json.loads(_clean_json(response.text.strip()))
        if isinstance(translated, list) and len(translated) == len(names):
            return translated
    except Exception as e:
        logger.warning("translate_names failed: %s", e)

    return names


def generate_keywords(main_keyword: str, count: int = 5) -> list[str]:
    """Use Gemini Flash to generate related Japanese auction search keywords."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping keyword expansion")
        return [main_keyword]

    client = genai.Client(api_key=api_key)

    prompt = f"""You are a Japanese auction search expert.
The user is searching for: "{main_keyword}" on Japanese auction/flea market sites (Yahoo Auctions, Mercari, etc.).

Generate {count} alternative search keywords that would find the same or closely related items.
Think about:
- Different kanji / hiragana / katakana representations of the same word
- Common abbreviations or short names (e.g. "MG" / "HG" / "RG" for Gundam kits)
- Alternative product titles or series names the same item might be listed under
- Collector shorthand that sellers commonly use

Return ONLY a valid JSON array of strings with no explanation or markdown.
Example: ["variant1", "variant2", "variant3"]"""

    try:
        response = client.models.generate_content(model=_MODEL, contents=prompt)
        variants = json.loads(_clean_json(response.text.strip()))
        if isinstance(variants, list):
            seen = {main_keyword}
            deduped = [main_keyword]
            for kw in variants:
                if isinstance(kw, str) and kw not in seen:
                    seen.add(kw)
                    deduped.append(kw)
            return deduped[: count + 1]
    except Exception as e:
        logger.warning("generate_keywords failed: %s", e)

    return [main_keyword]
