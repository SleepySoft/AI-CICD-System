"""管理员可查看和发布受管入口。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import ingress, tools
from ..auditing import record
from ..auth import require_admin

router = APIRouter(prefix="/api/ingress", tags=["ingress"])


class PublishBody(BaseModel):
    enabled: list[str] = Field(max_length=100)
    revision: str = Field(max_length=64)


@router.get("")
def status(user: dict = Depends(require_admin)):
    try:
        return ingress.status(tools.load_tools(), probe=True)
    except (ValueError, OSError):
        raise HTTPException(409, "无法读取局域网入口配置")


@router.put("")
def publish(body: PublishBody, user: dict = Depends(require_admin)):
    try:
        revision = ingress.publish(tools.load_tools(), body.enabled, body.revision)
    except FileExistsError as error:
        raise HTTPException(409, str(error))
    except ValueError as error:
        raise HTTPException(422, str(error))
    except OSError:
        raise HTTPException(409, "无法保存局域网入口配置")
    record("ingress.publish", "routes", actor=user["username"], revision=revision,
           route_count=len(body.enabled), result="pending")
    return {"revision": revision}
