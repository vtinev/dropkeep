"""The same contract validates shared files, API requests, and editor drafts."""

from __future__ import annotations

import json
import re
from string import Formatter
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)
from selectolax.lexbor import LexborHTMLParser as HTMLParser

MAX_DOCUMENT_BYTES = 1_000_000
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{1,47}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def public_url(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme not in {"https", "http"}
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ValueError("Use an HTTP(S) URL without credentials")
    if "{" in parts.netloc or "}" in parts.netloc or parts.fragment:
        raise ValueError("URL hosts must be literal; fragments are not supported")
    if any(
        key.casefold()
        in {
            "token",
            "api_key",
            "apikey",
            "key",
            "password",
            "secret",
            "access_token",
            "authorization",
        }
        for key, _ in parse_qsl(parts.query)
    ):
        raise ValueError("Shared source URLs must not contain credentials")
    if parts.port not in (None, 80, 443):
        raise ValueError("Merchant URLs must use port 80 or 443")
    return value


def validate_selector(value: str) -> str:
    for part in value.split("||"):
        if not part.strip():
            raise ValueError("Empty CSS selector")
        try:
            HTMLParser("<html></html>").css(part.strip())
        except Exception as exc:
            raise ValueError(f"Invalid CSS selector: {part}") from exc
    return value


class FieldRule(StrictModel):
    selector: str = Field(min_length=1, max_length=300)
    attr: str | None = Field(default=None, max_length=80)
    multiple: bool = False

    _selector = field_validator("selector")(validate_selector)


SettingId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]


class SettingField(StrictModel):
    """A value a source needs from whoever installs it: an API key, a cookie, a city list.

    Values live on the instance, never in the pack file. Rules use them as
    `{settings.<id>}` in the search URL and in search headers.
    """

    id: SettingId
    label: str = Field(min_length=1, max_length=80)
    type: Literal["text", "secret", "number", "choice"] = "text"
    required: bool = False
    hint: str = Field(default="", max_length=300)
    placeholder: str = Field(default="", max_length=200)
    default: str = Field(default="", max_length=500)
    options: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=30
    )

    @model_validator(mode="after")
    def choices(self):
        if self.type == "choice" and not self.options:
            raise ValueError("A choice setting needs options")
        if self.type == "secret" and self.default:
            raise ValueError("A secret setting cannot ship a default")
        return self


_FORBIDDEN_HEADERS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "upgrade",
    "proxy-authorization",
    "te",
    "trailer",
}


def template_names(value: str) -> set[str]:
    """Placeholder names in a template; rejects format specs and conversions."""
    names = set()
    for _, name, spec, conversion in Formatter().parse(value):
        if name is None:
            continue
        if spec or conversion:
            raise ValueError("Placeholders cannot carry format specs")
        names.add(name)
    return names


def _check_placeholders(names: set[str], allowed: set[str], where: str) -> None:
    for name in names:
        if name in allowed or re.fullmatch(r"settings\.[a-z][a-z0-9_]{0,39}", name):
            continue
        raise ValueError(
            f"{where} supports {', '.join(sorted('{' + a + '}' for a in allowed))}"
            " and {settings.<id>} placeholders"
        )


class SearchRule(StrictModel):
    url: str = Field(max_length=2048)
    max_pages: int = Field(default=2, ge=1, le=5)
    page_start: int = Field(default=1, ge=0, le=1)
    # Sent with every request to the source's allowed hosts; values may use {settings.<id>}.
    headers: dict[str, Annotated[str, Field(max_length=2000)]] = Field(
        default_factory=dict, max_length=10
    )

    @field_validator("url")
    @classmethod
    def template(cls, value: str) -> str:
        public_url(value)
        _check_placeholders(template_names(value), {"query", "page"}, "The search URL")
        return value

    @field_validator("headers")
    @classmethod
    def header_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name, text in value.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}", name):
                raise ValueError(f"Invalid header name: {name!r}")
            if name.casefold() in _FORBIDDEN_HEADERS:
                raise ValueError(f"The {name} header cannot be set")
            if "\n" in text or "\r" in text:
                raise ValueError("Header values must be one line")
            _check_placeholders(template_names(text), set(), "Headers")
        return value

    def setting_ids(self) -> set[str]:
        names = template_names(self.url)
        for text in self.headers.values():
            names |= template_names(text)
        return {name.split(".", 1)[1] for name in names if name.startswith("settings.")}


