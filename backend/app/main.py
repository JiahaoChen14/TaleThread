import json
from pathlib import Path
from typing import Annotated
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import ROOT, Config, PublicConfig, config, public, save_config
from .storage import confined, create_project, ensure_default, workspace

app = FastAPI(title="TaleThread", version="0.1.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
ProjectPath = Annotated[Path, Depends(workspace)]


@app.middleware("http")
async def same_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and request.method not in {"HEAD", "GET", "OPTIONS"}:
        from urllib.parse import urlsplit

        if urlsplit(origin).hostname not in {"localhost", "127.0.0.1"}:
            return JSONResponse({"detail": "请通过本地页面操作"}, 403)
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Validation input may contain an API key. Only expose field names.
    fields = ", ".join(str(e["loc"][-1]) for e in exc.errors())
    return JSONResponse({"detail": f"请检查输入字段：{fields}"}, 422)


class Project(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    name: str = Field(min_length=1, max_length=100)


class Health(BaseModel):
    status: str


@app.get("/api/health")
def health() -> Health:
    return Health(status="ok")


@app.get("/api/projects")
def projects() -> list[Project]:
    ensure_default()
    return [
        Project.model_validate_json(
            confined(config().projects, p.name, "project.json").read_text("utf-8")
        )
        for p in sorted(config().projects.iterdir())
        if p.is_dir() and (p / "project.json").is_file()
    ]


@app.post("/api/projects", status_code=201)
def add_project(item: Project) -> Project:
    create_project(item.id, item.name)
    return item


@app.get("/api/projects/{project_id}")
def project(project_id: str) -> Project:
    return Project(**json.loads(confined(workspace(project_id), "project.json").read_text("utf-8")))


@app.get("/api/settings")
def settings() -> PublicConfig:
    return public(config())


@app.put("/api/settings")
def settings_update(body: Config, project_id: str = "default") -> PublicConfig:
    from .history import auto_summary

    previous = config()
    result = save_config(body)
    if body.auto_summary and (
        not previous.auto_summary or previous.summary_interval != body.summary_interval
    ):
        try:
            root = workspace(project_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            result.warning = auto_summary(root)
    return result


def serve_frontend():
    dist = ROOT / "frontend/dist"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{page:path}", include_in_schema=False)
    def spa(page: str):
        if page not in {"", "history", "memory", "settings"} or not (dist / "index.html").exists():
            raise HTTPException(404, "页面不存在")
        return FileResponse(dist / "index.html")


from .api import router
from .history_api import router as history_router
from .memory_api import router as memory_router

app.include_router(router)
app.include_router(history_router)
app.include_router(memory_router)
serve_frontend()
