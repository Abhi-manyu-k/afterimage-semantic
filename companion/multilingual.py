"""Script-aware tokenization, character n-grams, and approximate cross-script folding.

Limitations:
- Cross-script transliteration is a compact rule-based approximation covering
  common Devanagari and Perso-Arabic/Urdu consonants and vowels so romanized
  text can partially match native script tokens when neural multilingual
  embeddings are unavailable.
- It does not perform morphological lemmatization, contextual disambiguation
  of short vowels absent in unvocalized Urdu script, or idiomatic translation.
"""

from __future__ import annotations

import re
import unicodedata

# Preserve letters, combining marks (essential for Devanagari matras and Urdu diacritics), and digits.
_WORD_RE = re.compile(r"[\w\u0900-\u097F\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]+", re.UNICODE)

_DEVANAGARI_CONSONANTS = {
    "\u0915": "k", "\u0916": "kh", "\u0917": "g", "\u0918": "gh", "\u0919": "n",
    "\u091A": "ch", "\u091B": "chh", "\u091C": "j", "\u091D": "jh", "\u091E": "ny",
    "\u091F": "t", "\u0920": "th", "\u0921": "d", "\u0922": "dh", "\u0923": "n",
    "\u0924": "t", "\u0925": "th", "\u0926": "d", "\u0927": "dh", "\u0928": "n",
    "\u092A": "p", "\u092B": "ph", "\u092C": "b", "\u092D": "bh", "\u092E": "m",
    "\u092F": "y", "\u0930": "r", "\u0932": "l", "\u0933": "l", "\u0935": "v",
    "\u0936": "sh", "\u0937": "sh", "\u0938": "s", "\u0939": "h",
    "\u0958": "q", "\u0959": "kh", "\u095A": "gh", "\u095B": "z",
    "\u095C": "r", "\u095D": "rh", "\u095E": "f", "\u095F": "y",
}

_DEVANAGARI_VOWELS = {
    "\u0905": "a", "\u0906": "aa", "\u0907": "i", "\u0908": "ee",
    "\u0909": "u", "\u090A": "oo", "\u090B": "ri", "\u090F": "e",
    "\u0910": "ai", "\u0913": "o", "\u0914": "au",
}

_DEVANAGARI_MATRAS = {
    "\u093E": "a", "\u093F": "i", "\u0940": "i", "\u0941": "u",
    "\u0942": "u", "\u0943": "ri", "\u0947": "e", "\u0948": "ai",
    "\u094B": "o", "\u094C": "au", "\u0902": "n", "\u0901": "n",
    "\u0903": "h",
}

_URDU_MAP = {
    "\u0627": "a", "\u0622": "aa", "\u0628": "b", "\u067E": "p", "\u062A": "t",
    "\u0679": "t", "\u062B": "s", "\u062C": "j", "\u0686": "ch", "\u062D": "h",
    "\u062E": "kh", "\u062F": "d", "\u0688": "d", "\u0630": "z", "\u0631": "r",
    "\u0691": "r", "\u0632": "z", "\u0698": "zh", "\u0633": "s", "\u0634": "sh",
    "\u0635": "s", "\u0636": "z", "\u0637": "t", "\u0638": "z", "\u0639": "a",
    "\u063A": "gh", "\u0641": "f", "\u0642": "q", "\u06A9": "k", "\u0643": "k",
    "\u06AF": "g", "\u0644": "l", "\u0645": "m", "\u0646": "n", "\u06BA": "n",
    "\u0648": "o", "\u06C1": "h", "\u0647": "h", "\u06BE": "h", "\u0621": "",
    "\u06CC": "i", "\u064A": "i", "\u06D2": "e", "\u0626": "y",
}

# Common lexical bridges where romanized vowels/aspirations differ from bare transliteration.
_CROSS_SCRIPT_ALIASES = {
    "chay": "chai",
    "chhat": "chhat",
    "chht": "chhat",
    "sham": "shaam",
    "shaam": "shaam",
    "barish": "barish",
    "baarish": "barish",
    "brsh": "barish",
    "yaad": "yaad",
    "yad": "yaad",
    "waqt": "waqt",
    "vakt": "waqt",
    "wqt": "waqt",
    "raat": "raat",
    "rat": "raat",
    "khamoshi": "khamoshi",
    "khmsh": "khamoshi",
    "kht": "khat",
    "khat": "khat",
    "dil": "dil",
    "ghr": "ghar",
    "ghar": "ghar",
    "shr": "shehar",
    "shahar": "shehar",
    "shehar": "shehar",
}


def detect_scripts(text: str) -> list[str]:
    """Identify writing scripts present in text in stable order."""
    found: set[str] = set()
    for ch in text or "":
        code = ord(ch)
        if 0x0900 <= code <= 0x097F:
            found.add("devanagari")
        elif (0x0600 <= code <= 0x06FF) or (0x0750 <= code <= 0x077F) or (0xFB50 <= code <= 0xFDFF) or (0xFE70 <= code <= 0xFEFF):
            found.add("arabic_urdu")
        elif ("a" <= ch.lower() <= "z") or (0x00C0 <= code <= 0x024F):
            found.add("latin")
    return [s for s in ("latin", "devanagari", "arabic_urdu") if s in found]


