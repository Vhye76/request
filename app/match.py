import difflib
import re
import unicodedata

FILLER = frozenset({
    "a", "an", "the", "and", "in", "of", "on", "at", "to", "for", "with", "from", "by", "or",
})
WORD = re.compile(r"[a-z0-9]+")


def words(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return WORD.findall(text.lower().replace("&", " and "))


def key_words(text):
    found = words(text)
    kept = [w for w in found if w not in FILLER]
    return kept or found


def variants(query):
    query = str(query or "").strip()
    out = [query]
    stripped = " ".join(key_words(query))
    if stripped and stripped != " ".join(words(query)):
        out.append(stripped)
    return out


def score(query, *titles):
    wanted = key_words(query)
    if not wanted:
        return 0.0
    best = 0.0
    for title in titles:
        have = key_words(title)
        if not have:
            continue
        if have == wanted:
            return 1.0
        ratio = difflib.SequenceMatcher(None, " ".join(wanted), " ".join(have)).ratio()
        covered = sum(1 for w in wanted if w in have) / len(wanted)
        best = max(best, ratio, 0.95 * covered)
    return best
