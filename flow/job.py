"""Optional request files for literature search and compatible local v2 studies."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from .spec import Key

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: Key | None = None


class Survey(Request):
    task: Literal["survey"]
    topic: Text
    engine: Literal["metadata", "claude"] = "metadata"
    limit: int = Field(default=12, ge=1, le=30)


class Experiment(Request):
    task: Literal["study"]
    workspace: Text
    pack: Text
    mode: Literal["semi", "auto"] = "semi"
    engine: Literal["local", "offline", "claude"] = "local"
    rounds: int = Field(default=2, ge=1)
    max_calls: int | None = Field(default=None, ge=1)


REQUEST = TypeAdapter(Annotated[Survey | Experiment, Field(discriminator="task")])
