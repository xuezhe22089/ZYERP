# -*- coding: utf-8 -*-
import threading
import time

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import database
import inspection_api
from api import (auth_routes, masterdata_routes, order_routes,
                 pages_routes, production_routes, raw_routes,
                 report_routes, scrap_request_routes)
from auth import mobile_entry_only
from common import STATIC_DIR
from version import APP_VERSION

database.init_db()

app = FastAPI(title="志盈米业进销存 ERP", version=APP_VERSION)
app.include_router(inspection_api.router)


def _backup_loop():
    while True:
        time.sleep(6 * 3600)
        try:
            database.backup_database()
        except Exception:
            pass


threading.Thread(target=_backup_loop, daemon=True).start()

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.middleware("http")(mobile_entry_only)

app.include_router(auth_routes.router)
app.include_router(masterdata_routes.router)
app.include_router(raw_routes.router)
app.include_router(production_routes.router)
app.include_router(order_routes.router)
app.include_router(scrap_request_routes.router)
app.include_router(report_routes.router)
app.include_router(pages_routes.router)