class HtmlRules(StrictModel):
    type: Literal["html"] = "html"
    search: SearchRule
    item: str = Field(min_length=1, max_length=300)
    fields: dict[str, FieldRule] = Field(min_length=2, max_length=25)
    detail: dict[str, FieldRule] = Field(default_factory=dict, max_length=25)

    _selector = field_validator("item")(validate_selector)

    @model_validator(mode="after")
    def required_fields(self):
        if not {"title", "url"} <= self.fields.keys():
            raise ValueError("HTML rules require title and url fields")
        return self


class JsonRules(StrictModel):
    type: Literal["json"] = "json"
    search: SearchRule
    items: str = Field(default="", max_length=300, pattern=r"^(|/.*)$")
    fields: dict[str, str] = Field(min_length=2, max_length=25)
    detail: dict[str, str] = Field(default_factory=dict, max_length=25)

    @model_validator(mode="after")
    def pointers(self):
        if not {"title", "url"} <= self.fields.keys():
            raise ValueError("JSON rules require title and url fields")
        if any(
            len(p) > 300 or not p.startswith("/")
            for p in [*self.fields.values(), *self.detail.values()]
        ):
            raise ValueError("JSON fields must be JSON Pointers such as /name or /offers/0/price")
        return self


class BuiltinRules(StrictModel):
    type: Literal["builtin"] = "builtin"
    name: str = Field(pattern=r"^[a-z0-9_]{2,48}$")


class SourceDefinition(StrictModel):
    id: Identifier
    name: str = Field(min_length=1, max_length=128)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    language: str = Field(default="en", pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]+)*$")
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    timezone: str = "UTC"
    kind: Literal["retailer", "marketplace", "aggregator", "real_estate", "chain"] = "retailer"
    listing_kind: Literal["secondhand", "real_estate"] | None = None
    base_url: str = Field(max_length=1024)
    allowed_hosts: list[str] = Field(default_factory=list, max_length=10)
    schedule_minutes: int = Field(default=180, ge=10, le=10080)
    rate_limit_rps: float = Field(default=0.2, ge=0.01, le=1, allow_inf_nan=False)
    decimal_separator: Literal[".", ","] = "."
    unavailable: list[str] = Field(
        default_factory=lambda: ["out of stock", "unavailable"], max_length=30
    )
    adapter: Annotated[HtmlRules | JsonRules | BuiltinRules, Field(discriminator="type")]
    settings: list[SettingField] = Field(default_factory=list, max_length=10)

    _url = field_validator("base_url")(public_url)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, KeyError) as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value

    @model_validator(mode="after")
    def hosts_and_fields(self):
        host = urlsplit(self.base_url).hostname
        if not self.allowed_hosts:
            self.allowed_hosts = [host]
        for allowed in self.allowed_hosts:
            if (
                not allowed
                or urlsplit(f"https://{allowed}").hostname != allowed
                or any(c in allowed for c in "/:@{}")
            ):
                raise ValueError("allowed_hosts must contain exact, lowercase hostnames")
        if host not in self.allowed_hosts:
            raise ValueError("base_url must belong to allowed_hosts")
        ids = [setting.id for setting in self.settings]
        if len(ids) != len(set(ids)):
            raise ValueError("Setting ids must be unique")
        if self.adapter.type == "builtin" and self.settings:
            raise ValueError("Built-in adapters declare their own settings")
        if self.adapter.type != "builtin":
            if unknown := self.adapter.search.setting_ids() - set(ids):
                raise ValueError(
                    f"Undeclared settings used in the rules: {', '.join(sorted(unknown))}"
                )
            if self.kind == "chain":
                raise ValueError("Promotion chains currently require a bundled adapter")
            if urlsplit(self.adapter.search.url).hostname not in self.allowed_hosts:
                raise ValueError("Search URL must belong to allowed_hosts")
            supported = {
                "title",
                "url",
                "price",
                "currency",
                "image",
                "description",
                "availability",
                "condition",
                "external_id",
                "seller",
                "city",
                "district",
                "area_m2",
                "rooms",
                "property_type",
                "posted",
            }
            if (self.adapter.fields.keys() | self.adapter.detail.keys()) - supported:
                raise ValueError(f"Supported extraction fields: {', '.join(sorted(supported))}")
        if any(not word or len(word) > 100 for word in self.unavailable):
            raise ValueError("Availability phrases must contain 1-100 characters")
        return self


