"""Production ingress and enrollment policy, separate from chat and memory."""
from dataclasses import dataclass, field
from hmac import compare_digest
from ipaddress import ip_address, ip_network
import logging
import os
import re

from starlette.requests import Request

from .chat_memory import ChatMemory
from .management import trusted_lan_peer

OWNER = re.compile(r"[0-9a-f]{64}")
DNS_NAME = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
SHARED_IPV4 = ip_network("100.64.0.0/10")
EDGE_POP = re.compile(r"[a-z]{3}[0-9]{1,4}")
ORIGIN_KEY = re.compile(r"[A-Za-z0-9_-]{43,128}")
ORIGIN_HEADER = "x-b7-origin-key"
logger = logging.getLogger("uvicorn.error")


def single_header(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


def header_count_failure(request: Request, name: str, label: str) -> str | None:
    count = len(request.headers.getlist(name))
    if count == 0:
        return label + "_missing"
    if count > 1:
        return label + "_duplicate"
    return None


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
    ingress_diagnostics: bool = False
    render_origin_key: str | None = field(default=None, repr=False)

    def transport_failure(self, request: Request) -> str | None:
        failure = header_count_failure(request, "host", "host")
        if failure:
            return failure
        if single_header(request, "host").lower() != self.host:
            return "host_mismatch"
        if self.render_origin_key is not None:
            return self.render_gateway_failure(request)
        if request.scope["scheme"] == "https":
            return None
        if request.scope["scheme"] != "http":
            return "scheme_unsupported"
        if request.client is None:
            return "socket_peer_missing"
        if self.ingress == "render-free":
            # Render Free's public socket is reachable only via its TLS-terminating
            # edge; public HTTP is redirected and Free denies inbound private
            # traffic. Never use this mode on a service with private ingress.
            # Forwarded-Proto is a consistency check after the socket-peer check.
            address = ip_address_or_none(request.client.host)
            if address is None:
                return "socket_peer_not_ip"
            if address.is_loopback:
                return "socket_peer_loopback"
            if not internal_edge_peer(str(address)):
                return "socket_peer_noninternal"
            failure = header_count_failure(request, "x-forwarded-proto", "forwarded_proto")
            if failure:
                return failure
            proto = single_header(request, "x-forwarded-proto")
            if "," in proto:
                return "forwarded_proto_multiple_values"
            return None if proto == "https" else "forwarded_proto_not_https"
        # Only the isolated platform edge is allowed to terminate TLS. Uvicorn
        # leaves the ASGI peer/scheme untouched, and the edge sets both headers.
        railway_trusted = (
            internal_edge_peer(request.client.host)
            and EDGE_POP.fullmatch(single_header(request, "x-railway-edge")) is not None
            and single_header(request, "x-forwarded-proto") == "https"
            and single_header(request, "x-forwarded-host").lower() == self.host
        )
        return None if railway_trusted else "railway_edge_untrusted"

    def render_gateway_failure(self, request: Request) -> str | None:
        # With gateway auth enabled, require proof on every private request.
        # Render's HTTP origin hop is only accepted from a local ingress peer.
        if request.scope["scheme"] == "http":
            if request.client is None or not internal_edge_peer(request.client.host):
                return "render_origin_peer_untrusted"
        elif request.scope["scheme"] != "https":
            return "scheme_unsupported"
        failure = header_count_failure(request, ORIGIN_HEADER, "render_origin_key")
        if failure:
            return failure
        key = single_header(request, ORIGIN_HEADER)
        if not ORIGIN_KEY.fullmatch(key) or not compare_digest(key, self.render_origin_key):
            return "render_origin_key_invalid"
        return None

    def enrollment_failure(self, request: Request) -> str | None:
        if request.scope["path"] == "/chat":
            failure = header_count_failure(request, "x-b7-device-token", "device_token")
            if failure:
                return failure
            token = single_header(request, "x-b7-device-token")
        else:
            auth = single_header(request, "authorization")
            token = auth[7:] if auth.startswith("Bearer ") else ""
        try:
            owner = ChatMemory.owner(token)
        except ValueError:
            return "device_token_invalid"
        if not self.owners:
            return "enrollment_allowlist_empty"
        return None if owner in self.owners else "device_not_enrolled"

    def log_chat_denial(self, request_id: str, status: int, check: str) -> None:
        if self.ingress == "render-free" and self.ingress_diagnostics:
            # Only server-generated IDs and fixed result codes reach the log.
            logger.warning("b7_render_chat_denied request_id=%s status=%d check=%s", request_id, status, check)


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
    diagnostics = os.getenv("B7_RENDER_INGRESS_DIAGNOSTICS", "0") == "1"
    origin_key = os.getenv("B7_RENDER_ORIGIN_KEY")
    if origin_key is not None and (ingress != "render-free" or not ORIGIN_KEY.fullmatch(origin_key)):
        raise RuntimeError("B7_RENDER_ORIGIN_KEY requires Render Free and a 43–128 character base64url value.")
    return ProductionConfig(host, owners, ingress, diagnostics, origin_key)
