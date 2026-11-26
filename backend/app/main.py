import importlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.chat import manager as chat_manager
from app.chat import router as chat_router
from app.chat import side as chat_side
from app.chat import side_router as chat_side_router
from app.db.pool import close_db, init_db
from app import llmconf
from app import settings_router
from app.tasks import router as tasks_router
from app.tasks import templates as templates_router
from app.tasks.service import TaskError

log = logging.getLogger("app")


def _optional(module: str):
    """Import a module owned by another agent; None if it does not exist yet."""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name and module.startswith(e.name) or e.name == module:
            log.warning("optional module %s missing", module)
            return None
        raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await init_db()
    try:  # LLM settings saved from the UI override the LLM_* environment
        await llmconf.load(pool)
    except Exception:
        log.exception("loading LLM settings failed")
    try:  # chat turns that were running when the server stopped get a closing result row
        await chat_manager.recover_interrupted(pool)
    except Exception:
        log.exception("chat recovery failed")
    try:  # side questions that were running when the server stopped become "interrupted"
        await chat_side.recover_interrupted(pool)
    except Exception:
        log.exception("side question recovery failed")
    manager = _optional("app.runner.manager")
    if manager:
        manager.register()
    try:
        yield
    finally:
        try:  # cancel running chat turns and let them write their result rows (needs the pool, so before close_db)
            await chat_manager.shutdown()
        except Exception:
            log.exception("chat shutdown failed")
        try:  # stop running side questions (also needs the pool)
            await chat_side.shutdown()
        except Exception:
            log.exception("side question shutdown failed")
        if manager and hasattr(manager, "shutdown"):
            await manager.shutdown()
        try:  # kill background tasks / PTY sessions of the SDK tools
            from app.tools.sdk import background as _bg
            await _bg.shutdown()
        except Exception:
            log.exception("sdk background shutdown failed")
        await close_db()


app = FastAPI(title="task-tools-lite", lifespan=lifespan)
app.include_router(tasks_router.router)
app.include_router(templates_router.router)
app.include_router(settings_router.router)
app.include_router(chat_router.router)
app.include_router(chat_side_router.router)
_tools = _optional("app.tools.router")
if _tools:
    app.include_router(_tools.router)


@app.exception_handler(TaskError)
async def task_error(_: Request, exc: TaskError) -> JSONResponse:
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code)


@app.get("/api/health")
async def health() -> dict:
    manager = _optional("app.runner.manager")
    return {"ok": True, "runner": bool(manager and manager.enabled())}
