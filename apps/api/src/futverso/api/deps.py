"""Shared FastAPI dependencies."""

from typing import Annotated, cast

from fastapi import Depends, Request

from futverso.core.config import Settings
from futverso.core.db import SessionDep, get_session


def get_app_settings(request: Request) -> Settings:
    """Return the settings instance the application was built with."""
    return cast(Settings, request.app.state.settings)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]

__all__ = ["SessionDep", "SettingsDep", "get_app_settings", "get_session"]
