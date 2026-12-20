"""
Local D&D SRD reference catalogue with fuzzy name search and exact lookup.

Loads the frozen snapshot files (dnd_reference_full_<ruleset>_v2.json) once,
builds an exact (ruleset, resourceType, index) dictionary plus per-year
searchable name lists, and exposes the two tool handlers used by the model:
SearchLocalDndReference and LookupDndReference. No network access occurs here.
"""
import json
import unicodedata
from pathlib import Path

from rapidfuzz import fuzz, process

BASE_DIR = Path(__file__).resolve().parents[2]
CATALOGUE_FILES = {
    "2014": BASE_DIR / "dnd_reference_full_2014_v2.json",
    "2024": BASE_DIR / "dnd_reference_full_2024_v2.json",
}
SUPPORTED_RESOURCE_TYPES = (
    "spells",
    "magic-items",
    "equipment",
    "rules",
    "rule-sections",
    "weapon-properties",
)
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
SCORE_CUTOFF = 70

exact = {}
searchNames = {}
availableTypes = {}
availableRulesets = []
loadError = None


# Normalize reference names before fuzzy matching.
#
# @param text Text.
# @return value - Normalize reference names before fuzzy matching.
def _NormalizeName(text):
    normalized = unicodedata.normalize("NFKC", str(text)).casefold()
    return " ".join(normalized.split())
# _NormalizeName


# Index each edition's catalog for exact lookup and fuzzy search.
def _LoadCatalogs():
    global loadError
    if exact or loadError:
        return
    for ruleset, path in CATALOGUE_FILES.items():
        if not path.exists():
            loadError = f"Catalogue file missing: {path.name}"
            continue
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as error:
            loadError = f"Catalogue file invalid: {path.name}: {error}"
            continue
        names = []
        types = set()
        for position, record in enumerate(records):
            if record.get("ruleset") != ruleset:
                continue
            key = (ruleset, record["resourceType"], record["index"])
            if key in exact:
                loadError = f"Duplicate record key {key} in {path.name}"
                continue
            exact[key] = record
            names.append((record["name"], record["index"], record["resourceType"], position))
            types.add(record["resourceType"])
        searchNames[ruleset] = names
        availableTypes[ruleset] = types
        availableRulesets.append(ruleset)
# _LoadCatalogs


# Describe why one edition did not yield a usable result.
#
# @param ruleset Edition of the D&D catalog to search.
# @param reason Reason.
# @return value - Describe why one edition did not yield a usable result.
def _SearchFailure(
    ruleset,
    reason,
):
    return {"ruleset": ruleset, "outcome": reason}
# _SearchFailure


# Search one edition for matching reference names and resource types.
#
# @param query Reference name or search text provided by the model.
# @param ruleset Edition of the D&D catalog to search.
# @param resourceType Resource category supported by the selected catalog.
# @param limit Maximum number of matching references to return.
# @return tuple - Matches and the lookup outcome when no match is usable.
def _SearchYear(
    query,
    ruleset,
    resourceType,
    limit,
):
    if ruleset not in searchNames:
        return None, _SearchFailure(ruleset, "CATALOG_UNAVAILABLE")
    if resourceType and resourceType not in availableTypes.get(ruleset, set()):
        return None, _SearchFailure(ruleset, "UNSUPPORTED_RESOURCE_TYPE")

    entries = [
        entry for entry in searchNames[ruleset]
        if resourceType is None or entry[2] == resourceType
    ]
    normalizedQuery = _NormalizeName(query)

    exact = [
        entry for entry in entries
        if entry[1] == query or _NormalizeName(entry[0]) == normalizedQuery
    ]
    if exact:
        return exact[:limit], None

    scored = process.extract(
        normalizedQuery,
        [entry[0] for entry in entries],
        scorer=fuzz.WRatio,
        processor=_NormalizeName,
        limit=limit,
        score_cutoff=SCORE_CUTOFF,
    )
    if not scored:
        return None, _SearchFailure(ruleset, "NO_MATCH")
    matched = [entries[index] for _, _, index in scored]
    return matched, None
# _SearchYear


