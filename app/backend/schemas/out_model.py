from pydantic import BaseModel, ConfigDict


class OutModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
