"""Program, channel and campaign names as they appear in the source files."""

import pytest
from pydantic import ValidationError

from moringa_pipeline.transform.mappings import Mappings

# Every distinct program value in leads.csv and applications.csv.
PROGRAM_VALUES = {
    "Data Science": "data-science", "data science": "data-science", "Data Science ": "data-science",
    "DS": "data-science",
    "Full-Stack Software Engineering": "software-engineering",
    "Software Engineering": "software-engineering", "software engineering": "software-engineering",
    "SE": "software-engineering", "Software Eng": "software-engineering",
    "UI/UX Design": "ui-ux-design", "ui/ux design": "ui-ux-design", "UX Design": "ui-ux-design",
    "UI/UX": "ui-ux-design",
    "Cybersecurity": "cybersecurity", "cybersecurity": "cybersecurity",
    "Cyber Security": "cybersecurity", "CYBER": "cybersecurity",
}  # fmt: skip

# Every distinct `source` value in leads.csv.
SOURCE_VALUES = {
    "Organic": "Organic", "Referral": "Referral", "WhatsApp": "WhatsApp", "Events": "Events",
    "FB": "Facebook", "Facebook Ads": "Facebook", "Facebook": "Facebook", "facebook": "Facebook",
    "Google Ads": "Google Ads", "google": "Google Ads", "Google": "Google Ads",
    "instagram": "Instagram", "IG": "Instagram", "Instagram": "Instagram",
    "linkedin": "LinkedIn", "LI": "LinkedIn", "LinkedIn": "LinkedIn",
    "tiktok": "TikTok", "TikTok": "TikTok", "Tik Tok": "TikTok",
}  # fmt: skip


def test_every_program_value_in_the_data_maps_to_a_lineage(mappings):
    for raw, lineage in PROGRAM_VALUES.items():
        assert mappings.program_lineage(raw) == lineage, raw
    assert mappings.program_lineage("Blockchain") is None


def test_every_source_value_in_the_data_maps_to_a_channel(mappings):
    for raw, channel in SOURCE_VALUES.items():
        assert mappings.channel(raw) == channel, raw
    assert mappings.channel("Billboard") is None


@pytest.mark.parametrize(
    "raw",
    ["Facebook April - Data Science", "facebook-data-science-2026-04", "FB_Apr_DS"],
    ids=["title", "slug", "code"],
)
def test_three_salesforce_formats_resolve_to_one_campaign(mappings, raw):
    campaign = mappings.lead_campaign(raw)

    assert campaign.code == "facebook-data-science"
    assert campaign.name == "Facebook - Data Science"
    assert campaign.channel == "Facebook" and campaign.is_paid


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("googleads-uiux-design-2025-12", "google-ads-ui-ux-design"),
        ("GA_Jun_UX", "google-ads-ui-ux-design"),
        ("Google December - UI/UX Design", "google-ads-ui-ux-design"),
        ("TT_May_BRAND", "tiktok-brand-awareness"),
        ("LinkedIn September - Cybersecurity", "linkedin-cybersecurity"),
        ("instagram-software-engineering-2026-03", "instagram-software-engineering"),
    ],
)
def test_channel_and_topic_codes(mappings, raw, code):
    assert mappings.lead_campaign(raw).code == code


def test_named_and_unknown_campaigns(mappings):
    career_fair = mappings.lead_campaign("Career Fair UoN")
    assert (career_fair.code, career_fair.channel, career_fair.is_paid) == (
        "career-fair-uon",
        "Events",
        False,
    )
    assert mappings.lead_campaign("Spring Mystery Promo") is None
    assert mappings.lead_campaign("FB_Smarch_DS") is None  # not a month
    assert mappings.is_no_campaign("") and mappings.is_no_campaign(" n/a ")
    assert not mappings.is_no_campaign("Referral Program")


def test_spend_sheet_campaign_must_agree_with_its_channel_column(mappings):
    assert mappings.spend_campaign("Google - Data Science", "Google Ads").code == (
        "google-ads-data-science"
    )
    assert mappings.spend_campaign("Facebook - Brand Awareness", "Facebook").code == (
        "facebook-brand-awareness"
    )
    assert mappings.spend_campaign("Google - Data Science", "Facebook") is None


def test_an_alias_used_for_two_targets_is_refused():
    with pytest.raises(ValidationError, match="maps to"):
        Mappings.model_validate(
            {
                "programs": {"data-science": ["DS"], "design-systems": ["ds"]},
                "channels": {},
                "campaign_topics": {},
                "named_campaigns": {},
                "no_campaign_values": [],
            }
        )
