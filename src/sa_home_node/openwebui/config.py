from pydantic import BaseModel, Field


class OpenWebUIConfig(BaseModel):
    enabled: bool = True
    context_window_tokens: int = Field(default=8192, gt=0)
    compact_threshold_ratio: float = Field(default=0.8, gt=0, le=1)
    keep_recent_ratio: float = Field(default=0.3, gt=0, le=1)
