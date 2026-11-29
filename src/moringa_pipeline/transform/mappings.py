"""Business mappings from conf/mappings.yaml, and the lookups built from them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml
from pydantic import BaseModel, model_validator

from moringa_pipeline.transform.normalise import MONTH_PATTERN, alias_key, slug


class ChannelConfig(BaseModel):
    paid: bool
    aliases: list[str]


@dataclass(frozen=True)
class Campaign:
    """A campaign resolved from a free-text name."""

    code: str  # stable key, e.g. facebook-data-science or referral-program
    name: str  # display name, e.g. "Facebook - Data Science"
    channel: str
    is_paid: bool


class Mappings(BaseModel):
    programs: dict[str, list[str]]
    channels: dict[str, ChannelConfig]
    campaign_topics: dict[str, list[str]]
    named_campaigns: dict[str, str]
    no_campaign_values: list[str]

    @model_validator(mode="after")
    def _check(self) -> Mappings:
        # Build every lookup now so a clash or bad reference fails when the config loads.
        for lookup in ("program_lookup", "channel_lookup", "topic_lookup", "named_lookup"):
            getattr(self, lookup)
        return self

    @staticmethod
    def _lookup(groups: dict[str, list[str]], what: str) -> dict[str, str]:
        lookup: dict[str, str] = {}
        for target, aliases in groups.items():
            for alias in [target, *aliases]:
                key = alias_key(alias)
                if lookup.get(key, target) != target:
                    raise ValueError(
                        f"{what} alias {alias!r} maps to {lookup[key]!r} and {target!r}"
                    )
                lookup[key] = target
        return lookup

    @cached_property
    def program_lookup(self) -> dict[str, str]:
        return self._lookup(self.programs, "program")

    @cached_property
    def channel_lookup(self) -> dict[str, str]:
        return self._lookup({c: cfg.aliases for c, cfg in self.channels.items()}, "channel")

    @cached_property
    def topic_lookup(self) -> dict[str, str]:
        return self._lookup(self.campaign_topics, "campaign topic")

    @cached_property
    def named_lookup(self) -> dict[str, Campaign]:
        lookup = {}
        for name, channel in self.named_campaigns.items():
            if channel not in self.channels:
                raise ValueError(f"named campaign {name!r} has unknown channel {channel!r}")
            lookup[alias_key(name)] = Campaign(
                slug(name), name, channel, self.channels[channel].paid
            )
        return lookup

    # --- lookups ---------------------------------------------------------------------

    def program_lineage(self, value: str | None) -> str | None:
        return self.program_lookup.get(alias_key(value)) if value else None

    def channel(self, value: str | None) -> str | None:
        return self.channel_lookup.get(alias_key(value)) if value else None

    def is_no_campaign(self, value: str | None) -> bool:
        cleaned = (value or "").strip().lower()
        return cleaned in {v.strip().lower() for v in self.no_campaign_values}

    def paid_campaign(self, channel_token: str, topic_token: str) -> Campaign | None:
        """Combine a channel name and a topic into the canonical paid campaign."""
        channel = self.channel(channel_token)
        topic = self.topic_lookup.get(alias_key(topic_token))
        if not channel or not topic or not self.channels[channel].paid:
            return None
        return Campaign(f"{slug(channel)}-{slug(topic)}", f"{channel} - {topic}", channel, True)

    def lead_campaign(self, value: str | None) -> Campaign | None:
        """Resolve a Salesforce campaign name. None means it matches no known format.

        Salesforce writes paid campaigns three ways, each naming a channel, a topic and the
        month (the month is not needed: spend is matched by the lead's created month):

        * ``Facebook April - Data Science``
        * ``facebook-data-science-2026-04`` (``googleads-uiux-design-...``)
        * ``FB_Apr_DS``
        """
        if not value:
            return None
        text = value.strip()
        if named := self.named_lookup.get(alias_key(text)):
            return named
        for pattern in (_TITLE_FORMAT, _SLUG_FORMAT, _CODE_FORMAT):
            if m := pattern.match(text):
                return self.paid_campaign(m["channel"], m["topic"])
        return None

    def spend_campaign(self, name: str | None, channel_column: str | None) -> Campaign | None:
        """Resolve a campaigns.csv row: name ``Google - Data Science`` plus its channel column.

        The channel named in the campaign must agree with the channel column.
        """
        m = _SPEND_FORMAT.match((name or "").strip())
        if not m or self.channel(m["channel"]) != self.channel(channel_column):
            return None
        return self.paid_campaign(m["channel"], m["topic"])


_TITLE_FORMAT = re.compile(
    rf"^(?P<channel>[A-Za-z ]+?) (?:{MONTH_PATTERN}) - (?P<topic>.+)$", re.IGNORECASE
)
_SLUG_FORMAT = re.compile(r"^(?P<channel>[a-z]+)-(?P<topic>[a-z-]+)-\d{4}-\d{2}$")
_CODE_FORMAT = re.compile(
    rf"^(?P<channel>[A-Z]{{2}})_(?:{MONTH_PATTERN})_(?P<topic>[A-Z]+)$", re.IGNORECASE
)
_SPEND_FORMAT = re.compile(r"^(?P<channel>.+?) - (?P<topic>.+)$")


def load_mappings(path: Path) -> Mappings:
    with open(path, encoding="utf-8") as fh:
        return Mappings.model_validate(yaml.safe_load(fh))