# Search the requested edition, then try the other edition if needed.
#
# @param query Reference name or search text provided by the model.
# @param ruleset Edition of the D&D catalog to search.
# @param resourceType Resource category supported by the selected catalog.
# @param limit Maximum number of matching references to return.
# @return dict - Matching references with edition metadata or a lookup failure.
def SearchLocalDndReference(
    query,
    ruleset,
    resourceType=None,
    limit=DEFAULT_LIMIT,
):
    _LoadCatalogs()
    if not isinstance(query, str) or not query.strip():
        return {"success": False, "code": "INVALID_ARGUMENT", "message": "query must be a non-empty string"}
    if ruleset not in CATALOGUE_FILES:
        return {
            "success": False,
            "code": "UNSUPPORTED_RULESET",
            "message": f"Unsupported ruleset '{ruleset}'.",
            "availableRulesets": sorted(CATALOGUE_FILES),
        }
    if resourceType is not None and resourceType not in SUPPORTED_RESOURCE_TYPES:
        return {
            "success": False,
            "code": "INVALID_ARGUMENT",
            "message": f"Unknown resourceType '{resourceType}'.",
        }
    try:
        limit = max(1, min(MAX_LIMIT, int(limit)))
    except (TypeError, ValueError):
        return {"success": False, "code": "INVALID_ARGUMENT", "message": "limit must be an integer"}

    other = next(year for year in CATALOGUE_FILES if year != ruleset)
    order = [ruleset, other]
    attempts = []
    for year in order:
        matches, failure = _SearchYear(query, year, resourceType, limit)
        if failure:
            attempts.append(failure)
            continue
        fallbackUsed = year != ruleset
        candidates = [
            {"name": name, "index": index, "resourceType": rtype, "ruleset": year}
            for name, index, rtype, _ in matches
        ]
        if fallbackUsed:
            fallbackReason = attempts[0]["outcome"]
        else:
            fallbackReason = None
        if fallbackUsed:
            message = (
                f"No qualifying {ruleset} result ({attempts[0]['outcome']}); "
                f"returning matching {year} references."
            )
        else:
            message = f"Found {len(candidates)} candidate(s) in the {year} catalogue."
        return {
            "success": True,
            "requestedRuleset": ruleset,
            "resolvedRuleset": year,
            "fallbackUsed": fallbackUsed,
            "fallbackReason": fallbackReason,
            "message": message,
            "searchedRulesets": order[: len(attempts) + 1],
            "candidates": candidates,
        }

    if all(a["outcome"] == "NO_MATCH" for a in attempts):
        code = "NO_MATCH"
    else:
        code = "NO_USABLE_RESULT"
    return {
        "success": False,
        "code": code,
        "message": f"No usable D&D reference candidates for '{query}' in either ruleset.",
        "requestedRuleset": ruleset,
        "searchedRulesets": order,
        "attempts": attempts,
    }
# SearchLocalDndReference


# Retrieve a reference by exact edition, resource type, and index.
#
# @param resourceType Resource category supported by the selected catalog.
# @param index Index.
# @param ruleset Edition of the D&D catalog to search.
# @return dict - Exact reference data or a structured lookup failure.
def LookupDndReference(
    resourceType,
    index,
    ruleset,
):
    _LoadCatalogs()
    if ruleset not in CATALOGUE_FILES:
        return {
            "success": False,
            "code": "UNSUPPORTED_RULESET",
            "message": f"Unsupported ruleset '{ruleset}'.",
            "availableRulesets": sorted(CATALOGUE_FILES),
        }
    if resourceType not in SUPPORTED_RESOURCE_TYPES:
        return {
            "success": False,
            "code": "INVALID_ARGUMENT",
            "message": f"Unknown resourceType '{resourceType}'.",
        }
    if not isinstance(index, str) or not index.strip():
        return {"success": False, "code": "INVALID_ARGUMENT", "message": "index must be a non-empty string"}
    if ruleset not in availableRulesets:
        return {
            "success": False,
            "code": "CATALOG_UNAVAILABLE",
            "message": f"Local catalogue for ruleset {ruleset} is missing or invalid.",
        }
    if resourceType not in availableTypes.get(ruleset, set()):
        return {
            "success": False,
            "code": "UNSUPPORTED_RESOURCE_TYPE",
            "message": f"Ruleset {ruleset} has no local '{resourceType}' catalogue.",
            "availableResourceTypes": sorted(availableTypes[ruleset]),
        }
    record = exact.get((ruleset, resourceType, index))
    if record is None:
        return {
            "success": False,
            "code": "NOT_FOUND",
            "message": f"No {ruleset} {resourceType} entry with index '{index}'.",
        }
    return {
        "success": True,
        "ruleset": record["ruleset"],
        "sourceUrl": record["sourceUrl"],
        "data": record["data"],
    }
# LookupDndReference
