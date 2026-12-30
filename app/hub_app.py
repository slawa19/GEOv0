"""GEO Core ASGI entry point."""

from app.application import create_app
from app.openapi_postprocess import install_openapi

app = create_app()
install_openapi(app)
