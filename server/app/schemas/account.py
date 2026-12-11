from pydantic import BaseModel


class Deleted(BaseModel):
    user_id: str
    deleted: bool
