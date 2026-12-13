"""Plain words for a model provider whose breaker is open or half-open.

The daemon alone holds each service's base_url and knows what each role does, so it
words every breaker warning here, once. GET /api/services serves these lines and every
surface prints them as they are, adding only its own glyph or colour.
"""

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlparse

# The roles GET /api/services lists, in its order, each with what stops while its
# service's breaker is not closed. get_services walks this table, so a role cannot be
# served without its words.
ROLES: tuple[tuple[str, str], ...] = (
    ("light", "summaries"),
    ("kind", "grouping, interest, content-type and injection checks"),
    ("compile", "interest-question updates"),
    ("condense", "story write-ups"),
    ("composite", "story write-ups"),
)

# A provider named by its company: the domain itself or any subdomain of it.
_PROVIDER_DOMAINS = (
    ("openrouter.ai", "OpenRouter"),
    ("anthropic.com", "Anthropic"),
    ("openai.com", "OpenAI"),
)


def _is_loopback_address(host: str) -> bool:
    """Whether host is an IP address on the loopback network, in any spelling:
    127.0.0.0/8, ::1, or an IPv4-mapped 127.x address."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def provider_name(base_url: str) -> str:
    """The provider a base_url reaches, named from its hostname alone: never its
    userinfo, port, path or scheme, so nothing secret leaves in the name."""
    try:
        host = urlparse(base_url).hostname
    except ValueError:
        host = None
    if not host:
        return "Unknown provider"
    if host == "localhost" or _is_loopback_address(host):
        return "Local model server"
    for domain, name in _PROVIDER_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return name
    return host


def paused_text(roles: Iterable[str]) -> str:
    """What the roles pause: each distinct phrase once, in ROLES order, joined by '; '."""
    named = set(roles)
    phrases: list[str] = []
    for role, phrase in ROLES:
        if role in named and phrase not in phrases:
            phrases.append(phrase)
    return "; ".join(phrases)


def retry_text(services: Iterable[dict]) -> str:
    """When the soonest of these not-closed services is tried again: now, when any is
    half_open or has no recovery time left, else its minutes left rounded up."""
    seconds: list[int] = []
    for service in services:
        left = service["recovery_in_seconds"]
        if service["state"] == "half_open" or not left:
            return "retrying now"
        seconds.append(left)
    return f"retrying in {-(-min(seconds) // 60)} min"


def breaker_warnings(services: Iterable[dict]) -> list[str]:
    """One warning line per provider with a breaker not closed, in order of the
    provider's first appearance among `services` as GET /api/services serves them:
    who is out of credit or rate-limited, when it is retried, and what is paused."""
    by_provider: dict[str, list[dict]] = {}
    for service in services:
        if service["state"] != "closed":
            by_provider.setdefault(service["provider"], []).append(service)
    return [
        f"{provider} out of credit or rate-limited, {retry_text(group)} — "
        f"{paused_text(role for service in group for role in service['roles'])} paused"
        for provider, group in by_provider.items()
    ]
