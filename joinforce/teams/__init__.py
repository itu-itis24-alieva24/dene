"""Team management and membership module."""

from flask import Blueprint

bp = Blueprint("teams", __name__, url_prefix="/teams")

from . import routes, invitations  # noqa: E402, F401

