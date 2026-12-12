"""Organization rows merged into a canonical row of the same institution.

Each entry keeps the retired slug and Hugging Face handle so old ``/orgs/``
links redirect and curation resolves the handle to the canonical row instead of
re-creating the duplicate.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MergedOrganization:
    slug: str
    hf_slug: str
    canonical_slug: str


MERGED_ORGANIZATIONS: tuple[MergedOrganization, ...] = (
    MergedOrganization("googledeepmind", "GoogleDeepMind", "google"),
    MergedOrganization("microsoftresearch", "MicrosoftResearch", "microsoft"),
    MergedOrganization("university-of-california-berkeley", "UCBerkeley", "berkeley"),
    MergedOrganization("chinese-university-of-hong-kong", "CUOHK", "cuhk-cse"),
    MergedOrganization("university-of-hong-kong", "HKUCDS", "hkuhk"),
    MergedOrganization(
        "the-hong-kong-university-of-science-and-technology",
        "hongkongust",
        "hkust",
    ),
    MergedOrganization("jilin-university", "jilinuniversity", "jilinuniversity001"),
    MergedOrganization("southeast-univeristy", "SoutheastU", "southeast-university"),
    MergedOrganization("university-of-california-san-diego", "UCSD26", "ucsandiego"),
    MergedOrganization("university-of-toronto", "uoft", "universityoftoronto"),
    MergedOrganization("staraj3", "staraj3", "uts-research"),
    MergedOrganization(
        "nationaltaiwan", "nationaltaiwan", "national-taiwan-university"
    ),
    MergedOrganization("tongji", "Tongji", "tongjiuniversity"),
    MergedOrganization("oppoai", "OppoAI", "oppoer"),
    MergedOrganization("gigaai-research", "GigaAI-Research", "open-gigaai"),
    MergedOrganization("kaist", "KAIST", "kaist-ai"),
)

ORGANIZATION_SLUG_ALIASES = {
    item.slug: item.canonical_slug for item in MERGED_ORGANIZATIONS
}
CANONICAL_SLUG_BY_HF_HANDLE = {
    item.hf_slug.lower(): item.canonical_slug for item in MERGED_ORGANIZATIONS
}


def merged_into(slug: str | None = None, hf_slug: str | None = None) -> str | None:
    if slug and slug in ORGANIZATION_SLUG_ALIASES:
        return ORGANIZATION_SLUG_ALIASES[slug]
    if hf_slug:
        return CANONICAL_SLUG_BY_HF_HANDLE.get(hf_slug.strip().lower())
    return None
