"""Production ingress and enrollment policy, separate from chat and memory."""
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import os
import re

from starlette.requests import Request

from .chat_memory import ChatMemory
from .management import trusted_lan_peer

OWNER = re.compile(r"[0-9a-f]{64}")
DNS_NAME = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
SHARED_IPV4 = ip_network("100.64.0.0/10")
EDGE_POP = re.compile(r"[a-z]{3}[0-9]{1,4}")


def single_header(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


def ip_address_or_none(host):
    try:
        address = ip_address(host)
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def internal_edge_peer(host: str) -> bool:
    if trusted_lan_peer(host):
        return True
    address = ip_address_or_none(host)
    return address is not None and address in SHARED_IPV4


@dataclass(frozen=True)
class ProductionConfig:
    host: str
    owners: frozenset[str]
    ingress: str = "railway"

    def secure(self, request: Request) -> bool:
        if single_header(request, "host").lower() != self.host:
            return False
        if request.scope["scheme"] == "https":
            return True
        if request.scope["scheme"] != "http" or request.client is None:
            return False
        if self.ingress == "render-free":
            # Render Free's public socket is reachable only via its TLS-terminating
            # edge; public HTTP is redirected and Free denies inbound private
            # traffic. Never use this mode on a service with private ingress.
            # Forwarded-Proto is a consistency check after the socket-peer check.
            address = ip_address_or_none(request.client.host)
            return (address is not None and not address.is_loopback
                    and internal_edge_peer(str(address))
                    and single_header(request, "x-forwarded-proto") == "https")
        # Only the isolated platform edge is allowed to terminate TLS. Uvicorn
        # leaves the ASGI peer/scheme untouched, and the edge sets both headers.
        return (
            internal_edge_peer(request.client.host)
            and EDGE_POP.fullmatch(single_header(request, "x-railway-edge")) is not None
            and single_header(request, "x-forwarded-proto") == "https"
            and single_header(request, "x-forwarded-host").lower() == self.host
        )

    def enrolled(self, request: Request) -> bool:
        if request.scope["path"] == "/chat":
            token = single_header(request, "x-b7-device-token")
        else:
            auth = single_header(request, "authorization")
            token = auth[7:] if auth.startswith("Bearer ") else ""
        try:
            return ChatMemory.owner(token) in self.owners
        except ValueError:
            return False


def production_config() -> ProductionConfig | None:
    mode = os.getenv("B7_PRODUCTION", "0")
    ingress = os.getenv("B7_INGRESS", "railway")
    if ingress not in {"railway", "render-free"}:
        raise RuntimeError("B7_INGRESS must be railway or render-free.")
    if mode == "0":
        if ingress == "render-free" or os.getenv("RENDER") == "true":
            raise RuntimeError("Render requires B7_PRODUCTION=1.")
        return None
    if mode != "1":
        raise RuntimeError("B7_PRODUCTION must be 0 or 1.")
    for flag in ("B7_ALLOW_INSECURE_MEMORY_HTTP", "B7_MEMORY_DIAGNOSTICS"):
        if os.getenv(flag, "0") != "0":
            raise RuntimeError(f"{flag} must be disabled in production.")
    if ingress == "render-free":
        render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").lower()
        host = os.getenv("B7_PUBLIC_HOST", render_host).lower()
        if os.getenv("RENDER") != "true" or host != render_host or not host.endswith(".onrender.com"):
            raise RuntimeError("Render Free requires the platform's exact onrender.com hostname.")
        if os.getenv("B7_PHONE_MEMORY_ONLY") != "1":
            raise RuntimeError("Render Free requires B7_PHONE_MEMORY_ONLY=1.")
    else:
        if os.getenv("RENDER") == "true":
            raise RuntimeError("Set B7_INGRESS=render-free for this Render Free service.")
        host = (os.getenv("B7_PUBLIC_HOST") or os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").lower()
    if not DNS_NAME.fullmatch(host):
        raise RuntimeError("Set B7_PUBLIC_HOST to the exact public DNS hostname.")
    allowed = os.getenv("B7_ALLOWED_DEVICE_OWNERS", "").strip()
    owners = frozenset(part.strip() for part in allowed.split(",")) if allowed else frozenset()
    if any(not OWNER.fullmatch(owner) for owner in owners):
        raise RuntimeError("B7_ALLOWED_DEVICE_OWNERS must contain SHA-256 device fingerprints.")
    return ProductionConfig(host, owners, ingress)