class SourcePack(StrictModel):
    schema_version: Literal[1] = 1
    id: Identifier
    version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    license: str = Field(default="MIT", max_length=100)
    # Optional details shown before someone installs a shared file.
    maintainer: str = Field(default="", max_length=128)
    homepage: str = Field(default="", max_length=1024)
    countries: list[Annotated[str, Field(pattern=r"^[A-Z]{2}$")]] = Field(
        default_factory=list, max_length=50
    )
    sources: list[SourceDefinition] = Field(min_length=1, max_length=100)

    @field_validator("homepage")
    @classmethod
    def https_homepage(cls, value: str) -> str:
        if value and (not value.startswith("https://") or not urlsplit(value).hostname):
            raise ValueError("The homepage must be an https:// address")
        return value

    @model_serializer(mode="wrap")
    def omit_empty_details(self, handler: SerializerFunctionWrapHandler) -> dict:
        # Files without these details stay identical to those written by earlier versions.
        data = handler(self)
        for key in ("maintainer", "homepage", "countries"):
            if not data.get(key):
                data.pop(key, None)
        return data

    def only_sources(self, ids: list[str]) -> SourcePack:
        """Return a copy holding only the named sources, in pack order."""
        if not ids or not all(ids):
            raise ValueError("Choose at least one store to export")
        known = {source.id for source in self.sources}
        if unknown := sorted(set(ids) - known):
            raise LookupError(f"Unknown stores in this pack: {', '.join(unknown)}")
        return self.model_copy(
            update={"sources": [source for source in self.sources if source.id in set(ids)]}
        )

    @model_validator(mode="after")
    def unique_ids(self):
        if len({source.id for source in self.sources}) != len(self.sources):
            raise ValueError("Source IDs must be unique within a pack")
        return self


def read_pack(document: str) -> SourcePack:
    if len(document.encode()) > MAX_DOCUMENT_BYTES:
        raise ValueError("Source packs must be smaller than 1 MB")
    # JSON is the exchange format. Safe YAML is accepted for hand-written files.
    try:
        raw = json.loads(document)
    except json.JSONDecodeError:
        raw = yaml.safe_load(document)
    return SourcePack.model_validate(raw)


MAX_PROBLEMS = 10
_ADAPTER_TYPES = {"html", "json", "builtin"}


def _store_names(document: str) -> list[str]:
    """Best-effort store names from a document that failed validation."""
    try:
        raw = json.loads(document)
    except json.JSONDecodeError:
        try:
            raw = yaml.safe_load(document)
        except yaml.YAMLError:
            return []
    sources = raw.get("sources") if isinstance(raw, dict) else None
    if not isinstance(sources, list):
        return []
    return [str(s.get("name") or "") if isinstance(s, dict) else "" for s in sources]


def _describe_validation_issue(issue: dict, names: list[str]) -> str:
    loc = list(issue["loc"])
    where = "The pack"
    if len(loc) >= 2 and loc[0] == "sources" and isinstance(loc[1], int):
        index = loc[1]
        name = names[index] if index < len(names) else ""
        where = f'Store {index + 1} ("{name}")' if name else f"Store {index + 1}"
        loc = loc[2:]
    # Drop the adapter-type tag pydantic adds inside the discriminated union.
    loc = [
        part
        for i, part in enumerate(loc)
        if not (part in _ADAPTER_TYPES and i > 0 and loc[i - 1] == "adapter")
    ]
    if not loc:
        if issue["type"] == "model_type" and where == "The pack":
            return "The file is not a source pack: it must contain a JSON object."
        return f"{where}: {issue['msg'].removeprefix('Value error, ')}."
    field = str(loc[-1])
    context = " › ".join(str(part) for part in loc[:-1])
    suffix = f" (in {context})" if context else ""
    if issue["type"] == "missing":
        return f'{where}: "{field}" is missing{suffix}.'
    if issue["type"] == "extra_forbidden":
        return f'{where}: "{field}" is not a known setting{suffix}.'
    message = issue["msg"].removeprefix("Value error, ").rstrip(".")
    if issue["type"] == "value_error":
        # Messages written by our own validators are complete sentences.
        return f"{where}: {message} (in {' › '.join(str(part) for part in loc)})."
    return f'{where}: "{field}": {message}{suffix}.'


def describe_pack_error(exc: Exception, document: str) -> list[str]:
    """Turn a failed import into short sentences a person can act on."""
    if isinstance(exc, yaml.YAMLError):
        mark = getattr(exc, "problem_mark", None)
        line = f" (line {mark.line + 1})" if mark is not None else ""
        return [f"The file is not valid JSON or YAML{line}."]
    if not isinstance(exc, ValidationError):
        return [str(exc)]
    names = _store_names(document)
    problems = [_describe_validation_issue(issue, names) for issue in exc.errors()]
    if len(problems) > MAX_PROBLEMS:
        extra = len(problems) - MAX_PROBLEMS
        problems = [*problems[:MAX_PROBLEMS], f"…and {extra} more."]
    return problems
