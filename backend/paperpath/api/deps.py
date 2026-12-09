"""FastAPI dependencies shared by routers."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from paperpath.db import Database
from paperpath.services.runtime import Runtime


def runtime(request: Request) -> Runtime:
    rt: Runtime = request.app.state.runtime
    return rt


def db(request: Request) -> Database:
    database: Database = request.app.state.runtime.db
    return database


DB = Annotated[Database, Depends(db)]
RT = Annotated[Runtime, Depends(runtime)]
