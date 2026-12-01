"""Login page and the check in front of every page, when a password is set."""

from __future__ import annotations

import math
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import app as nicegui_app, ui
from starlette.middleware.base import BaseHTTPMiddleware

from ..core.auth import Throttle, login_token, password_ok
from .theme import DARK_CSS, theme_switch

OPEN_PATHS = {"/login"}


def _safe_target(target: str) -> str:
    """Only go back to a page of this app after logging in (not to another site)."""
    return target if target.startswith("/") and not target.startswith("//") and "\\" not in target else "/"


def signed_in(token: str) -> bool:
    return nicegui_app.storage.user.get("login") == token


def setup_login(password: str, secret: str) -> None:
    """Every page needs the password first; /login asks for it."""
    token = login_token(password, secret)
    throttle = Throttle()

    class LoginRequired(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            path = request.url.path
            if path.startswith("/_nicegui") or path in OPEN_PATHS or signed_in(token):
                return await call_next(request)
            return RedirectResponse(f"/login?next={quote(path)}")

    nicegui_app.add_middleware(LoginRequired)

    @ui.page("/login")
    def login(next: str = "/"):
        target = _safe_target(next)
        if signed_in(token):
            ui.navigate.to(target)
            return
        ui.add_css(DARK_CSS)
        address = ui.context.client.ip or "?"

        def attempt():
            wait = throttle.wait(address)
            if wait > 0:
                secs = math.ceil(wait)
                message.text = f"Too many wrong passwords. Try again in {secs} second{'s' if secs != 1 else ''}."
                return
            if password_ok(field.value or "", password):
                throttle.succeeded(address)
                nicegui_app.storage.user["login"] = token
                ui.navigate.to(target)
            else:
                throttle.failed(address)
                field.value = ""
                message.text = "That isn't the password."

        with ui.column().classes("absolute-center items-stretch gap-3 w-80"):
            with ui.row().classes("items-center justify-between"):
                ui.label("CBL Studio").classes("text-2xl font-bold")
                theme_switch()
            field = ui.input("Password", password=True, password_toggle_button=True) \
                .props("autofocus outlined").on("keydown.enter", attempt)
            ui.button("Log in", on_click=attempt)
            message = ui.label().classes("text-negative text-sm")


def logout_button() -> None:
    def out():
        nicegui_app.storage.user.pop("login", None)
        ui.navigate.to("/login")

    ui.button(icon="logout", on_click=out).props("flat round").tooltip("Log out")
