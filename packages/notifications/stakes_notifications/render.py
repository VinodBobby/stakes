"""Safe deterministic email rendering shared by previews and the worker."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser

_MERGE_VARIABLE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")
_ATTRIBUTE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_BUILTIN_VARIABLES = frozenset(
    {
        "first_name",
        "last_name",
        "display_name",
        "account_name",
        "list_name",
        "unsubscribe_url",
        "preferences_url",
        "app_url",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "address",
        "blockquote",
        "br",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "hr",
        "li",
        "p",
        "table",
        "td",
        "th",
        "tr",
    }
)


class RenderError(ValueError):
    """A notification body cannot be rendered safely."""


@dataclass(frozen=True)
class EmailRenderContext:
    """Recipient-safe values available to an email body and layout."""

    values: Mapping[str, str]
    attributes: Mapping[str, str]
    list_name: str | None = None
    unsubscribe_url: str | None = None
    preferences_url: str | None = None
    postal_address: str | None = None
    is_security: bool = False


@dataclass(frozen=True)
class RenderedEmail:
    """A ready-to-send multipart/alternative email representation."""

    subject: str
    html: str
    text: str


def validate_merge_variables(body: str) -> set[str]:
    """Return used variables or reject a variable outside the supported grammar."""

    variables = set(_MERGE_VARIABLE.findall(body))
    for variable in variables:
        if variable in _BUILTIN_VARIABLES:
            continue
        if variable.startswith("attr.") and _ATTRIBUTE_NAME.fullmatch(variable[5:]):
            continue
        raise RenderError(f"Unsupported merge variable: {variable}")
    return variables


def render_email(
    *,
    subject: str,
    html_body: str,
    context: EmailRenderContext,
    text_body: str | None = None,
    max_html_bytes: int = 100_000,
) -> RenderedEmail:
    """Render escaped merge values, the shared footer, and a plain-text part."""

    if "\r" in subject or "\n" in subject:
        raise RenderError("Email subject cannot include line breaks.")
    rendered_subject = render_merge_variables(subject, context, html_escape=False)
    rendered_body = render_merge_variables(html_body, context, html_escape=True)
    rendered_html = base_layout(rendered_body, context)
    if len(rendered_html.encode("utf-8")) > max_html_bytes:
        raise RenderError("Rendered HTML exceeds the configured size limit.")
    rendered_text = (
        render_merge_variables(text_body, context, html_escape=False)
        if text_body is not None
        else html_to_text(rendered_html)
    )
    return RenderedEmail(
        subject=rendered_subject,
        html=rendered_html,
        text=rendered_text,
    )


def render_merge_variables(
    template: str,
    context: EmailRenderContext,
    *,
    html_escape: bool,
) -> str:
    """Replace only supported ``{{value}}`` placeholders without template logic."""

    validate_merge_variables(template)

    def replace(match: re.Match[str]) -> str:
        variable = match.group(1)
        value = _value_for(variable, context)
        return escape(value, quote=True) if html_escape else value

    return _MERGE_VARIABLE.sub(replace, template)


def base_layout(body_html: str, context: EmailRenderContext) -> str:
    """Wrap sanitized body HTML with the common responsive email footer."""

    if context.is_security:
        footer = "<p>This is an account security notice from Stakes.</p>"
    else:
        if not (
            context.list_name
            and context.unsubscribe_url
            and context.preferences_url
            and context.postal_address
        ):
            raise RenderError("List emails require links and a postal address.")
        postal_address = escape(context.postal_address, quote=True)
        footer = (
            "<p>You're receiving this because you subscribed to "
            f"{escape(context.list_name, quote=True)}.</p>"
            f'<p><a href="{escape(context.unsubscribe_url, quote=True)}">'
            "Unsubscribe</a> · "
            f'<a href="{escape(context.preferences_url, quote=True)}">'
            "Manage preferences</a></p>"
            f"<p>{postal_address}</p>"
        )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="color-scheme" content="light dark"></head>'
        '<body style="margin:0;padding:0"><table role="presentation" '
        'width="100%"><tr><td align="center"><table role="presentation" '
        'width="600" style="max-width:600px;width:100%"><tr><td '
        'style="padding:24px;font-family:Arial,sans-serif">'
        f"{body_html}<hr>{footer}</td></tr></table></td></tr></table></body></html>"
    )


def html_to_text(value: str) -> str:
    """Derive readable plain text while preserving link destinations."""

    parser = _HtmlToText()
    parser.feed(value)
    parser.close()
    return parser.text()


def _value_for(variable: str, context: EmailRenderContext) -> str:
    if variable.startswith("attr."):
        return str(context.attributes.get(variable[5:], ""))
    if variable == "first_name":
        return str(context.values.get(variable) or "there")
    if variable == "list_name":
        return context.list_name or ""
    if variable == "unsubscribe_url":
        return context.unsubscribe_url or ""
    if variable == "preferences_url":
        return context.preferences_url or ""
    return str(context.values.get(variable, ""))


class _HtmlToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._links: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS:
            self._newline()
        if tag == "a":
            self._links.append(dict(attrs).get("href"))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._links:
            href = self._links.pop()
            if href:
                self._parts.append(f" ({href})")
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_data(self, data: str) -> None:
        if data:
            self._parts.append(data)

    def text(self) -> str:
        result = "".join(self._parts)
        lines = (" ".join(line.split()) for line in result.splitlines())
        return "\n".join(line for line in lines if line).strip()

    def _newline(self) -> None:
        if self._parts and not self._parts[-1].endswith("\n"):
            self._parts.append("\n")
