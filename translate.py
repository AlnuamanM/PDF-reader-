"""Online translation (English <-> Arabic). Needs an internet connection.
Primary: MyMemory public API. Fallback: Google's public web endpoint (unofficial, can change or stop).
For a commercial product use an official paid API (Google Cloud Translation, DeepL, Azure) with your own key."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (D&A PDF reader)"}


def _chunks(text, limit=430):
    parts = re.split(r"(?<=[.!?؟؛])\s+|\n+", text.strip())
    out, cur = [], ""
    for p in parts:
        if not p:
            continue
        while len(p) > limit:
            out.append(p[:limit])
            p = p[limit:]
        if len(cur) + len(p) + 1 > limit:
            if cur:
                out.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return out


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _mymemory(chunk, src, dst):
    url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode({"q": chunk, "langpair": f"{src}|{dst}"})
    data = _get(url)
    if str(data.get("responseStatus")) != "200":
        raise RuntimeError(str(data.get("responseDetails")))
    txt = data["responseData"]["translatedText"]
    if "MYMEMORY WARNING" in txt.upper():
        raise RuntimeError("daily limit reached")
    return txt


def _gtx(chunk, src, dst):
    url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode(
        {"client": "gtx", "sl": src, "tl": dst, "dt": "t", "q": chunk})
    data = _get(url)
    return "".join(seg[0] for seg in data[0] if seg and seg[0])


def _google_official(chunk, src, dst, key):
    body = urllib.parse.urlencode({"q": chunk, "source": src, "target": dst, "format": "text", "key": key}).encode()
    req = urllib.request.Request("https://translation.googleapis.com/language/translate/v2", data=body, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        try:
            msg = json.loads(ex.read().decode("utf-8"))["error"]["message"]
        except Exception:
            msg = str(ex)
        raise RuntimeError("Google Translate: " + msg) from ex
    import html
    return html.unescape(data["data"]["translations"][0]["translatedText"])


def translate(text, src="en", dst="ar", key=None):
    """With a Google Cloud API key the official service is used (errors are shown, no silent fallback)."""
    out = []
    for ch in _chunks(text):
        if key:
            out.append(_google_official(ch, src, dst, key))
            continue
        try:
            out.append(_mymemory(ch, src, dst))
        except Exception:
            try:
                out.append(_gtx(ch, src, dst))
            except Exception as ex:  # noqa: BLE001
                raise RuntimeError("Could not reach the translation service.\nCheck the internet connection.") from ex
    return "\n".join(out)