def is_rtl_dominant(text: str) -> bool:
    """Return True if Perso-Arabic/Urdu letters outnumber LTR letters."""
    rtl = 0
    ltr = 0
    for ch in text or "":
        code = ord(ch)
        if (0x0600 <= code <= 0x06FF) or (0x0750 <= code <= 0x077F) or (0xFB50 <= code <= 0xFDFF) or (0xFE70 <= code <= 0xFEFF):
            rtl += 1
        elif ch.isalpha():
            ltr += 1
    return rtl > 0 and rtl >= ltr


def tokenize_multilingual(text: str) -> list[str]:
    """Tokenize mixed Latin, Devanagari, and Urdu text without stripping combining marks."""
    normalized = unicodedata.normalize("NFC", text or "")
    tokens: list[str] = []
    for raw in _WORD_RE.findall(normalized):
        cleaned = raw.strip("_").lower()
        if cleaned:
            tokens.append(cleaned)
    return tokens


def _fold_devanagari(token: str) -> str:
    out: list[str] = []
    i = 0
    n = len(token)
    while i < n:
        ch = token[i]
        nxt = token[i + 1] if i + 1 < n else ""
        if nxt == "\u093C":  # nukta
            composed = unicodedata.normalize("NFC", ch + nxt)
            if composed in _DEVANAGARI_CONSONANTS:
                ch = composed
                i += 1
                nxt = token[i + 1] if i + 1 < n else ""
        if ch in _DEVANAGARI_CONSONANTS:
            out.append(_DEVANAGARI_CONSONANTS[ch])
            if nxt == "\u094D":  # virama suppresses inherent vowel
                i += 1
            elif nxt in _DEVANAGARI_MATRAS:
                pass
            elif i + 1 < n and token[i + 1] in _DEVANAGARI_CONSONANTS:
                out.append("a")
        elif ch in _DEVANAGARI_VOWELS:
            out.append(_DEVANAGARI_VOWELS[ch])
        elif ch in _DEVANAGARI_MATRAS:
            out.append(_DEVANAGARI_MATRAS[ch])
        elif ch == "\u094D":
            pass
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _fold_urdu(token: str) -> str:
    out: list[str] = []
    for ch in token:
        if ch in {"\u064B", "\u064C", "\u064D", "\u064E", "\u064F", "\u0650", "\u0651", "\u0652", "\u0640"}:
            continue
        out.append(_URDU_MAP.get(ch, ch))
    return "".join(out)


def transliterate_to_latin_approx(token: str) -> str:
    """Produce an approximate lowercase Latin form for cross-script matching."""
    tok = unicodedata.normalize("NFC", (token or "").lower())
    scripts = detect_scripts(tok)
    if "devanagari" in scripts:
        folded = _fold_devanagari(tok)
    elif "arabic_urdu" in scripts:
        folded = _fold_urdu(tok)
    else:
        folded = tok
    folded = re.sub(r"[^a-z0-9]+", "", folded)
    # Collapse repeated long vowels lightly for alias matching (e.g., baarish -> barish).
    canonical = _CROSS_SCRIPT_ALIASES.get(folded)
    if canonical:
        return canonical
    # Check normalized double-vowel variant
    squeezed = re.sub(r"([aeiou])\1+", r"\1", folded)
    return _CROSS_SCRIPT_ALIASES.get(squeezed, folded)


def char_ngrams(text: str, n_min: int = 3, n_max: int = 5) -> list[str]:
    """Generate script-safe character n-grams across tokens."""
    grams: list[str] = []
    for tok in tokenize_multilingual(text):
        padded = f"<{tok}>"
        length = len(padded)
        for n in range(n_min, n_max + 1):
            if length >= n:
                for i in range(length - n + 1):
                    grams.append(padded[i : i + n])
        latin = transliterate_to_latin_approx(tok)
        if latin and latin != tok and len(latin) >= 3:
            grams.append(f"~{latin}")
    return grams


def split_sentences_with_spans(text: str) -> list[tuple[str, int, int]]:
    """Split text into sentences/lines preserving exact character offsets in the source string."""
    spans: list[tuple[str, int, int]] = []
    if not text:
        return spans
    # Keep line boundaries and sentence terminators including Devanagari danda (।) and Urdu full stop (۔).
    boundary = re.compile(r"[^\n.!?।\u06D4]+(?:[.!?।\u06D4]+)?", re.UNICODE)
    for match in boundary.finditer(text):
        raw = match.group(0)
        left_trim = len(raw) - len(raw.lstrip(" \t\r"))
        right_trim = len(raw) - len(raw.rstrip(" \t\r"))
        start = match.start() + left_trim
        end = match.end() - right_trim
        if end > start:
            spans.append((text[start:end], start, end))
    return spans
