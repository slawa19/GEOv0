"""Installed as app.config in the Core image."""

from app.settings import CoreSettings as Settings
from app.settings import canonicalize_http_origin as canonicalize_http_origin

settings = Settings()
